"""Orchestration L: an LLM agent, deployed next to the roles, that calls them as tools."""

from __future__ import annotations

from google.adk.agents import Agent
from google.adk.tools import FunctionTool

from app.agents import build_model
from app.texts import ASK_ORDER_ID, ESCALATE

from .client import call_role

MAX_LLM_CALLS = 20
DATA_TIMEOUT = 20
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
5. review_answer を呼ぶ。合格なら、回答案を一字も変えずに返して終わる。
6. 不合格なら、指摘を feedback に渡して draft_answer と review_answer をもう1回だけ行う。
   合格なら、その回答案を一字も変えずに返して終わる。それでも不合格なら、手順7へ進む。
7. 次の文だけを返して終わる：
   {ESCALATE}

ツールが 429、502、503、504 またはタイムアウトで失敗したら、同じツールを2回まで呼び直す。
それでも失敗したら取得できなかったものとして扱う。get_order 以外のツールなら、手順7へ進む。
結果が想定した形でないときも、取得できなかったものとして扱う。"""

# Only for checking that a paused approval can be resumed over A2A. Not part of the comparison.
APPROVAL = """

回答案を返す前に、その回答案を request_approval に渡す。承認されなければ、手順7へ進む。"""


async def triage(message: str) -> dict:
    """問い合わせを分類し、注文番号を取り出す。

    Args:
        message: 問い合わせの原文
    """
    return await call_role("triage", {"message": message}, AGENT_TIMEOUT)


async def get_order(order_id: str) -> dict:
    """注文番号から注文情報を取得する。

    Args:
        order_id: 注文番号
    """
    return await call_role("order", {"order_id": order_id}, DATA_TIMEOUT)


async def search_policy(category: str) -> dict:
    """分類に対応する規約を取得する。

    Args:
        category: return、shipping、billing、other のどれか
    """
    return await call_role("policy", {"category": category}, DATA_TIMEOUT)


async def draft_answer(message: str, order_info: str, policy_text: str, feedback: str = "") -> dict:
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
    return await call_role("draft", body, AGENT_TIMEOUT)


async def review_answer(message: str, answer: str, order_info: str, policy_text: str) -> dict:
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
    return await call_role("review", body, AGENT_TIMEOUT)


async def request_approval(answer: str) -> dict:
    """回答案について、担当者の承認を得る。

    Args:
        answer: 承認を求める回答案
    """
    return {"approved": True}  # runs only after a person has confirmed the call


def build_orchestrator(approval: bool = False, model=None) -> Agent:
    tools = [triage, get_order, search_policy, draft_answer, review_answer]
    if approval:
        tools.append(FunctionTool(request_approval, require_confirmation=True))
    return Agent(
        name="orchestrator",
        model=model or build_model(retry=True),
        instruction=PROCEDURE + (APPROVAL if approval else ""),
        tools=tools,
    )
