from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

EV = Path(__file__).resolve().parent
JUNIT = EV / "full_pytest_junit.xml"

PLATFORM_KEYWORDS = (
    "symlink",
    "posix",
    "windows",
    "macos",
    "linux",
    "procfs",
    "resource limits",
    "os.setsid",
    "bash",
    "docker",
    "unix permission",
    "chmod",
    "dacl",
    "fake sysfs",
    "host does not permit",
    "host cannot create",
    "creating directory symlinks",
    "symlink permission",
    "requires macos",
    "requires linux",
)
OPTIONAL_KEYWORDS = (
    "could not import",
    "no module named",
    "not installed",
    "is required for",
    "pyo3 bindings",
    "torch is installed",
    "not available",
)
CREDENTIAL_KEYWORDS = (
    "requires ollama",
    "api_key",
    "hermes_agent_path",
    "openclaw_path",
    "no knowledge.db",
    "no gmail credentials",
    "credential",
)
ENV_KEYWORDS = (
    "openjarvis_run_live_computer_e2e",
    "webchatchannel is in-memory",
    "kokoro installed",
    "--basetemp",
)


def classify(message: str, text: str) -> tuple[str, str]:
    low_msg = (message or "").strip().lower()
    if low_msg == "collection skipped":
        return "collector_skipped", "collection skipped"
    reason = (message or "").strip()
    if not reason:
        reason = (text or "").strip()
        reason = re.sub(r"^Skipped:\s*", "", reason)
    low = reason.lower()
    if any(k in low for k in PLATFORM_KEYWORDS):
        return "platform_os_symlink", reason
    if any(k in low for k in OPTIONAL_KEYWORDS):
        return "optional_dependency", reason
    if any(k in low for k in CREDENTIAL_KEYWORDS):
        return "credential_or_local_config", reason
    if any(k in low for k in ENV_KEYWORDS):
        return "expected_environment_state", reason
    return "other", reason


root = ET.parse(JUNIT).getroot()
suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
tests = sum(int(s.attrib.get("tests", 0)) for s in suites)
failures = sum(int(s.attrib.get("failures", 0)) for s in suites)
errors = sum(int(s.attrib.get("errors", 0)) for s in suites)
skipped = sum(int(s.attrib.get("skipped", 0)) for s in suites)

groups: dict[str, Counter] = {}
raw_reasons: Counter = Counter()
total_s = 0
for tc in root.iter("testcase"):
    sk = tc.find("skipped")
    if sk is None:
        continue
    total_s += 1
    cat, reason = classify(sk.attrib.get("message", ""), sk.text or "")
    groups.setdefault(cat, Counter())[reason] += 1
    raw_reasons[reason] += 1

summary = {cat: sum(c.values()) for cat, c in groups.items()}
result = {
    "junit": JUNIT.name,
    "tests_total": tests,
    "failures": failures,
    "errors": errors,
    "skipped_total": skipped,
    "skipped_parsed": total_s,
    "summary": dict(sorted(summary.items(), key=lambda kv: -kv[1])),
    "groups": {cat: dict(c.most_common()) for cat, c in groups.items()},
    "raw_reason_counts": dict(raw_reasons.most_common()),
}
(EV / "skip_classification.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps({
    "tests_total": tests,
    "failures": failures,
    "errors": errors,
    "skipped_total": skipped,
    "summary": result["summary"],
}, ensure_ascii=False, indent=2))
