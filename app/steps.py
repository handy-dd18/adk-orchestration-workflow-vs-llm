"""The steps service: three agents and two mock APIs, with a call record per run."""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from . import telemetry
from .agents import build_agents, new_usage, run_step
from .data import ORDERS, POLICIES

app = FastAPI()
telemetry.setup(app, "steps")
AGENTS = build_agents()

# run_id -> list of calls. Kept in memory: the service runs as one instance.
CALLS: dict[str, list[dict]] = defaultdict(list)

API_SECONDS = 0.5  # usual response time of the mock APIs, long enough to see calls overlap
SLOW_SECONDS = {"F3": 3, "F4": 30}
STEPS = ("triage", "plan", "get_order", "search_policy", "draft", "review", "check_privacy")
PRIVATE = re.compile(r"[\w.+-]+@[\w-]+\.\w+|0\d{1,4}-?\d{1,4}-?\d{3,4}")  # mail or phone


def error(status: int, code: str) -> JSONResponse:
    return JSONResponse({"error": code}, status_code=status)


async def injected(step: str, attempt: int, fault: str) -> Response | None:
    """The fault named by the caller. Returns a response to send instead of the real one."""
    if step == "get_order":
        if fault == "F1" and attempt == 1 or fault == "F2":
            return error(503, "unavailable")
        if fault in SLOW_SECONDS:
            await asyncio.sleep(SLOW_SECONDS[fault])
    if step == "search_policy":
        if fault == "F5":
            return error(503, "unavailable")
        if fault == "F6":
            broken = json.dumps({"articles": POLICIES["return"]}, ensure_ascii=False)[:70]
            return Response(broken, media_type="application/json")
    if step == "triage" and fault == "F7":
        return JSONResponse({"category": "unknown", "order_id": "A-1001"})
    if step == "plan" and fault == "F7":
        return JSONResponse({"categories": ["unknown"], "order_ids": ["A-1001"]})
    if step == "draft" and fault == "F8":
        return JSONResponse({"answer": ""})
    return None


async def execute(step: str, body: dict, usage: dict) -> Response:
    if step in ("get_order", "search_policy"):
        await asyncio.sleep(API_SECONDS)
    if step == "get_order":
        order = ORDERS.get(str(body.get("order_id")))
        return JSONResponse(order) if order else error(404, "not_found")
    if step == "search_policy":
        articles = POLICIES.get(str(body.get("category")))
        return JSONResponse({"articles": articles}) if articles else error(400, "bad_category")
    if step == "check_privacy":
        found = PRIVATE.findall(str(body.get("answer")))
        return JSONResponse({"ok": not found, "found": len(found)})
    try:
        output, used = await run_step(AGENTS[step], step, body)
    except Exception as exc:  # the caller sees a retryable status, the log keeps the cause
        print(json.dumps({"severity": "ERROR", "step": step, "error": repr(exc)[:500]}), flush=True)
        return error(503, "agent_failed")
    usage.update(used)
    return JSONResponse(output)


@app.post("/steps/{step}")
async def call_step(step: str, request: Request) -> Response:
    if step not in STEPS:
        return error(404, "unknown_step")
    body = await request.json()
    run_id = request.headers.get("x-run-id", "none")
    fault = request.headers.get("x-fault", "")
    calls = CALLS[run_id]
    record = {
        "seq": len(calls) + 1,
        "step": step,
        "attempt": sum(c["step"] == step for c in calls) + 1,
        "start": time.time(),
        "end": None,
        "status": None,
        "input": body,
    }
    calls.append(record)
    usage = new_usage()
    response = await injected(step, record["attempt"], fault)
    if response is None:
        response = await execute(step, body, usage)
    record.update(
        end=time.time(),
        status=response.status_code,
        output=response.body.decode(),
        **usage,
    )
    log = {k: v for k, v in record.items() if k not in ("input", "output")}
    print(json.dumps({"severity": "INFO", "message": "step", "run_id": run_id, **log}), flush=True)
    return response


@app.get("/runs/{run_id}")
async def get_run(run_id: str) -> list[dict]:
    return CALLS.get(run_id, [])
