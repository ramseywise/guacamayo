"""`telemetry --shapes`: a weekly canary for transcript format changes (#212 item 3).

`sessions.py` reads named fields and ignores whatever it does not recognise, so a format
change shows up as a signal that quietly reads 0. This scans the transcripts on disk for
the names they use (record types, subtypes, field names, content block types, usage
fields) and compares them with the committed `evals/transcript-shapes/known.json`:

- blocker: a name the parser reads (`parser_reads` in that file) is in no transcript
- digest: a name the file does not list yet, or a name the parser reads that `rare` lists
  and no transcript on disk still holds. A field used by a few dozen transcripts leaves the
  disk when those age out, which is not a format change.

One row per run goes to `.sounding/eval-results.jsonl`. `known.json` is tracked in a public
repo, so only schema names are collected: values of `type` and `subtype`, and key names,
never any other value. Anything that does not look like an identifier is dropped.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

CATEGORIES = (
    "record_types",
    "subtypes",
    "record_fields",
    "message_fields",
    "usage_fields",
    "block_types",
    "block_fields",
)

# A scan showing less than this share of the names the parser reads is a bad scan (wrong
# or near-empty folder), not a format that dropped half of itself at once.
MIN_READ_SHARE = 0.5

_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]{0,59}$")
_REPO_ROOT = Path(__file__).resolve().parents[2]
_KNOWN_PATH = _REPO_ROOT / "evals" / "transcript-shapes" / "known.json"

Names = dict[str, set[str]]


@dataclass
class Scan:
    transcripts: int = 0
    names: Names = field(default_factory=lambda: {c: set() for c in CATEGORIES})

    def add(self, category: str, name: object) -> None:
        if isinstance(name, str) and _NAME.match(name):
            self.names[category].add(name)

    def add_record(self, record: dict[str, Any]) -> None:
        rtype = record.get("type")
        self.add("record_types", rtype)
        subtype = record.get("subtype")
        if all(isinstance(n, str) and _NAME.match(n) for n in (rtype, subtype)):
            self.names["subtypes"].add(f"{rtype}/{subtype}")
        for key in record:
            self.add("record_fields", key)
        if isinstance(meta := record.get("compactMetadata"), dict):
            for key in meta:
                self.add("record_fields", f"compactMetadata.{key}")
        if isinstance(message := record.get("message"), dict):
            self._add_message(message)

    def _add_message(self, message: dict[str, Any]) -> None:
        for key in message:
            self.add("message_fields", key)
        if isinstance(usage := message.get("usage"), dict):
            for key in usage:
                self.add("usage_fields", key)
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            self.add("block_types", block.get("type"))
            for key in block:
                self.add("block_fields", f"{block.get('type')}.{key}")


def scan(projects_dir: Path) -> Scan:
    """Collect the names used by the transcripts the parser reads: sessions and subagents."""
    paths = {p for p in projects_dir.rglob("*.jsonl") if "/subagents/" not in str(p)}
    paths.update(projects_dir.rglob("*/subagents/*.jsonl"))
    result = Scan()
    for path in sorted(paths):
        result.transcripts += 1
        with path.open(encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if isinstance(record, dict):
                    result.add_record(record)
    return result


@dataclass
class Report:
    tier: str  # "blocker" | "digest" | "clean" | "bad-scan"
    transcripts: int
    missing: list[str] = field(default_factory=list)  # "category:name" the parser reads
    new: list[str] = field(default_factory=list)  # "category:name" not in known.json
    rare_missing: list[str] = field(default_factory=list)  # read, listed as rare, not found

    def notes(self) -> str:
        parts = [f"{self.transcripts} transcripts"]
        if self.tier == "bad-scan":
            parts.append("too few of the parser's names found; nothing was compared")
        if self.missing:
            parts.append(f"parser reads, not found: {', '.join(self.missing)}")
        if self.rare_missing:
            parts.append(f"parser reads, rare, not found: {', '.join(self.rare_missing)}")
        if self.new:
            parts.append(f"new: {', '.join(self.new)}")
        if self.tier == "clean":
            parts.append("no new names, none missing")
        return "; ".join(parts)


def compare(found: Scan, known: dict[str, Any]) -> Report:
    reads = [(c, n) for c in CATEGORIES for n in known.get("parser_reads", {}).get(c, [])]
    absent = [(c, n) for c, n in reads if n not in found.names[c]]
    if not found.transcripts or len(reads) - len(absent) < len(reads) * MIN_READ_SHARE:
        return Report("bad-scan", found.transcripts)
    rare = known.get("rare", {})
    missing = [f"{c}:{n}" for c, n in absent if n not in rare.get(c, [])]
    rare_missing = [f"{c}:{n}" for c, n in absent if n in rare.get(c, [])]
    listed = known.get("names", {})
    new = [f"{c}:{n}" for c in CATEGORIES for n in sorted(found.names[c] - set(listed.get(c, [])))]
    tier = "blocker" if missing else "digest" if new or rare_missing else "clean"
    return Report(tier, found.transcripts, missing, new, rare_missing)


def result_row(report: Report, now: datetime) -> dict[str, Any]:
    """The run as one eval-results.jsonl row (schema in `src/tools/jobs/eval-runner.sh`)."""
    status = {"blocker": "fail", "bad-scan": "error"}.get(report.tier, "pass")
    return {
        "date": now.strftime("%Y-%m-%dT%H:%M:%S"),
        "repo": "guacamayo",
        "skill": "transcript-shapes",
        "eval_id": report.tier,
        "status": status,
        "score": 1.0 if status == "pass" else 0.0,
        "notes": report.notes(),
    }


def updated_known(found: Scan, known: dict[str, Any]) -> dict[str, Any]:
    """`known` with the scanned names added. Names are never removed, because a rare one
    can leave the disk for a while; `parser_reads` is edited by hand."""
    listed = known.get("names", {})
    return {
        **known,
        "names": {c: sorted(found.names[c] | set(listed.get(c, []))) for c in CATEGORIES},
    }


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="telemetry --shapes", description="Check transcript shapes")
    p.add_argument("--projects-dir", default="~/.claude/projects")
    p.add_argument("--known", default=str(_KNOWN_PATH))
    p.add_argument("--results", default=str(_REPO_ROOT / ".sounding" / "eval-results.jsonl"))
    p.add_argument("--dry-run", action="store_true", help="Print the result, write no row")
    p.add_argument(
        "--update-known", action="store_true", help="Add the scanned names to known.json"
    )
    args = p.parse_args(argv)

    known_path = Path(args.known).expanduser()
    known = json.loads(known_path.read_text(encoding="utf-8"))
    found = scan(Path(args.projects_dir).expanduser())
    report = compare(found, known)

    if args.update_known and report.tier != "bad-scan":
        known_path.write_text(
            json.dumps(updated_known(found, known), indent=2) + "\n", encoding="utf-8"
        )
        print(f"Shapes: added {len(report.new)} names -> {known_path}")
    elif not args.dry_run:
        results = Path(args.results).expanduser()
        results.parent.mkdir(parents=True, exist_ok=True)
        with results.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(result_row(report, datetime.now().astimezone())) + "\n")
    print(f"Shapes: {report.tier} — {report.notes()}")
    return 1 if report.tier == "bad-scan" else 0
