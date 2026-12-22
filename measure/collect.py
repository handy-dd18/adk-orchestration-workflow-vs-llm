"""Join the raw rows with the agents' log lines: calls, tokens, cost and failed attempts.

uv run python -m measure.collect NAME [NAME ...]
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections import defaultdict
from datetime import UTC, datetime

from .run import PRICE_IN, PRICE_OUT
from .run_agents import RESULTS


def stamp(seconds: float) -> str:
    return datetime.fromtimestamp(seconds, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def read_logs(start: float, end: float) -> list[dict]:
    """role_call lines of the agents and call_failed lines of the workflow."""
    query = (
        f'timestamp>="{stamp(start - 5)}" AND timestamp<="{stamp(end + 400)}" AND '
        '(jsonPayload.message=("role_call" OR "call_failed") OR textPayload:"role_call")'
    )
    out = subprocess.run(
        ["gcloud", "logging", "read", query, "--format=json", "--limit=20000"]
        + [f"--project={os.environ['PROJECT_ID']}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    lines = []
    for entry in json.loads(out):
        payload = entry.get("jsonPayload")
        if payload is None:
            try:
                payload = json.loads(entry["textPayload"])
            except json.JSONDecodeError:
                continue
        payload["logged_at"] = entry["timestamp"]
        lines.append(payload)
    return lines


def join(row: dict, lines: list[dict]) -> dict:
    calls = sorted((x for x in lines if x["message"] == "role_call"), key=lambda x: x["start"])
    own = [c for c in calls if c["role"] == "orchestrator"]
    roles = [c for c in calls if c["role"] != "orchestrator"]
    # Attempts that failed, as the caller saw them. A 429 never reaches the called agent.
    if row["mode"] == "W":
        failed = [
            {k: x.get(k) for k in ("role", "code", "tags", "logged_at")}
            for x in lines
            if x["message"] == "call_failed"
        ]
        failed.sort(key=lambda x: x["logged_at"])
    else:
        failed = [s for c in own for s in c.get("sent", []) if s["status"] == "error"]
    total = {
        k: int(sum(c.get(k) or 0 for c in calls))
        for k in ("llm_calls", "input_tokens", "output_tokens")
    }
    return {
        **row,
        **total,
        "usd": total["input_tokens"] * PRICE_IN + total["output_tokens"] * PRICE_OUT,
        "agent_seconds": round(sum(c["end"] - c["start"] for c in calls), 3),
        "failed_attempts": failed,
        "orchestrator": own,
        "calls": roles,
    }


def main() -> None:
    for name in sys.argv[1:]:
        raw = (RESULTS / f"{name}.raw.jsonl").read_text(encoding="utf-8").splitlines()
        rows = [json.loads(line) for line in raw]
        by_run = defaultdict(list)
        starts = [r["started_at"] for r in rows]
        for line in read_logs(min(starts), max(starts)):
            by_run[line.get("run_id")].append(line)
        joined = [join(r, by_run[r["run_id"]]) for r in rows]
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in joined)
        if os.environ["PROJECT_ID"] in text:
            raise SystemExit("the project ID is in the rows; nothing written")
        (RESULTS / f"{name}.jsonl").write_text(text, encoding="utf-8")
        empty = sum(not r["calls"] for r in joined)
        print(name, len(joined), f"${sum(r['usd'] for r in joined):.4f}", f"without logs: {empty}")


if __name__ == "__main__":
    main()
