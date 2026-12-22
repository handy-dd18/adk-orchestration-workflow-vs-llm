"""Prompts of the role agents. Triage has the four categories of change 2."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class Triage(BaseModel):
    category: Literal["return", "shipping", "billing", "other"]
    order_id: str | None = None


TRIAGE = """通販の問い合わせを分類し、注文番号を取り出してください。
- return：返品、交換、返金の相談
- shipping：配送状況、お届け先、配達日時の相談
- billing：請求額、二重請求など、特定の注文の請求の相談
- other：上のどれでもないもの
注文番号は「A-」と4桁の数字です。書かれていなければ null にしてください。"""

# The two below have no counterpart in the Cloud Run version, where a plain API did this work.
ORDER = """渡された注文番号で read_order を呼び、注文情報を返してください。
返信には、ツールの結果の JSON を一字も変えずに書きます。ほかの文や記号は書かないでください。"""

POLICY = """渡された分類で read_policy を呼び、規約を返してください。
返信には、ツールの結果の JSON を一字も変えずに書きます。ほかの文や記号は書かないでください。"""
