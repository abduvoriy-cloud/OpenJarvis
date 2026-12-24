from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(r"C:\Users\i7\AppData\Local\OpenJarvis\src")
DOCS = ROOT / "docs" / "master_blueprint_v1.0"
EV = Path(__file__).resolve().parent
TRACKER = DOCS / "OPENJARVIS_MISSION_TRACKER.md"
BLUEPRINT = DOCS / "OPENJARVIS_MASTER_DEVELOPMENT_BLUEPRINT_v1.0.md"
EVIDENCE = DOCS / "evidence"

tracker = TRACKER.read_text(encoding="utf-8")
blueprint = BLUEPRINT.read_text(encoding="utf-8")

# --- mission board + dependency closure ---
board_rows = re.findall(
    r"^\|\s*(\d+)\s*\|\s*`(OJ-P\d+-M\d+)`\s*\|\s*(.*?)\s*\|\s*(Phase \d+)\s*\|"
    r"\s*\*\*(DONE|NEXT|PLANNED|READY|BLOCKED)\*\*\s*\|\s*(.*?)\s*\|\s*(.*?)\s*\|$",
    tracker,
    flags=re.M,
)
missions: dict[str, dict] = {}
for num, mid, title, phase, status, priority, deps_raw in board_rows:
    deps = [] if deps_raw.strip() in {"", "—", "-"} else [
        d.strip().strip("`") for d in deps_raw.split(",") if d.strip()
    ]
    missions[mid] = {
        "number": int(num),
        "title": title.strip(),
        "phase": phase,
        "status": status,
        "priority": priority,
        "dependencies": deps,
    }

dep_issues = []
for mid, m in missions.items():
    for dep in m["dependencies"]:
        if dep not in missions:
            dep_issues.append({"mission": mid, "dependency": dep, "issue": "unknown"})
        elif m["status"] == "DONE" and missions[dep]["status"] != "DONE":
            dep_issues.append({
                "mission": mid,
                "dependency": dep,
                "dependency_status": missions[dep]["status"],
                "issue": "DONE mission has non-DONE dependency",
            })
        elif m["status"] in {"NEXT", "READY"} and missions[dep]["status"] != "DONE":
            dep_issues.append({
                "mission": mid,
                "dependency": dep,
                "dependency_status": missions[dep]["status"],
                "issue": f"{m['status']} mission has non-DONE dependency",
            })

# --- tracker / blueprint evidence path references ---
ref_pattern = re.compile(
    r"(?:docs/master_blueprint_v1\.0/)?evidence/(OJ-P\d+-M\d+)/(\d{8}-\d{6})"
)
tracker_refs = sorted(set(ref_pattern.findall(tracker)))
blueprint_refs = sorted(set(ref_pattern.findall(blueprint)))
missing_refs = [
    {"mission": mid, "timestamp": ts}
    for mid, ts in sorted(set(tracker_refs) | set(blueprint_refs))
    if not (EVIDENCE / mid / ts).is_dir()
]

# --- evidence directories and manifests ---
evidence_dirs = []
for mission_dir in sorted(EVIDENCE.glob("OJ-*")):
    if not mission_dir.is_dir():
        continue
    for ts_dir in sorted(mission_dir.iterdir()):
        if not ts_dir.is_dir():
            continue
        files = [p for p in ts_dir.iterdir() if p.is_file()]
        names = {p.name for p in files}
        manifest_info = {
            "present": "manifest.json" in names,
            "kind": None,
            "listed": 0,
            "missing": [],
            "mismatches": [],
        }
        if "manifest.json" in names:
            manifest = json.loads((ts_dir / "manifest.json").read_text(encoding="utf-8"))
            listed_files = manifest.get("files", [])
            if listed_files and isinstance(listed_files[0], dict) and (
                "name" in listed_files[0] or "path" in listed_files[0]
            ):
                manifest_info["listed"] = len(listed_files)
                if "name" in listed_files[0]:
                    manifest_info["kind"] = "file_hash_manifest"
                    for f in listed_files:
                        p = ts_dir / f["name"]
                        if not p.exists():
                            manifest_info["missing"].append(f["name"])
                            continue
                        raw = p.read_bytes()
                        if len(raw) != f.get("bytes") or (
                            hashlib.sha256(raw).hexdigest() != f.get("sha256")
                        ):
                            manifest_info["mismatches"].append(f["name"])
                else:
                    manifest_info["kind"] = "backup_snapshot_manifest"
            else:
                manifest_info["kind"] = "other"
        evidence_dirs.append({
            "mission": mission_dir.name,
            "timestamp": ts_dir.name,
            "file_count": len(files),
            "has_acceptance": "acceptance.md" in names,
            "has_mission_report": "MISSION_REPORT.md" in names,
            "has_final_validation": "final_validation.json" in names,
            "has_run_summary": "run-summary.json" in names,
            "manifest": manifest_info,
        })

status_counts = Counter(m["status"] for m in missions.values())
result = {
    "mission_count": len(missions),
    "status_counts": dict(sorted(status_counts.items())),
    "missions": missions,
    "dependency_issues": dep_issues,
    "dependency_gate_ok": not dep_issues,
    "tracker_evidence_refs": len(tracker_refs),
    "blueprint_evidence_refs": len(blueprint_refs),
    "missing_evidence_refs": missing_refs,
    "evidence_refs_ok": not missing_refs,
    "evidence_dirs": evidence_dirs,
    "manifest_mismatches": [
        {"mission": e["mission"], "timestamp": e["timestamp"], "files": e["manifest"]["mismatches"]}
        for e in evidence_dirs
        if e["manifest"]["mismatches"]
    ],
    "manifest_missing_files": [
        {"mission": e["mission"], "timestamp": e["timestamp"], "files": e["manifest"]["missing"]}
        for e in evidence_dirs
        if e["manifest"]["missing"]
    ],
    "evidence_without_acceptance": [
        f"{e['mission']}/{e['timestamp']}"
        for e in evidence_dirs
        if not e["has_acceptance"]
    ],
    "evidence_without_mission_report": [
        f"{e['mission']}/{e['timestamp']}"
        for e in evidence_dirs
        if not e["has_mission_report"]
    ],
    "evidence_without_manifest": [
        f"{e['mission']}/{e['timestamp']}"
        for e in evidence_dirs
        if not e["manifest"]["present"]
    ],
}
(EV / "evidence_crosscheck.json").write_text(
    json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
)
print(json.dumps({
    "mission_count": result["mission_count"],
    "status_counts": result["status_counts"],
    "dependency_gate_ok": result["dependency_gate_ok"],
    "dependency_issues": dep_issues,
    "tracker_evidence_refs": result["tracker_evidence_refs"],
    "blueprint_evidence_refs": result["blueprint_evidence_refs"],
    "missing_evidence_refs": missing_refs,
    "manifest_mismatches": result["manifest_mismatches"],
    "manifest_missing_files": result["manifest_missing_files"],
    "evidence_without_acceptance": result["evidence_without_acceptance"],
    "evidence_without_mission_report": result["evidence_without_mission_report"],
    "evidence_without_manifest": result["evidence_without_manifest"],
}, ensure_ascii=False, indent=2))
