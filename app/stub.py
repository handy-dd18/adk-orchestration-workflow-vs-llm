"""Fixed replies in place of Gemini, for tests that must not call a model."""

from __future__ import annotations

import json
import re

from google.adk.models import BaseLlm, LlmResponse
from google.genai import types


def _say(text: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(text=text)]),
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=0, candidates_token_count=0
        ),
    )


class StepStub(BaseLlm):
    """Plays triage, draft and review by looking at the system instruction and the input."""

    async def generate_content_async(self, llm_request, stream=False):
        system = str(llm_request.config.system_instruction)
        text = "".join(p.text or "" for p in llm_request.contents[-1].parts)
        if "分類し" in system:
            order = re.search(r"A-\d{4}", text)
            category = "return" if "返品" in text else "shipping" if order else "other"
            yield _say(
                json.dumps({"category": category, "order_id": order.group(0) if order else None})
            )
        elif "調べるものを" in system:
            words = {"return": "返品", "shipping": "届", "other": "領収書"}
            categories = [c for c, word in words.items() if word in text]
            orders = re.findall(r"A-\d{4}", text)
            yield _say(json.dumps({"categories": categories or ["other"], "order_ids": orders}))
        elif "点検して" in system:
            answer = text.split("回答案：\n")[-1].strip()
            ok = bool(answer) and "NG" not in answer
            yield _say(json.dumps({"ok": ok, "issues": [] if ok else ["stub"]}))
        elif "常に不合格" in text or ("一度不合格" in text and "指摘：" not in text):
            yield _say("NG の回答案")
        else:
            yield _say("回答案：" + text.split("注文情報：\n")[-1][:80])
