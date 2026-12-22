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


STEP = {"order": "get_order", "policy": "search_policy"}
DATA_TIMEOUT = 20


def parsed(text: str | None) -> dict:
    try:
        value = json.loads(text or "")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def as_step(call: dict) -> dict:
    """A role call in the shape measure.analyze knows from the Cloud Run version."""
    role, output = call["role"], call.get("output", "")
    shown = {
        **{k: v for k, v in call.items() if k not in ("role", "message", "logged_at", "run_id")},
        "step": STEP.get(role, role),
        "status": 200 if call["state"] == "completed" else 503,
        "input": parsed(call.get("input")),
        "output": json.dumps({"answer": output.strip()}, ensure_ascii=False)
        if role == "draft"
        else output,
    }
    if role in STEP:
        shown["limit"] = DATA_TIMEOUT
    return shown


def unreached(failure: dict) -> dict:
    """An attempt refused before the agent (429, 403). The agent has no log line for it."""
    at = failure.get("start") or datetime.fromisoformat(failure["logged_at"]).timestamp()
    role = failure["role"]
    return {
        "step": STEP.get(role, role),
        "status": failure["code"],
        "start": at,
        "end": failure.get("end") or at,
        "input": {},
        "output": "",
        "reached": False,
    }


def mark_timeout(failure: dict, calls: list[dict]) -> None:
    """The agent finishes and logs a call even when its caller has stopped waiting."""
    at = failure.get("end") or datetime.fromisoformat(failure["logged_at"]).timestamp()
    for call in calls:
        if call["role"] == failure["role"] and call["start"] < at < call["end"] + 1:
            call["caller_gave_up"] = True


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
    for f in failed:
        if "imeout" in str(f.get("error") or f.get("tags")):
            mark_timeout(f, roles)
    refused = [
        unreached(f)
        for f in failed
        if (f.get("code") or 0) >= 400
        and not str(f.get("error") or f.get("tags")).count("TASK_STATE")
    ]
    seen = sorted([as_step(c) for c in roles] + refused, key=lambda x: x["start"])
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
        "refused_429": sum(c["status"] == 429 for c in refused),
        "orchestrator": {
            "llm_calls": sum(c["llm_calls"] for c in own),
            "input_tokens": sum(c["input_tokens"] for c in own),
            "output_tokens": sum(c["output_tokens"] for c in own),
            "sent": [s for c in own for s in c.get("sent", [])],
        },
        "seconds": row.get("seconds") or row["wall_seconds"],
        "calls": seen,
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
