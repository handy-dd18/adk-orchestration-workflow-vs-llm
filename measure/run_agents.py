"""Send inquiries to the role agents on Agent Runtime, one at a time on a fixed interval.

    uv run python -m measure.run_agents --modes W,L --repeat 5 --interval 60 --out NAME

Writes results-agent-runtime/NAME.raw.jsonl. measure.collect joins it with the agents' logs.
Needs PROJECT_ID, INFRA_OUTPUT and STARTED (epoch seconds of the first deploy). No project ID,
resource name or token is written to the output.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
import uuid
from pathlib import Path

import google.auth
import httpx
from google.auth.transport.requests import Request

from role_agents.client import VERSION, approval_reply, envelope, read_task
from role_agents.deploy import client, deployed, url

RESULTS = Path("results-agent-runtime")
STOP_USD = 25.0
RUN_SECONDS = 300
AGENT_HOUR_USD = 0.085 + 2 * 0.009
BEFORE_USD = 2.5  # the Cloud Run version: 2.09 for the model, about 0.4 for Workflows
RUN_USD = {"W": 0.006, "L": 0.012}  # generous guesses until the logs are joined
EXECUTIONS = "https://workflowexecutions.googleapis.com/v1"


def spent() -> float:
    """Upper bound of the whole experiment: every agent billed since the first deploy."""
    hours = (time.time() - float(os.environ["STARTED"])) / 3600
    total = BEFORE_USD + hours * 6 * AGENT_HOUR_USD
    for file in RESULTS.glob("*.raw.jsonl"):
        for line in file.read_text(encoding="utf-8").splitlines():
            total += RUN_USD[json.loads(line)["mode"]]
    return total


class Api:
    def __init__(self) -> None:
        self.http = httpx.AsyncClient(timeout=RUN_SECONDS)
        self.credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        self.orchestrator = None
        self.parent = (
            f"projects/{os.environ['PROJECT_ID']}/locations/us-central1/workflows/exp2ar-main"
        )

    def headers(self) -> dict[str, str]:
        if not self.credentials.valid:
            self.credentials.refresh(Request())
        return {"Authorization": f"Bearer {self.credentials.token}"}

    async def workflow(self, message: str, run_id: str, fault: str, wait: float) -> dict:
        argument = {"message": message, "run_id": run_id, "fault": fault, "first_wait": wait}
        reply = await self.http.post(
            f"{EXECUTIONS}/{self.parent}/executions",
            headers=self.headers(),
            json={"argument": json.dumps(argument)},
        )
        reply.raise_for_status()
        name = reply.json()["name"]
        deadline = time.time() + RUN_SECONDS
        while True:
            if time.time() > deadline:
                raise TimeoutError
            await asyncio.sleep(1)
            reply = await self.http.get(f"{EXECUTIONS}/{name}", headers=self.headers())
            if reply.status_code >= 500 or reply.status_code == 429:
                continue
            reply.raise_for_status()
            data = reply.json()
            if data["state"] not in ("ACTIVE", "QUEUED"):
                break
        entries = await self.http.get(
            f"{EXECUTIONS}/{name}/stepEntries", headers=self.headers(), params={"pageSize": 1}
        )
        result = json.loads(data.get("result") or "{}")
        reason = result.get("reason")
        if isinstance(reason, str) and reason.startswith("{"):
            reason = json.loads(reason)
        if isinstance(reason, dict):  # drop headers and URLs
            reason = {k: reason[k] for k in ("code", "tags") if k in reason}
        return {
            "answer": result.get("answer", ""),
            "outcome": result.get("outcome"),
            "reason": reason,
            "failure": None if data["state"] == "SUCCEEDED" else data["state"],
            "seconds": float(data["duration"].rstrip("s")),
            "execution": name.rsplit("/", 1)[-1],
            "workflow_steps": entries.json().get("totalSize") if entries.is_success else None,
        }

    async def llm(self, message: str, run_id: str, fault: str) -> dict:
        reply = await self.http.post(
            f"{url(self.orchestrator)}/message:send",
            headers=self.headers() | VERSION,
            json=envelope(message, run_id, fault),
        )
        if reply.is_error:
            return {"answer": "", "failure": f"http {reply.status_code}"}
        state, text = read_task(reply.json())
        done = state == "TASK_STATE_COMPLETED"
        return {"answer": text.strip(), "failure": None if done else state}

    async def approval(self, message: str, approved: bool, wait: float) -> list[str]:
        """Pause for an approval over A2A, wait, and resume. Returns the two states."""
        run_id = uuid.uuid4().hex[:12]
        first = envelope(message, run_id, "")
        first["metadata"]["approval"] = True
        target = f"{url(self.orchestrator)}/message:send"
        one = await self.http.post(target, headers=self.headers() | VERSION, json=first)
        one.raise_for_status()
        task = one.json()["task"]
        states = [task["status"]["state"]]
        if states[0] == "TASK_STATE_INPUT_REQUIRED":
            await asyncio.sleep(wait)
            second = approval_reply(task, run_id, approved)
            two = await self.http.post(target, headers=self.headers() | VERSION, json=second)
            states += list(read_task(two.json())) if two.is_success else [f"http {two.status_code}"]
        return states


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--modes", required=True, help="W, L or W,L (then they alternate)")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--faults", default="", help="comma separated; none when empty")
    parser.add_argument("--cases", default="", help="comma separated; all when empty")
    parser.add_argument("--inputs", default="measure/inputs.json")
    parser.add_argument("--interval", type=float, default=60, help="seconds between two starts")
    parser.add_argument("--first-wait", type=float, default=1, help="W: before the first retry")
    parser.add_argument("--tag", default="", help="written to each row, e.g. the condition")
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    cases = json.loads(Path(args.inputs).read_text(encoding="utf-8"))
    if args.cases:
        cases = [c for c in cases if c["id"] in args.cases.split(",")]
    jobs = [
        (mode, fault, case, i)
        for i in range(args.repeat)
        for fault in args.faults.split(",")
        for case in cases
        for mode in args.modes.split(",")
    ]
    api = Api()
    if "L" in args.modes:
        api.orchestrator = deployed(client())["orchestrator"]
    RESULTS.mkdir(exist_ok=True)
    out = RESULTS / f"{args.out}.raw.jsonl"

    async def one(mode: str, fault: str, case: dict, i: int) -> None:
        run_id = uuid.uuid4().hex[:12]
        started = time.time()
        try:
            if mode == "W":
                result = await api.workflow(case["message"], run_id, fault, args.first_wait)
            else:
                result = await api.llm(case["message"], run_id, fault)
        except Exception as exc:  # keep the run in the data instead of dropping it
            result = {"answer": "", "failure": f"harness: {type(exc).__name__}"}
        row = {
            "run_id": run_id,
            "case": case["id"],
            "mode": mode,
            "fault": fault,
            "repeat": i,
            "tag": args.tag,
            "started_at": round(started, 3),
            "wall_seconds": round(time.time() - started, 3),
            **result,
        }
        with out.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        shown = (mode, fault or "-", case["id"], i, f"{row['wall_seconds']:.1f}s", row["failure"])
        print(*shown, row.get("outcome", ""), row["answer"][:30], flush=True)

    running = []
    begin = time.time()
    for n, job in enumerate(jobs):
        await asyncio.sleep(max(0, begin + n * args.interval - time.time()))
        if spent() >= STOP_USD:
            print(f"stopped at the budget: {spent():.2f} USD")
            break
        running.append(asyncio.create_task(one(*job)))
    await asyncio.gather(*running)
    print(f"done {len(running)}/{len(jobs)}, upper bound so far {spent():.2f} USD")


if __name__ == "__main__":
    asyncio.run(main())
