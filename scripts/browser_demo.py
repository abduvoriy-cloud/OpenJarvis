"""Live browser demonstration against a real public page.

Runs the shipped browser tools against the internet with a real Chromium. Every
action is verified independently the same way the executor does it, and the
script exits non-zero if any claim fails or the page cannot be reached - a demo
that prints "worked" without checking is worse than no demo.

Usage::

    python scripts/browser_demo.py [url]

The default target is ``https://example.com``: a stable, publicly readable page
with no login, no script, and nothing to buy.
"""

from __future__ import annotations

import argparse
import sys
import time

DEFAULT_URL = "https://example.com"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", nargs="?", default=DEFAULT_URL)
    parser.add_argument(
        "--screenshot",
        default="",
        help="Optional path to write a screenshot to.",
    )
    args = parser.parse_args(argv)

    from openjarvis.core.types import VerificationStatus
    from openjarvis.security.ssrf import check_ssrf
    from openjarvis.tools.browser import (
        BrowserExtractTool,
        BrowserNavigateTool,
        BrowserScreenshotTool,
        browser_capability,
        browser_session_state,
        close_browser_session,
    )

    capability = browser_capability()
    print(f"backend           {capability['backend']}")
    print(f"installed         {capability['available']}")
    print(f"simulated         {capability['simulated']}")
    if not capability["available"]:
        print(f"cannot run: {capability['reason']}")
        return 2

    blocked = check_ssrf(args.url)
    if blocked:
        print(f"refused by the SSRF guard: {blocked}")
        return 3

    failures = 0

    def report(label: str, status: object, detail: object) -> None:
        nonlocal failures
        if status is not VerificationStatus.VERIFIED:
            failures += 1
        print(f"  {label:<22} {status}  {detail}")

    started = time.perf_counter()
    try:
        print(f"\n1. navigate  {args.url}")
        nav = BrowserNavigateTool()
        result = nav.execute(url=args.url)
        if not result.success:
            print(f"   failed: {result.content}")
            return 4
        print(f"   title     {result.metadata.get('title')!r}")
        print(f"   text      {result.content.splitlines()[2][:120]!r}")
        verification = nav._verify_with_context({"url": args.url}, result)
        report("verification", verification.status, verification.evidence)

        print("\n2. extract   body text")
        extract = BrowserExtractTool()
        extracted = extract.execute(selector="body", extract_type="text")
        verification = extract._verify_with_context(
            {"selector": "body", "extract_type": "text"}, extracted
        )
        report("verification", verification.status, verification.evidence)

        if args.screenshot:
            print(f"\n3. screenshot {args.screenshot}")
            from pathlib import Path

            shot = BrowserScreenshotTool(allowed_dirs=[str(Path(args.screenshot).parent)])
            captured = shot.execute(path=args.screenshot)
            if not captured.success:
                print(f"   failed: {captured.content}")
                return 5
            verification = shot._verify_with_context(
                {"path": args.screenshot}, captured
            )
            report("verification", verification.status, verification.evidence)

        print(f"\n4. session   {browser_session_state()}")
    finally:
        close_browser_session()
        print(f"   closed    {browser_session_state()['started'] is False}")

    elapsed = (time.perf_counter() - started) * 1000.0
    print(f"\nelapsed_ms        {elapsed:.0f}")
    print(f"failed checks     {failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
