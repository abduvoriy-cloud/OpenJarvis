from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
EV = Path(__file__).resolve().parent
LOG = EV / "full_pytest.log"
JUNIT = EV / "full_pytest_junit.xml"
RUN_JSON = EV / "full_pytest_run.json"

cmd = [
    sys.executable,
    "-X",
    "utf8",
    "-m",
    "pytest",
    "tests",
    "-n",
    "auto",
    "-q",
    "--tb=short",
    f"--junitxml={JUNIT}",
]
env = os.environ.copy()
env["PYTHONIOENCODING"] = "utf-8"

started = datetime.now(timezone.utc)
t0 = time.monotonic()
with LOG.open("w", encoding="utf-8", errors="replace") as fh:
    proc = subprocess.run(
        cmd,
        cwd=str(ROOT),
        stdout=fh,
        stderr=subprocess.STDOUT,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
elapsed = time.monotonic() - t0
finished = datetime.now(timezone.utc)
tail = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-30:]
result = {
    "mission": "OJ-P13-M02",
    "command": " ".join(cmd),
    "returncode": proc.returncode,
    "started_at_utc": started.isoformat(),
    "finished_at_utc": finished.isoformat(),
    "elapsed_s": round(elapsed, 2),
    "elapsed_hms": time.strftime("%H:%M:%S", time.gmtime(elapsed)),
    "log": LOG.name,
    "junit": JUNIT.name,
    "junit_exists": JUNIT.exists(),
    "tail": tail,
}
RUN_JSON.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps({
    "returncode": proc.returncode,
    "elapsed_s": result["elapsed_s"],
    "elapsed_hms": result["elapsed_hms"],
    "tail": tail[-8:],
}, ensure_ascii=False, indent=2))
