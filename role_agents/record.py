"""One log line per call of an agent. The measurement reads them back by run ID."""

from __future__ import annotations

import contextvars
import json
from collections import Counter

_CURRENT: contextvars.ContextVar[dict] = contextvars.ContextVar("record")
# (run, role) -> calls so far. In memory: each agent runs as one instance.
ATTEMPTS: Counter = Counter()


def current() -> dict:
    return _CURRENT.get()


def begin(role: str, run_id: str, fault: str) -> dict:
    ATTEMPTS[(run_id, role)] += 1
    record = {
        "role": role,
        "run_id": run_id,
        "fault": fault,
        "attempt": ATTEMPTS[(run_id, role)],
        "llm_calls": 0,
        "input_tokens": 0,
        "output_tokens": 0,
    }
    _CURRENT.set(record)
    return record


def write(record: dict) -> None:
    failed = record.get("state") != "completed"
    line = {"severity": "WARNING" if failed else "INFO", "message": "role_call", **record}
    print(json.dumps(line, ensure_ascii=False), flush=True)
