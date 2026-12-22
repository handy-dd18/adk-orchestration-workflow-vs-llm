"""Send inquiries to one orchestration and append one JSON line per run.

    uv run python -m measure.run --mode W --repeat 10 --out results/main.jsonl

Needs STEPS_URL, COORDINATOR_URL, PROJECT_ID and gcloud login. No project ID, URL or token is
written to the output.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import httpx

REGION = "us-central1"
PRICE_IN, PRICE_OUT = 0.30 / 1e6, 2.50 / 1e6  # USD per token, Gemini 3.5 Flash-Lite, global
BUDGET_USD = 15.0
RUN_SECONDS = 180  # give up on one run after this
RESULTS = Path("results")
WORKFLOWS = {"W": "exp2-main", "H": "exp2-hybrid"}
APPROVE = {"": None, "yes": True, "no": False}


def gcloud(*args: str) -> str:
    return subprocess.run(
        ["gcloud", *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def spent() -> float:
    """Model cost of every run recorded so far, from the token counts."""
    total = 0.0
    for file in RESULTS.rglob("*.jsonl"):
        for line in file.read_text(encoding="utf-8").splitlines():
            total += json.loads(line).get("usd", 0.0)
    return total


class Client:
    def __init__(self, approve: bool | None = None, workflow: str = "exp2-main") -> None:
        self.approve = approve
        self.http = httpx.AsyncClient(timeout=630)
        self.steps = os.environ["STEPS_URL"]
        self.coordinator = os.environ["COORDINATOR_URL"]
        self.executions = (
            f"https://workflowexecutions.googleapis.com/v1/projects/{os.environ['PROJECT_ID']}"
            f"/locations/{REGION}/workflows/{workflow}/executions"
        )
        self.issued = 0.0

    def refresh(self) -> None:
        if time.time() - self.issued > 1800:
            self.identity = {"Authorization": f"Bearer {gcloud('auth', 'print-identity-token')}"}
            self.access = {"Authorization": f"Bearer {gcloud('auth', 'print-access-token')}"}
            self.issued = time.time()

    async def decide(self, name: str, approve: bool) -> bool:
        """Answer the approval the execution is waiting for, if there is one."""
        # This method takes the project number only, as in the name of the execution, not the ID.
        url = f"https://workflowexecutions.googleapis.com/v1/{name}/callbacks"
        reply = await self.http.get(url, headers=self.access)
        reply.raise_for_status()
        waiting = reply.json().get("callbacks", [])
        for callback in waiting:
            url = f"https://workflowexecutions.googleapis.com/v1/{callback['name']}"
            sent = await self.http.post(url, headers=self.access, json={"approved": approve})
            sent.raise_for_status()
        return bool(waiting)

    async def workflow(self, message: str, run_id: str, fault: str) -> dict:
        approvals = 0
        argument = json.dumps({"message": message, "run_id": run_id, "fault": fault})
        response = await self.http.post(
            self.executions, headers=self.access, json={"argument": argument}
        )
        response.raise_for_status()
        name = response.json()["name"]
        execution = name.rsplit("/", 1)[-1]
        deadline = time.time() + RUN_SECONDS
        while True:
            if time.time() > deadline:
                raise TimeoutError(execution)
            await asyncio.sleep(1)
            reply = await self.http.get(f"{self.executions}/{execution}", headers=self.access)
            if reply.status_code >= 500 or reply.status_code == 429:
                continue
            reply.raise_for_status()
            data = reply.json()
            if data["state"] not in ("ACTIVE", "QUEUED"):
                break
            if self.approve is not None and not approvals:
                approvals += await self.decide(name, self.approve)
        entries = await self.http.get(
            f"{self.executions}/{execution}/stepEntries",
            headers=self.access,
            params={"pageSize": 1},
        )
        result = json.loads(data.get("result") or "{}")
        reason = result.get("reason")
        if isinstance(reason, dict):  # drop headers and URLs
            reason = {k: reason.get(k) for k in ("code", "tags", "message") if k in reason}
        return {
            "answer": result.get("answer", ""),
            "outcome": result.get("outcome"),
            "reason": reason,
            "failure": None if data["state"] == "SUCCEEDED" else data["state"],
            "seconds": float(data["duration"].rstrip("s")),
            "execution": execution,
            "approvals": approvals,
            "workflow_steps": entries.json().get("totalSize") if entries.is_success else None,
        }

    async def llm(self, message: str, run_id: str, fault: str, variant: str) -> dict:
        response = await self.http.post(
            f"{self.coordinator}/inquiries",
            headers=self.identity,
            json={"message": message, "run_id": run_id, "fault": fault, "variant": variant},
        )
        if response.is_error:
            return {"answer": "", "failure": f"http {response.status_code}", "seconds": None}
        result = response.json()
        result["approvals"] = 0
        while result.get("approval_id") and self.approve is not None:
            response = await self.http.post(
                f"{self.coordinator}/approvals",
                headers=self.identity,
                json={
                    "run_id": run_id,
                    "approval_id": result["approval_id"],
                    "approved": self.approve,
                },
            )
            response.raise_for_status()
            after = response.json()
            for key in ("seconds", "llm_calls", "input_tokens", "output_tokens"):
                after[key] += result[key]
            result = {**after, "approvals": result["approvals"] + 1}
        return result

    async def run(self, case: dict, mode: str, fault: str, i: int) -> dict:
        self.refresh()
        run_id = uuid.uuid4().hex[:12]
        started = time.time()
        if mode in ("W", "H"):
            result = await self.workflow(case["message"], run_id, fault)
        else:
            result = await self.llm(case["message"], run_id, fault, mode)
        wall = time.time() - started
        reply = await self.http.get(f"{self.steps}/runs/{run_id}", headers=self.identity)
        reply.raise_for_status()
        calls = reply.json()
        own = {k: result.pop(k, 0) for k in ("llm_calls", "input_tokens", "output_tokens")}
        total = {k: v + sum(c.get(k) or 0 for c in calls) for k, v in own.items()}
        return {
            "run_id": run_id,
            "case": case["id"],
            "mode": mode,
            "fault": fault,
            "repeat": i,
            "started_at": round(started, 3),
            "wall_seconds": round(wall, 3),
            **result,
            "orchestrator": own,
            **total,
            "usd": total["input_tokens"] * PRICE_IN + total["output_tokens"] * PRICE_OUT,
            "calls": calls,
        }


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", required=True, choices=["W", "L", "L-min", "L-t0", "H"])
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--fault", default="")
    parser.add_argument("--cases", default="", help="comma separated; all when empty")
    parser.add_argument("--concurrency", type=int, default=6)
    parser.add_argument("--inputs", default="measure/inputs.json")
    parser.add_argument("--approve", default="", choices=list(APPROVE))
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    cases = json.loads(Path(args.inputs).read_text(encoding="utf-8"))
    wanted = set(args.cases.split(",")) if args.cases else {c["id"] for c in cases}
    jobs = [(c, i) for i in range(args.repeat) for c in cases if c["id"] in wanted]
    base, new = spent(), 0.0
    client, gate = (
        Client(APPROVE[args.approve], WORKFLOWS.get(args.mode, "")),
        asyncio.Semaphore(args.concurrency),
    )
    client.refresh()
    out = Path(args.out)

    async def one(case: dict, i: int) -> None:
        nonlocal new
        async with gate:
            if base + new >= BUDGET_USD:
                print("budget reached, skipped", case["id"], i)
                return
            try:
                row = await client.run(case, args.mode, args.fault, i)
            except Exception as exc:  # keep the run in the data instead of dropping it
                row = {
                    "case": case["id"],
                    "mode": args.mode,
                    "fault": args.fault,
                    "repeat": i,
                    "failure": f"harness: {type(exc).__name__}",
                    "calls": [],
                }
            new += row.get("usd", 0.0)
            with out.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
            path = " ".join(c["step"] for c in row["calls"])
            print(args.mode, args.fault, case["id"], i, row.get("failure"), path, flush=True)

    await asyncio.gather(*(one(c, i) for c, i in jobs))
    print(f"runs {len(jobs)}, this batch ${new:.4f}, total ${base + new:.4f}")


if __name__ == "__main__":
    asyncio.run(main())
