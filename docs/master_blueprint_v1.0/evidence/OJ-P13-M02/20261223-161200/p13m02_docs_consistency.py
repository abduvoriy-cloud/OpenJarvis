from __future__ import annotations

import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
DOCS = ROOT / "docs" / "master_blueprint_v1.0"
EV = Path(__file__).resolve().parent
MD = DOCS / "OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md"
PDF = DOCS / "OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.pdf"
TRACKER = DOCS / "OPENJARVIS_MISSION_TRACKER.md"
STATE = DOCS / "OPENJARVIS_CURRENT_STATE.md"
PROTOCOL = DOCS / "OPENJARVIS_AGENT_OPERATING_PROTOCOL.md"
CHANGELOG = DOCS / "OPENJARVIS_MASTER_CHANGELOG.md"

md = MD.read_text(encoding="utf-8")
tracker = TRACKER.read_text(encoding="utf-8")
state = STATE.read_text(encoding="utf-8")
protocol = PROTOCOL.read_text(encoding="utf-8")
changelog = CHANGELOG.read_text(encoding="utf-8")

BT = chr(96)
checks: dict[str, bool] = {}
notes: list[str] = []

# --- primary document existence ---
for name, p in [
    ("blueprint_md_exists", MD),
    ("blueprint_pdf_exists", PDF),
    ("tracker_exists", TRACKER),
    ("state_exists", STATE),
    ("protocol_exists", PROTOCOL),
    ("changelog_exists", CHANGELOG),
]:
    checks[name] = p.exists() and p.stat().st_size > 1000

primary = {"blueprint": md, "tracker": tracker, "state": state, "protocol": protocol}

# --- single progress value ---
checks["progress_100_in_all_primary"] = all("100.00%" in t for t in primary.values())
for stale in ["95.00%", "91.00%", "87.50%", "84.50%", "81.50%", "78.50%", "77.25%"]:
    checks[f"no_stale_{stale.replace('%', '').replace('.', '_')}_primary"] = all(
        stale not in t for t in primary.values()
    )

# --- current status distribution (DONE=29, BLOCKED=0, NEXT=0) ---
dist_patterns = {
    "blueprint": "DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0",
    "state": "DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0",
    "protocol": "DONE=29, BLOCKED=0, NEXT=0, READY=0, PLANNED=0",
    "tracker": "**DONE** = 29, **BLOCKED** = 0, **NEXT** = 0, **PLANNED** = 0, **READY** = 0",
}
checks["status_distribution_all_primary"] = all(
    dist_patterns[k] in primary[k] for k in dist_patterns
)

# --- next mission empty / P13-M02 DONE ---
checks["tracker_next_mission_dash"] = "| Keyingi mission | **—**" in tracker
checks["blueprint_header_next_mission_dash"] = (
    "| Keyingi implementation mission | **—**" in md
)
checks["protocol_next_mission_dash"] = "| Hozirgi keyingi mission | **—**" in protocol
checks["state_next_mission_dash"] = "| Keyingi implementation mission | **—**" in state
checks["p13_m02_done_all_primary"] = all(
    "OJ-P13-M02" in t and "DONE" in t for t in primary.values()
)
checks["release_accepted_all_primary"] = all(
    "RELEASE ACCEPTED" in t for t in primary.values()
)
checks["no_stale_release_not_accepted_primary"] = all(
    "RELEASE ACCEPTED EMAS" not in t for t in primary.values()
)
checks["no_stale_97_50_weighted_claim_primary"] = all(
    "**97.50%**" not in t for t in primary.values()
)

# --- stale NEXT references for P13-M02 in active docs ---
stale_next_patterns = [
    "| 29 | " + BT + "OJ-P13-M02" + BT + " | Final product acceptance & release sign-off | Phase 13 | **NEXT** |",
    "| 29 | " + BT + "OJ-P13-M02" + BT + " | Final product acceptance & release sign-off | Phase 13 | NEXT |",
    "| OJ-P13-M02 | Final product acceptance & release sign-off | NEXT |",
    "| OJ-P13-M02 | Final product acceptance & release sign-off | NEXT | OJ-P13-M01 |",
    "**Phase:** Phase 13 · **Status:** " + BT + "NEXT" + BT + " · **Priority:** Critical",
    "| Keyingi implementation mission | " + BT + "OJ-P13-M02" + BT,
    "| Hozirgi keyingi mission | " + BT + "OJ-P13-M02" + BT + " |",
    "| Keyingi mission | **" + BT + "OJ-P13-M02" + BT,
]
stale_next_hits = []
for name, t in primary.items():
    for pat in stale_next_patterns:
        if pat in t:
            stale_next_hits.append({"doc": name, "pattern": pat})
checks["no_stale_p13_m02_next_active"] = not stale_next_hits

# --- tracker mission board ---
board_rows = re.findall(
    r"^\|\s*(\d+)\s*\|\s*`(OJ-P\d+-M\d+)`\s*\|\s*(.*?)\s*\|\s*(Phase \d+)\s*\|\s*\*\*(DONE|NEXT|PLANNED|READY|BLOCKED)\*\*\s*\|",
    tracker,
    flags=re.M,
)
board_status = Counter(r[4] for r in board_rows)
board_ids = [r[1] for r in board_rows]
checks["tracker_board_29_rows"] = len(board_rows) == 29
checks["tracker_board_29_done_0_blocked"] = (
    board_status.get("DONE") == 29
    and board_status.get("BLOCKED", 0) == 0
    and board_status.get("NEXT", 0) == 0
    and board_status.get("READY", 0) == 0
    and board_status.get("PLANNED", 0) == 0
)
checks["tracker_board_p13_m02_done"] = (
    "| 29 | " + BT + "OJ-P13-M02" + BT
    + " | Final product acceptance & release sign-off | Phase 13 | **DONE** |"
    in tracker
)
checks["tracker_unique_29_mission_ids"] = len(set(board_ids)) == 29

# --- blueprint structure ---
h1s = re.findall(r"^# (.+)$", md, flags=re.M)
section_headings = h1s[1:]
section_numbers = [
    re.match(r"^(\d+)\.", h).group(1) for h in section_headings if re.match(r"^(\d+)\.", h)
]
checks["blueprint_22_numbered_h1"] = section_numbers == [str(i) for i in range(1, 23)]

ids = sorted(set(re.findall(r"OJ-P\d+-M\d+", md)))
checks["blueprint_unique_29_mission_ids"] = len(ids) == 29

fields = [
    "Mission ID", "Title", "Phase", "Priority", "Status", "Objective",
    "User / product value", "In scope", "Out of scope", "Dependencies",
    "Inputs / existing evidence", "Likely files / modules", "Technical tasks",
    "Interfaces / contracts", "Security / safety constraints", "Acceptance criteria",
    "Verification / tests", "Required evidence / artifacts", "Risks & mitigation",
    "Rollback / recovery",
]
label_counts = {f: md.count("**" + f + "**") for f in fields}
checks["blueprint_20_fields_x_29_specs"] = (
    len(fields) == 20 and min(label_counts.values()) == 29
)

# --- test inventory and full suite numbers ---
checks["test_count_932_state_blueprint"] = "932" in state and "932" in md
checks["no_active_stale_927_926_claim"] = not any(
    p in state or p in md
    for p in ["**927**", "927 test", "926 test", "922 ta test", "922 test fayl"]
)
checks["full_suite_numbers_present"] = (
    "15,869" in state and "15,650" in state and "0 failed" in state and "219 skipped" in state
)
checks["full_suite_numbers_in_blueprint"] = (
    "15,650" in md and "0 failed" in md
)
checks["speech_suite_numbers_present"] = (
    "1315 passed" in state and "1315 passed" in md and "1 skipped" in state and "1 skipped" in md
)
checks["real_mic_acceptance_present"] = (
    "real_mic_acceptance.json" in state and "real_mic_acceptance.json" in md
)
checks["p13_m02_evidence_path_present"] = (
    "evidence/OJ-P13-M02/20261223-161200/" in tracker
    and "evidence/OJ-P13-M02/20261223-161200/" in state
    and "evidence/OJ-P13-M02/20261223-161200/" in md
    and "evidence/OJ-P13-M02/20261223-161200/" in protocol
)
checks["changelog_has_p13_m02_entry"] = "[1.0.0+OJ-P13-M02]" in changelog
checks["blocker_ids_in_docs"] = all(
    bid in (tracker + state + md + protocol)
    for bid in ["BLK-P13M02-01", "BLK-P13M02-02", "BLK-P13M02-03"]
)

# --- secret scan ---
secret_patterns = [
    r"sk-[A-Za-z0-9]{16,}",
    r"ghp_[A-Za-z0-9]{20,}",
    r"Bearer\s+[A-Za-z0-9._-]{20,}",
    r"(?i)(api_key|password|secret|token)\s*=\s*['\"][^'\"]{8,}['\"]",
]
scan_files = [
    MD, TRACKER, STATE, PROTOCOL, CHANGELOG,
    EV / "acceptance.md", EV / "MISSION_REPORT.md", EV / "final_acceptance_report.md",
    EV / "release_notes.md", EV / "final_checklist.md", EV / "final_checklist.json",
    EV / "blockers.json", EV / "mission_status_snapshot.json", EV / "run-summary.json",
    EV / "preflight.json", EV / "post-state.json", EV / "commands.log",
    EV / "changelog_entry.md", EV / "full_pytest_run.json",
    EV / "pytest_failed_rerun.json", EV / "skip_classification.json",
    EV / "traceability_22_sections.json", EV / "traceability_22_sections.md",
    EV / "evidence_crosscheck.json", EV / "doctor.json", EV / "status.json",
    EV / "real_mic_acceptance.json", EV / "speech_pytest_run.json",
]
secret_hits = []
for p in scan_files:
    if not p.exists():
        continue
    txt = p.read_text(encoding="utf-8", errors="ignore")
    for pat in secret_patterns:
        for m in re.finditer(pat, txt):
            secret_hits.append({"file": p.name, "pattern": pat, "sample": m.group(0)[:12] + "..."})
checks["secret_scan_clean"] = not secret_hits

# --- historical mentions (allowed, documented honestly) ---
for i, l in enumerate(tracker.splitlines(), 1):
    if "DONE=28, NEXT=1" in l:
        notes.append(f"tracker line {i}: historical P13-M01 status transition (DONE=28, NEXT=1 at that time)")
for i, l in enumerate(md.splitlines(), 1):
    if "922" in l:
        notes.append(f"blueprint line {i}: historical 922 test-file mention (audit/P13-M01 input evidence)")
for i, l in enumerate(state.splitlines(), 1):
    if "927" in l or "926" in l:
        notes.append(f"state line {i}: historical test-file count mention (P12-M02/P2-M02 context)")

failed = [k for k, v in checks.items() if not v]
result = {
    "mission": "OJ-P13-M02",
    "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "all_consistent": not failed,
    "checks_total": len(checks),
    "checks_passed": sum(1 for v in checks.values() if v),
    "checks_failed": failed,
    "checks": checks,
    "tracker_board_status_counts": dict(sorted(board_status.items())),
    "blueprint_top_level_numbered_sections": len(section_numbers),
    "blueprint_unique_mission_ids": len(ids),
    "blueprint_field_min_label_count": min(label_counts.values()),
    "stale_next_hits": stale_next_hits,
    "secret_scan_hits": secret_hits,
    "historical_notes": notes,
    "single_progress_value": "100.00%",
    "current_status_distribution": {"DONE": 29, "BLOCKED": 0, "NEXT": 0, "READY": 0, "PLANNED": 0},
    "decision": "RELEASE ACCEPTED",
}
(EV / "docs_consistency.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps({
    "all_consistent": result["all_consistent"],
    "checks_total": result["checks_total"],
    "checks_passed": result["checks_passed"],
    "checks_failed": failed,
    "tracker_board_status_counts": result["tracker_board_status_counts"],
    "section_count": result["blueprint_top_level_numbered_sections"],
    "unique_mission_ids": result["blueprint_unique_mission_ids"],
    "field_min": result["blueprint_field_min_label_count"],
    "stale_next_hits": stale_next_hits,
    "secret_scan_hits": secret_hits,
    "historical_notes": notes,
}, ensure_ascii=False, indent=2))
