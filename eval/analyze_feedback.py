"""Summarize anonymous ClaimAudit feedback labels from a JSONL file or server stdout logs.

Accepts either:
  - Pure JSONL exported from GET /api/feedback/export or FEEDBACK_LOG_PATH
  - Raw hosting stdout logs (e.g. Render logs) containing `CLAIMAUDIT_FEEDBACK {...}` lines

Usage:
    python eval/analyze_feedback.py path/to/feedback.jsonl
    python eval/analyze_feedback.py render.log --json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.app.feedback import LOG_PREFIX, summarize_feedback


def parse_feedback_lines(lines: list[str]) -> list[dict]:
    events: list[dict] = []
    for raw in lines:
        s = raw.strip()
        if not s:
            continue
        idx = s.find(LOG_PREFIX)
        if idx != -1:
            s = s[idx + len(LOG_PREFIX) :].strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("vote") in ("up", "down") and "item_type" in obj:
            events.append(obj)
    return events


def _print_table(title: str, table: dict) -> None:
    if not table:
        return
    print(f"\n### {title}\n")
    print("| Bucket | Up | Down | Down Rate |")
    print("| --- | ---: | ---: | ---: |")
    for k, stats in table.items():
        print(f"| `{k}` | {stats['up']} | {stats['down']} | {stats['down_rate']*100:.1f}% |")


def main() -> None:
    parser = argparse.ArgumentParser(description="Analyze anonymous ClaimAudit feedback logs.")
    parser.add_argument("path", type=Path, help="Path to feedback JSONL or raw server log")
    parser.add_argument("--json", action="store_true", help="Emit JSON summary")
    args = parser.parse_args()

    text = args.path.read_text(encoding="utf-8", errors="replace")
    events = parse_feedback_lines(text.splitlines())
    summary = summarize_feedback(events)

    if args.json:
        print(json.dumps(summary, indent=2))
        return

    print("## ClaimAudit Anonymous Feedback Summary\n")
    print(
        f"- Total labels: **{summary['total']}** "
        f"(👍 {summary['up']} / 👎 {summary['down']}, down rate **{summary['down_rate']*100:.1f}%**)"
    )
    if summary["down_reasons"]:
        print(f"- Down-vote reasons: `{summary['down_reasons']}`")
    if summary["verdict_confusion"]:
        print(f"- Verdict confusion (`predicted->expected`): `{summary['verdict_confusion']}`")

    _print_table("By Verdict", summary["by_verdict"])
    _print_table("By Confidence Bucket", summary["by_confidence_bucket"])
    _print_table("By Claim Type", summary["by_claim_type"])
    _print_table("By Re-Anchored", summary["by_reanchored"])
    _print_table("By Input Source Kind", summary["by_source_kind"])
    _print_table("By Audit Lens", summary["by_lens"])
    _print_table("By Model", summary["by_model"])


if __name__ == "__main__":
    main()
