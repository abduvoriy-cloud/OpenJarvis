from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
DOCS = ROOT / "docs" / "master_blueprint_v1.0"
MD = DOCS / "OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md"
EV = Path(__file__).resolve().parent
EV_REL = "docs/master_blueprint_v1.0/evidence/OJ-P13-M02/20261223-103322"

lines = MD.read_text(encoding="utf-8").splitlines()
numbered = []
for i, line in enumerate(lines, 1):
    m = re.match(r"^# (\d+)\.\s+(.+)$", line)
    if m and 1 <= int(m.group(1)) <= 22:
        numbered.append((int(m.group(1)), m.group(2).strip(), i))
assert [n for n, _, _ in numbered] == list(range(1, 23)), numbered

META = {
    1: ("PASS", ["OPENJARVIS_CURRENT_STATE.md", "evidence/OJ-P13-M01/20261223-090317/", f"evidence/OJ-P13-M02/20261223-103322/"], "Progress 97.50%; P13-M02 BLOCKED; release not accepted."),
    2: ("PASS_WITH_NOTES", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#2", "evidence/OJ-P13-M01/20261223-090317/"], "Capabilities implemented or explicitly marked PLANNED (multi-device out of v1.0 runtime scope)."),
    3: ("PASS_WITH_NOTES", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#3", "evidence/OJ-P11-M01/20261223-111412/", "evidence/OJ-P13-M02/20261223-103322/full_pytest_run.json"], "FR/NFR traced; credential-based integrations NOT VERIFIED; FA-12 remains PARTIAL."),
    4: ("PASS", ["OPENJARVIS_CURRENT_STATE.md", "evidence/OJ-P13-M02/20261223-103322/preflight.json", "evidence/OJ-P13-M02/20261223-103322/doctor.json", "evidence/OJ-P13-M02/20261223-103322/status.json"], "Subsystem statuses updated with mission evidence; runtime status remains honest UNKNOWN."),
    5: ("PASS", ["evidence/OJ-P13-M02/20261223-103322/preflight.json", "evidence/OJ-P13-M01/20261223-090317/scenario_G.json"], "Routing invariants 10/10 true; 4B CPU-only, 2B default-off, 9B explicit-only; current /api/ps empty, prior G run size_vram=0."),
    6: ("PASS", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#6", "evidence/OJ-P13-M02/20261223-103322/preflight.json"], "Repository map traced; current test inventory 932 test_*.py files."),
    7: ("PASS", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#7"], "Target architecture traced to repository packages and mission roadmap; no new code in this sign-off mission."),
    8: ("PASS_WITH_NOTES", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#13", "evidence/OJ-P13-M01/20261223-090317/", "evidence/OJ-P8-M02/20261223-083608/", "evidence/OJ-P5-M02/20261223-080609/"], "29 mission specs x 20 fields present; component caveats: real-mic owner trials, VLM live QA and real credentialed integrations NOT VERIFIED."),
    9: ("PASS", ["evidence/OJ-P13-M01/20261223-090317/scenarios_matrix.json", "evidence/OJ-P13-M02/20261223-103322/preflight.json"], "Interfaces/data flow covered by A-G 7/7, 65/65 checks including GUI/API/CLI parity."),
    10: ("PASS_WITH_NOTES", ["evidence/OJ-P13-M01/20261223-090317/scenario_E.json", "evidence/OJ-P6-M02/20261223-101840/", "evidence/OJ-P7-M02/20261223-105130/", "evidence/OJ-P9-M02/20261222-204047/"], "Approval/plan-hash/security evidence present; TD-13 TTL/replay and audit-retention hardening remains open (Medium)."),
    11: ("PASS_WITH_NOTES", ["evidence/OJ-P12-M01/20261222-211031/", "evidence/OJ-P13-M01/20261223-090317/scenario_G.json"], "P95 regression gate PASS; A-G warm SSE 5606.6 ms and G P50/P95 5176.2/16399.1 ms within budget; CPU-only latency caveat documented."),
    12: ("PASS", ["OPENJARVIS_MISSION_TRACKER.md", "evidence/OJ-P13-M02/20261223-103322/evidence_crosscheck.json"], "14 phases, 29 missions, 20 fields each; P13-M01 DONE, P13-M02 BLOCKED."),
    13: ("PASS_WITH_NOTES", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#13", "evidence/OJ-P13-M02/20261223-103322/evidence_crosscheck.json"], "All 29 mission specs traced; P13-M02 outcome is BLOCKED with documented blockers."),
    14: ("PASS", ["evidence/OJ-P13-M02/20261223-103322/evidence_crosscheck.json"], "Dependency closure ok; 29 missions; dependency issues []; P13-M02 depends on DONE P13-M01."),
    15: ("PASS", ["evidence/OJ-P13-M02/20261223-103322/full_pytest_run.json", "evidence/OJ-P13-M02/20261223-103322/full_pytest_junit.xml", "evidence/OJ-P13-M02/20261223-103322/pytest_failed_rerun.json", "evidence/OJ-P13-M02/20261223-103322/skip_classification.json"], "Fresh full suite after root-cause fixes: 0 failed, 0 errors, 15574 passed, 219 skipped (15793 total); all 7 formerly failing nodeids pass standalone; FA-12 remains PARTIAL (owner-run real-mic NOT VERIFIED)."),
    16: ("PASS", ["OPENJARVIS_AGENT_OPERATING_PROTOCOL.md", "evidence/OJ-P13-M02/20261223-103322/post-state.json"], "Operating protocol followed; non-destructive Git preserved (716 porcelain, 0 staged); live config/DB unchanged; no secrets in evidence."),
    17: ("PASS", ["OPENJARVIS_MISSION_TRACKER.md", "OPENJARVIS_CURRENT_STATE.md"], "Weighted progress 97.50%; P13 score 50%; DONE=28, BLOCKED=1, NEXT=0; BLOCKED contributes 0 points."),
    18: ("PASS_WITH_NOTES", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#18", "evidence/OJ-P13-M02/20261223-103322/blockers.json"], "Open debt register retained; TD-12 (new owner-run real-mic trials) is a release blocker; TD-05/07/13/15/16/18/19/20 remain documented non-closing items."),
    19: ("PASS", ["OPENJARVIS_BACKUP_ROLLBACK_RUNBOOK.md", "evidence/OJ-P0-M03/20261222-200531/", "evidence/OJ-P13-M01/20261223-090317/scenario_G.json"], "Backup/rollback rehearsal and recovery evidence present; blocked release keeps prior stable state; rollback ready."),
    20: ("BLOCKED", ["evidence/OJ-P13-M02/20261223-103322/final_checklist.json", "evidence/OJ-P13-M02/20261223-103322/blockers.json", "evidence/OJ-P13-M02/20261223-103322/final_acceptance_report.md"], "FA-12 PARTIAL (owner-run real-mic NOT VERIFIED) -> RELEASE ACCEPTED EMAS; P13-M02 BLOCKED on BLK-P13M02-01 only; full-suite and matrix blockers resolved with evidence."),
    21: ("PASS", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#21"], "Glossary covers model routing invariants, UNKNOWN, receipts and approval semantics."),
    22: ("PASS_WITH_NOTES", ["OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md#22", "evidence/OJ-P13-M02/20261223-103322/preflight.json"], "Repository map updated to 932 test files; audit runtime snapshot is historical; current post-state recorded."),
}

sections = []
for num, title, line_no in numbered:
    status, evidence, notes = META[num]
    sections.append({
        "section": num,
        "title": title,
        "blueprint_line": line_no,
        "trace_status": status,
        "evidence": evidence,
        "notes": notes,
    })

counts: dict[str, int] = {}
for s in sections:
    counts[s["trace_status"]] = counts.get(s["trace_status"], 0) + 1

result = {
    "mission": "OJ-P13-M02",
    "generated_at_utc": datetime.now(timezone.utc).isoformat(),
    "evidence_dir": EV_REL,
    "blueprint": "docs/master_blueprint_v1.0/OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md",
    "section_count": len(sections),
    "sections_expected": 22,
    "sections_all_numbered_1_22": [s["section"] for s in sections] == list(range(1, 23)),
    "status_counts": dict(sorted(counts.items())),
    "open_release_blocker_sections": ["20"],
    "sections": sections,
}
(EV / "traceability_22_sections.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")

md_lines = [
    "# OJ-P13-M02 — 22 Blueprint Section Traceability",
    "",
    f"**Mission:** OJ-P13-M02 · **Generated (UTC):** {result['generated_at_utc']}",
    f"**Evidence:** `{EV_REL}/`",
    "",
    f"Sections: **{len(sections)}/22** · Status counts: **{counts}**",
    "",
    "| # | Section | Trace status | Evidence / notes |",
    "|---:|---|---|---|",
]
for s in sections:
    ev = "<br>".join(f"`{x}`" for x in s["evidence"])
    md_lines.append(
        f"| {s['section']} | {s['title']} | **{s['trace_status']}** | {s['notes']}<br>{ev} |"
    )
md_lines.extend([
    "",
    "> Release gate remains **BLOCKED / RELEASE ACCEPTED EMAS**: FA-12 is PARTIAL (new 10+ owner-run real-mic trials NOT VERIFIED). The fresh full suite is green (0 failed, 0 errors, 15,574 passed, 219 skipped) and the former matrix doc-sync blocker is resolved.",
])
(EV / "traceability_22_sections.md").write_text("\n".join(md_lines) + "\n", encoding="utf-8")
print(json.dumps({"sections": len(sections), "status_counts": result["status_counts"], "all_numbered": result["sections_all_numbered_1_22"]}, ensure_ascii=False, indent=2))
