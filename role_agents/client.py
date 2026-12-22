"""Calls a role agent over A2A. One attempt; the orchestrator decides about another."""

from __future__ import annotations

import asyncio
import json
import os
import time
import uuid

import httpx

from .record import current

ROLES = ("triage", "order", "policy", "draft", "review")
VERSION = {"A2A-Version": "1.0"}  # without it the server assumes 0.3 and answers 400
APPROVAL_CALL = "adk_request_confirmation"
_credentials = None


def _token() -> str:
    global _credentials
    import google.auth
    from google.auth.transport.requests import Request

    if _credentials is None:
        _credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
    if not _credentials.valid:
        _credentials.refresh(Request())
    return _credentials.token


async def _headers() -> dict[str, str]:
    if os.environ.get("A2A_AUTH") == "none":
        return VERSION
    return VERSION | {"Authorization": f"Bearer {await asyncio.to_thread(_token)}"}


def envelope(text: str, run_id: str, fault: str) -> dict:
    return {
        "message": {
            "messageId": uuid.uuid4().hex,
            "role": "ROLE_USER",
            "parts": [{"text": text}],
        },
        "metadata": {"run_id": run_id, "fault": fault},
    }


def read_task(body: dict) -> tuple[str, str]:
    """(state, text) of the reply to message:send."""
    task = body.get("task", {})
    state = task.get("status", {}).get("state", "TASK_STATE_UNSPECIFIED")
    parts = [p for a in task.get("artifacts", []) for p in a.get("parts", [])]
    return state, "".join(p.get("text", "") for p in parts)


async def _send(role: str, body: dict, timeout: float) -> dict:
    record = current()
    url = f"{os.environ[role.upper() + '_URL']}/message:send"
    payload = envelope(json.dumps(body, ensure_ascii=False), record["run_id"], record["fault"])
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(url, json=payload, headers=await _headers())
    except httpx.TimeoutException:
        return {"status": "error", "error": "timeout"}
    except httpx.HTTPError as exc:
        return {"status": "error", "error": type(exc).__name__}
    if response.status_code >= 400:
        # The body names the project and the agent, so only the status goes to the model and log.
        return {"status": "error", "code": response.status_code}
    state, text = read_task(response.json())
    if state != "TASK_STATE_COMPLETED":
        # A failure inside the agent arrives as HTTP 200. Same meaning as the 503 of the
        # Cloud Run version, and the workflow maps it to the same code.
        return {"status": "error", "code": 503, "error": state}
    try:
        return {"status": "ok", "result": json.loads(text)}
    except json.JSONDecodeError:
        return {"status": "ok", "result": text}


async def call_role(role: str, body: dict, timeout: float) -> dict:
    started = time.time()
    result = await _send(role, body, timeout)
    call = {"role": role, "start": started, "end": time.time(), "status": result["status"]}
    call |= {k: result[k] for k in ("code", "error") if k in result}
    current().setdefault("sent", []).append(call)
    return result


def approval_reply(task: dict, run_id: str, approved: bool) -> dict:
    """The message that resumes a task paused by ADK's tool confirmation."""
    parts = task["status"]["message"]["parts"]
    call = next(p["data"] for p in parts if p.get("data", {}).get("name") == APPROVAL_CALL)
    answer = {"id": call["id"], "name": APPROVAL_CALL, "response": {"confirmed": approved}}
    payload = envelope("", run_id, "")
    payload["metadata"]["approval"] = True
    payload["message"] |= {
        "taskId": task["id"],
        "contextId": task["contextId"],
        "parts": [{"data": answer, "metadata": {"adk_type": "function_response"}}],
    }
    return payload
