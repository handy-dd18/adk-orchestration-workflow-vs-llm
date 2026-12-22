"""Orchestration L: an ADK agent decides which step to call next."""

from __future__ import annotations

import json
import os
import time

import httpx
from fastapi import FastAPI, HTTPException
from google.adk.agents import Agent
from google.adk.agents.invocation_context import LlmCallsLimitExceededError
from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.adk.tools import FunctionTool, ToolContext
from google.genai import types
from pydantic import BaseModel

from . import telemetry
from .agents import add_usage, build_model, new_usage
from .texts import ASK_ORDER_ID, ESCALATE

app = FastAPI()
telemetry.setup(app, "coordinator")

APPROVAL_CALL = "adk_request_confirmation"
MAX_LLM_CALLS = 20
API_TIMEOUT = 10
AGENT_TIMEOUT = 60

GOAL = """あなたは通販の問い合わせ対応の進行役です。
ツールを使って、問い合わせへの回答を作ってください。
最後の返信は、そのままお客様に送られます。回答の本文だけを書いてください。"""

PROCEDURE = f"""{GOAL}

次の手順を守ってください。
1. triage を呼び、分類と注文番号を得る。分類が return、shipping、billing、other のどれでもなければ、
   手順7へ進む。
2. 分類が return、shipping、billing のどれかで、注文番号がなければ、次の文だけを返して終わる：
   {ASK_ORDER_ID}
3. 分類が return、shipping、billing のどれかなら、get_order と search_policy を同時に呼ぶ。
   分類が other なら、search_policy だけを呼ぶ。
4. 得た注文情報と規約を渡して draft_answer を呼ぶ。
   注文情報を取得できなかったときは、order_info に「注文情報を取得できませんでした。」と書いて進む。
   注文が見つからなかったときは、order_info に「該当する注文が見つかりませんでした。」と書いて進む。
   規約を取得できなかったときは、手順7へ進む。
5. review_answer を呼ぶ。合格なら、手順8へ進む。
6. 不合格なら、指摘を feedback に渡して draft_answer と review_answer をもう1回だけ行う。
   合格なら、手順8へ進む。それでも不合格なら、手順7へ進む。
7. 次の文だけを返して終わる：
   {ESCALATE}
8. 合格した回答案を check_privacy に渡す。ok が false なら、手順7へ進む。
9. 回答案に「返金」という語があれば、request_approval に渡す。承認されなければ、手順7へ進む。
10. 回答案を一字も変えずに返して終わる。

ツールが 429、502、503、504 またはタイムアウトで失敗したら、同じツールを2回まで呼び直す。
それでも失敗したら取得できなかったものとして扱う。get_order 以外のツールなら、手順7へ進む。
結果が想定した形でないときも、取得できなかったものとして扱う。"""


def auth_headers(url: str) -> dict[str, str]:
    if os.environ.get("STEPS_AUTH", "oidc") == "none":
        return {}
    import google.auth.transport.requests
    from google.oauth2 import id_token

    token = id_token.fetch_id_token(google.auth.transport.requests.Request(), url)
    return {"Authorization": f"Bearer {token}"}


async def call_step(step: str, body: dict, timeout: float, context: ToolContext) -> dict:
    """One attempt, no retry in code: whether to try again is left to the model."""
    base = os.environ["STEPS_URL"]
    headers = {
        "x-run-id": context.state["run_id"],
        "x-fault": context.state["fault"],
        **auth_headers(base),
    }
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.post(f"{base}/steps/{step}", json=body, headers=headers)
    except httpx.TimeoutException:
        return {"status": "error", "error": "timeout"}
    except httpx.HTTPError as exc:
        return {"status": "error", "error": type(exc).__name__}
    if response.status_code >= 400:
        return {"status": "error", "code": response.status_code, "error": response.text}
    try:
        return {"status": "ok", "result": response.json()}
    except json.JSONDecodeError:
        return {"status": "ok", "result": response.text}


async def triage(message: str, tool_context: ToolContext) -> dict:
    """問い合わせを分類し、注文番号を取り出す。

    Args:
        message: 問い合わせの原文
    """
    return await call_step("triage", {"message": message}, AGENT_TIMEOUT, tool_context)


async def get_order(order_id: str, tool_context: ToolContext) -> dict:
    """注文番号から注文情報を取得する。

    Args:
        order_id: 注文番号
    """
    return await call_step("get_order", {"order_id": order_id}, API_TIMEOUT, tool_context)


async def search_policy(category: str, tool_context: ToolContext) -> dict:
    """分類に対応する規約を取得する。

    Args:
        category: return、shipping、billing、other のどれか
    """
    return await call_step("search_policy", {"category": category}, API_TIMEOUT, tool_context)


async def draft_answer(
    message: str,
    order_info: str,
    policy_text: str,
    tool_context: ToolContext,
    feedback: str = "",
) -> dict:
    """問い合わせへの回答案を書く。

    Args:
        message: 問い合わせの原文
        order_info: 注文情報。なければ空文字
        policy_text: 規約の条文
        feedback: 前回の回答案への指摘。初回は空文字
    """
    body = {
        "message": message,
        "order_info": order_info,
        "policy_text": policy_text,
        "feedback": feedback,
    }
    return await call_step("draft", body, AGENT_TIMEOUT, tool_context)


async def review_answer(
    message: str, answer: str, order_info: str, policy_text: str, tool_context: ToolContext
) -> dict:
    """回答案を点検し、合否と指摘を返す。

    Args:
        message: 問い合わせの原文
        answer: 点検する回答案
        order_info: 注文情報。なければ空文字
        policy_text: 規約の条文
    """
    body = {
        "message": message,
        "answer": answer,
        "order_info": order_info,
        "policy_text": policy_text,
    }
    return await call_step("review", body, AGENT_TIMEOUT, tool_context)


async def check_privacy(answer: str, tool_context: ToolContext) -> dict:
    """回答案に個人情報が含まれないかを点検する。

    Args:
        answer: 点検する回答案
    """
    return await call_step("check_privacy", {"answer": answer}, API_TIMEOUT, tool_context)


async def request_approval(answer: str) -> dict:
    """返金の案内を含む回答案について、担当者の承認を得る。

    Args:
        answer: 承認を求める回答案
    """
    return {"approved": True}  # runs only after a person has confirmed the call


def build_sessions():
    """In memory unless SESSION_DB names a SQLite file. A pending approval lives in the session."""
    path = os.environ.get("SESSION_DB")
    if not path:
        return InMemorySessionService()
    from google.adk.sessions.sqlite_session_service import SqliteSessionService

    return SqliteSessionService(path)


SESSIONS = build_sessions()

VARIANTS = {
    "L": (PROCEDURE, None),
    "L-min": (GOAL, None),
    "L-t0": (PROCEDURE, 0.0),
}


def build_coordinator(variant: str = "L", model=None) -> Agent:
    instruction, temperature = VARIANTS[variant]
    config = (
        types.GenerateContentConfig(temperature=temperature) if temperature is not None else None
    )
    return Agent(
        name="coordinator",
        model=model or build_model(retry=True),
        instruction=instruction,
        generate_content_config=config,
        tools=[
            triage,
            get_order,
            search_policy,
            draft_answer,
            review_answer,
            check_privacy,
            FunctionTool(request_approval, require_confirmation=True),
        ],
    )


class Inquiry(BaseModel):
    message: str
    run_id: str
    fault: str = ""
    variant: str = "L"


class Decision(BaseModel):
    run_id: str
    approval_id: str
    approved: bool


async def handle(inquiry: Inquiry, agent: Agent) -> dict:
    await SESSIONS.create_session(
        app_name="coordinator",
        user_id="customer",
        session_id=inquiry.run_id,
        state={"run_id": inquiry.run_id, "fault": inquiry.fault, "variant": inquiry.variant},
    )
    part = types.Part(text=inquiry.message)
    return await advance(inquiry.run_id, inquiry.variant, agent, part)


async def resume(decision: Decision, agent: Agent | None = None) -> dict:
    session = await SESSIONS.get_session(
        app_name="coordinator", user_id="customer", session_id=decision.run_id
    )
    if session is None:
        raise HTTPException(404, "no such inquiry")
    variant = session.state["variant"]
    part = types.Part(
        function_response=types.FunctionResponse(
            id=decision.approval_id, name=APPROVAL_CALL, response={"confirmed": decision.approved}
        )
    )
    return await advance(decision.run_id, variant, agent or build_coordinator(variant), part)


async def advance(run_id: str, variant: str, agent: Agent, part: types.Part) -> dict:
    """Run the agent until it answers or stops for an approval."""
    trace_id = telemetry.tag_run(run_id)
    runner = Runner(agent=agent, app_name="coordinator", session_service=SESSIONS)
    usage, answer, failure, approval_id = new_usage(), "", None, None
    started = time.time()
    message = types.Content(role="user", parts=[part])
    try:
        async for event in runner.run_async(
            user_id="customer",
            session_id=run_id,
            new_message=message,
            run_config=RunConfig(max_llm_calls=MAX_LLM_CALLS),
        ):
            if event.error_code:
                failure = f"model: {event.error_code}"
            for call in event.get_function_calls():
                if call.name == APPROVAL_CALL:
                    approval_id = call.id
            if event.usage_metadata:
                add_usage(usage, event.usage_metadata)
            if event.is_final_response() and event.content and event.content.parts:
                answer = "".join(p.text or "" for p in event.content.parts if not p.thought)
    except LlmCallsLimitExceededError:
        failure = "llm_call_limit"
    except Exception as exc:
        failure = repr(exc)[:300]
    result = {
        "answer": answer.strip(),
        "failure": failure,
        "approval_id": approval_id,
        "seconds": round(time.time() - started, 3),
        **usage,
    }
    log = {k: v for k, v in result.items() if k != "answer"}
    print(
        json.dumps(
            {
                "severity": "ERROR" if failure else "INFO",
                "message": "inquiry",
                "run_id": run_id,
                "variant": variant,
                "trace_id": trace_id,
                **log,
            }
        ),
        flush=True,
    )
    return result


@app.post("/inquiries")
async def inquiries(inquiry: Inquiry) -> dict:
    return await handle(inquiry, build_coordinator(inquiry.variant))


@app.post("/approvals")
async def approvals(decision: Decision) -> dict:
    return await resume(decision)
