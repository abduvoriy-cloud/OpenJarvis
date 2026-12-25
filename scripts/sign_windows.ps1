<#
.SYNOPSIS
    Sign OpenJarvis Windows artifacts (desktop exe, MSI, NSIS setup).

.DESCRIPTION
    Repo-local Authenticode signing helper for the desktop bundle. It signs an
    explicit list of artifacts with signtool.exe and verifies the result.

    By default it signs with a code-signing certificate already installed in
    Cert:\CurrentUser\My or Cert:\LocalMachine\My, identified by -Thumbprint.
    Pass -TestCertificate to create/reuse a self-signed test certificate when
    no production certificate is available; that certificate is NOT trusted by
    Windows and SmartScreen will still warn. Production releases must use a
    CA-issued certificate (or the SignPath workflow under .github/signpath/).

    The script is intentionally non-destructive: it only touches the files
    passed in -Path, and never modifies the certificate stores unless
    -TestCertificate is passed and no matching test certificate exists.

.EXAMPLE
    # Sign with an installed CA-issued certificate
    .\scripts\sign_windows.ps1 -Path .\OpenJarvis_1.0.1_x64-setup.exe -Thumbprint ABC123...

.EXAMPLE
    # Local pipeline test with a self-signed certificate
    .\scripts\sign_windows.ps1 -Path .\OpenJarvis_1.0.1_x64-setup.exe -TestCertificate

.EXAMPLE
    # Verify only (no signing)
    .\scripts\sign_windows.ps1 -Path .\OpenJarvis_1.0.1_x64-setup.exe -VerifyOnly
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true, Position = 0)]
    [string[]] $Path,

    [string] $Thumbprint = '',

    [switch] $TestCertificate,

    [string] $TimestampUrl = 'http://timestamp.digicert.com',

    [switch] $NoTimestamp,

    [switch] $VerifyOnly,

    [string] $SignToolPath = ''
)

$ErrorActionPreference = 'Stop'

$TestSubject = 'CN=OpenJarvis Test Signing (self-signed, not trusted)'

function Find-SignTool {
    if ($SignToolPath) {
        if (-not (Test-Path -LiteralPath $SignToolPath)) {
            throw "signtool.exe not found at $SignToolPath"
        }
        return $SignToolPath
    }

    $cmd = Get-Command 'signtool.exe' -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }

    $kitRoots = @(
        "${env:ProgramFiles(x86)}\Windows Kits\10\bin",
        "$env:ProgramFiles\Windows Kits\10\bin"
    ) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }

    foreach ($root in $kitRoots) {
        $candidates = Get-ChildItem -LiteralPath $root -Recurse -Filter 'signtool.exe' -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\signtool\.exe$' } |
            Sort-Object FullName -Descending
        if ($candidates) { return $candidates[0].FullName }
    }

    throw 'signtool.exe not found. Install the Windows SDK or pass -SignToolPath.'
}

function Resolve-CertificateThumbprint {
    param([string] $Requested, [switch] $AllowTest)

    if ($Requested) {
        $normalized = $Requested.Replace(' ', '').ToUpperInvariant()
        $found = Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -ErrorAction SilentlyContinue |
            Where-Object { $_.Thumbprint -eq $normalized }
        if (-not $found) {
            throw "No certificate with thumbprint $normalized in CurrentUser\My or LocalMachine\My."
        }
        return $normalized
    }

    if (-not $AllowTest) {
        throw 'Pass -Thumbprint for a CA-issued code-signing certificate, or -TestCertificate to use a self-signed test certificate.'
    }

    $existing = Get-ChildItem Cert:\CurrentUser\My -ErrorAction SilentlyContinue |
        Where-Object {
            $_.Subject -like '*OpenJarvis Test Signing*' -and
            $_.HasPrivateKey -and
            $_.NotAfter -gt (Get-Date)
        } |
        Sort-Object NotAfter -Descending |
        Select-Object -First 1

    if ($existing) {
        Write-Host "Using existing self-signed test certificate $($existing.Thumbprint)."
        return $existing.Thumbprint
    }

    $cert = New-SelfSignedCertificate `
        -Type CodeSigningCert `
        -Subject $TestSubject `
        -CertStoreLocation Cert:\CurrentUser\My `
        -KeyUsage DigitalSignature `
        -KeyAlgorithm RSA `
        -KeyLength 3072 `
        -HashAlgorithm SHA256 `
        -NotAfter (Get-Date).AddYears(1)
    Write-Host "Created self-signed test certificate $($cert.Thumbprint) (NOT trusted by Windows)."
    return $cert.Thumbprint
}

function Test-SignedArtifact {
    param(
        [string] $ArtifactPath,
        [string] $ExpectedThumbprint,
        [bool] $AllowUntrustedRoot
    )

    $signature = Get-AuthenticodeSignature -LiteralPath $ArtifactPath
    if (-not $signature.SignerCertificate) {
        throw "No Authenticode signature found on $ArtifactPath"
    }
    $expected = $ExpectedThumbprint.Replace(' ', '').ToUpperInvariant()
    $actual = $signature.SignerCertificate.Thumbprint
    if ($actual -ne $expected) {
        throw "Unexpected signer certificate on $ArtifactPath`: got $actual, expected $expected"
    }
    if (-not $signature.TimeStamperCertificate) {
        throw "Authenticode signature on $ArtifactPath has no timestamp."
    }
    if ($signature.Status -eq 'Valid') {
        Write-Host "[ok] valid signature: $ArtifactPath"
        return
    }
    if ($AllowUntrustedRoot -and $signature.Status -eq 'UnknownError') {
        Write-Host "[ok] self-signed signature (untrusted root, expected): $ArtifactPath"
        return
    }
    throw "Authenticode verification failed for $ArtifactPath`: $($signature.Status) - $($signature.StatusMessage)"
}

$artifacts = @()
# Accept both a PowerShell array (-Path a,b) and a single comma-separated
# string (e.g. when invoked with `powershell -File ... -Path a,b`).
$requestedPaths = @()
foreach ($entry in $Path) {
    foreach ($piece in ($entry -split ',')) {
        $trimmed = $piece.Trim()
        if ($trimmed) { $requestedPaths += $trimmed }
    }
}
foreach ($item in $requestedPaths) {
    if (-not (Test-Path -LiteralPath $item -PathType Leaf)) {
        throw "Artifact not found: $item"
    }
    $artifacts += (Resolve-Path -LiteralPath $item).Path
}

if ($VerifyOnly) {
    if (-not $Thumbprint) {
        throw '-VerifyOnly requires -Thumbprint so the expected signer can be checked.'
    }
    foreach ($artifact in $artifacts) {
        Test-SignedArtifact -ArtifactPath $artifact -ExpectedThumbprint $Thumbprint -AllowUntrustedRoot ([bool]$TestCertificate)
    }
    Write-Host "Verified $($artifacts.Count) artifact(s)."
    exit 0
}

if ($TestCertificate -and $Thumbprint) {
    # An explicit thumbprint always wins; -TestCertificate only controls
    # whether an untrusted root is tolerated during verification.
}

$thumb = Resolve-CertificateThumbprint -Requested $Thumbprint -AllowTest:$TestCertificate
$signtool = Find-SignTool

Write-Host "signtool: $signtool"
Write-Host "certificate: $thumb"

foreach ($artifact in $artifacts) {
    $signArgs = @('sign', '/fd', 'SHA256', '/sha1', $thumb)
    if (-not $NoTimestamp) {
        $signArgs += @('/tr', $TimestampUrl, '/td', 'SHA256')
    }
    $signArgs += $artifact
    & $signtool @signArgs
    if ($LASTEXITCODE -ne 0) {
        throw "signtool failed with exit code $LASTEXITCODE for $artifact"
    }
    Test-SignedArtifact -ArtifactPath $artifact -ExpectedThumbprint $thumb -AllowUntrustedRoot ([bool]$TestCertificate)
}

Write-Host "Signed and verified $($artifacts.Count) artifact(s)."
if ($TestCertificate -and -not $Thumbprint) {
    Write-Host 'NOTE: self-signed test certificate only. Windows SmartScreen will not trust this signature.'
}
