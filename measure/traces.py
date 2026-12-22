"""How many traces one run leaves, and which agents share a trace. Reads Cloud Trace only.

uv run python -m measure.traces main
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter

import google.auth
from google.auth.transport.requests import AuthorizedSession

from .collect import stamp
from .run_agents import RESULTS


def read_traces(start: float, end: float) -> list[dict]:
    scope = "https://www.googleapis.com/auth/cloud-platform"
    http = AuthorizedSession(google.auth.default(scopes=[scope])[0])
    url = f"https://cloudtrace.googleapis.com/v1/projects/{os.environ['PROJECT_ID']}/traces"
    query = {"startTime": stamp(start), "endTime": stamp(end), "view": "COMPLETE", "pageSize": 100}
    found = []
    while True:
        reply = http.get(url, params=query)
        reply.raise_for_status()
        page = reply.json()
        found += page.get("traces", [])
        if not page.get("nextPageToken"):
            return found
        query["pageToken"] = page["nextPageToken"]


def agents(trace: dict) -> tuple[str, ...]:
    names = {s["name"].split()[-1] for s in trace["spans"] if s["name"].startswith("invoke_agent")}
    return tuple(sorted(names))


def main(name: str) -> None:
    rows = [json.loads(x) for x in (RESULTS / f"{name}.jsonl").read_text("utf-8").splitlines()]
    end = rows[-1]["started_at"] + rows[-1]["wall_seconds"] + 5
    traces = read_traces(rows[0]["started_at"] - 1, end)
    for mode in ("W", "L"):
        mine = [r for r in rows if r["mode"] == mode]
        calls = sum(c.get("reached", True) for r in mine for c in r["calls"])
        print(f"{mode}: {len(mine)} runs, {calls} calls to role agents")
    print("traces:", len(traces))
    for names, count in Counter(map(agents, traces)).most_common():
        print(f"{count:5} {', '.join(names)}")


if __name__ == "__main__":
    main(sys.argv[1])
