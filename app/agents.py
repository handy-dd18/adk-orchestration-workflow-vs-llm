"""The three ADK agents behind the steps service. Both orchestrations call these."""

from __future__ import annotations

import json
import os
from typing import Literal

from google.adk.agents import Agent
from google.adk.models import BaseLlm, Gemini
from google.adk.runners import InMemoryRunner
from google.genai import types
from pydantic import BaseModel

from .data import TODAY

DEFAULT_MODEL = "gemini-3.5-flash-lite"


class Triage(BaseModel):
    category: Literal["return", "shipping", "billing", "other"]
    order_id: str | None = None


class Plan(BaseModel):
    """What to look up. Orchestration H checks this list and carries it out itself."""

    categories: list[Literal["return", "shipping", "billing", "other"]]
    order_ids: list[str] = []


class Review(BaseModel):
    ok: bool
    issues: list[str] = []


TRIAGE = """通販の問い合わせを分類し、注文番号を取り出してください。
- return：返品、交換、返金の相談
- shipping：配送状況、お届け先、配達日時の相談
- billing：請求額、二重請求など、特定の注文の請求の相談
- other：上のどれでもないもの
注文番号は「A-」と4桁の数字です。書かれていなければ null にしてください。"""

PLAN = """通販の問い合わせに答えるために、調べるものを挙げてください。
categories には、必要な規約の分類を入れます。用件が複数あれば、複数入れてください。
- return：返品、交換、返金の相談
- shipping：配送状況、お届け先、配達日時の相談
- billing：請求額、二重請求など、特定の注文の請求の相談
- other：上のどれでもないもの
order_ids には、書かれている注文番号（「A-」と4桁の数字）を入れます。なければ空にしてください。"""

DRAFT = f"""通販の問い合わせへの回答案を日本語で書いてください。今日は {TODAY} です。
- 渡された注文情報と規約だけを根拠にする。書かれていないことは推測しない。
- 注文情報を取得できていない場合は、確認できていないと明記する。
- 指摘が渡された場合は、それを直す。
- 200字以内。回答の本文だけを書く。"""

REVIEW = f"""通販の問い合わせへの回答案を点検してください。今日は {TODAY} です。
次のどれかに当てはまれば ok を false にし、issues に理由を書いてください。
- 回答案が空である
- 注文情報や規約と矛盾している
- 根拠のない約束や事実が書かれている
- 問い合わせに答えていない
どれにも当てはまらなければ ok を true、issues を空にしてください。"""


def build_model(retry: bool = False) -> BaseLlm:
    name = os.environ.get("MODEL", DEFAULT_MODEL)
    if name == "stub":
        from .stub import StepStub

        return StepStub(model="stub")
    return Gemini(
        model=name,
        client_kwargs={
            "enterprise": True,
            "location": os.environ.get("MODEL_LOCATION", "global"),
        },
        # The steps service does not retry: that is the orchestrator's job. The coordinator's own
        # model calls have nobody above them, so it retries twice, as often as the workflow does.
        retry_options=types.HttpRetryOptions(attempts=3, initial_delay=1) if retry else None,
    )


def build_agents() -> dict[str, Agent]:
    return {
        "triage": Agent(
            name="triage", model=build_model(), instruction=TRIAGE, output_schema=Triage
        ),
        "plan": Agent(name="plan", model=build_model(), instruction=PLAN, output_schema=Plan),
        "draft": Agent(name="draft", model=build_model(), instruction=DRAFT),
        "review": Agent(
            name="review", model=build_model(), instruction=REVIEW, output_schema=Review
        ),
    }


def prompt_for(step: str, body: dict) -> str:
    """Turn a step's JSON input into the user message of its agent."""
    if step in ("triage", "plan"):
        return f"問い合わせ：\n{body.get('message', '')}"
    parts = [
        f"問い合わせ：\n{body.get('message', '')}",
        f"注文情報：\n{body.get('order_info') or 'なし'}",
        f"規約：\n{body.get('policy_text') or 'なし'}",
    ]
    if step == "draft" and body.get("feedback"):
        parts.append(f"前回の回答案への指摘：\n{body['feedback']}")
    if step == "review":
        parts.append(f"回答案：\n{body.get('answer', '')}")
    return "\n\n".join(parts)


def add_usage(total: dict, usage) -> None:
    total["llm_calls"] += 1
    if usage is None:
        return
    total["input_tokens"] += usage.prompt_token_count or 0
    total["output_tokens"] += (usage.candidates_token_count or 0) + (
        usage.thoughts_token_count or 0
    )


def new_usage() -> dict:
    return {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}


async def run_step(agent: Agent, step: str, body: dict) -> tuple[dict, dict]:
    """Run one agent once in a fresh session. Returns (output, token usage)."""
    runner = InMemoryRunner(agent=agent, app_name="steps")
    session = await runner.session_service.create_session(app_name="steps", user_id="caller")
    usage, text = new_usage(), ""
    message = types.Content(role="user", parts=[types.Part(text=prompt_for(step, body))])
    async for event in runner.run_async(
        user_id="caller", session_id=session.id, new_message=message
    ):
        if event.error_code:
            raise RuntimeError(f"model error: {event.error_code}")
        if event.usage_metadata:
            add_usage(usage, event.usage_metadata)
        if event.is_final_response() and event.content and event.content.parts:
            text = "".join(p.text or "" for p in event.content.parts if not p.thought)
    if agent.output_schema:
        return agent.output_schema.model_validate(json.loads(text)).model_dump(), usage
    return {"answer": text.strip()}, usage
