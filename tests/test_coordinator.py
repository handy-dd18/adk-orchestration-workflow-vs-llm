import httpx
import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.genai import types

from app import coordinator, steps


class Script(BaseLlm):
    """Replays a list of turns. A turn is a text or a list of (tool, args)."""

    turns: list
    seen: list = []

    async def generate_content_async(self, llm_request, stream=False):
        self.seen.append(llm_request.contents[-1])
        turn = self.turns[min(len(self.seen) - 1, len(self.turns) - 1)]
        if isinstance(turn, str):
            parts = [types.Part(text=turn)]
        else:
            parts = [types.Part(function_call=types.FunctionCall(name=n, args=a)) for n, a in turn]
        yield LlmResponse(content=types.Content(role="model", parts=parts))


@pytest.fixture(autouse=True)
def in_process_steps(monkeypatch):
    real = httpx.AsyncClient

    def client(**kwargs):
        return real(transport=httpx.ASGITransport(app=steps.app), **kwargs)

    monkeypatch.setattr(coordinator.httpx, "AsyncClient", client)


async def run(turns, run_id, fault=""):
    model = Script(model="script", turns=turns, seen=[])
    agent = coordinator.build_coordinator("L", model)
    inquiry = coordinator.Inquiry(message="A-1001 を返品したい", run_id=run_id, fault=fault)
    result = await coordinator.handle(inquiry, agent)
    return result, steps.CALLS[run_id], model.seen


async def test_tools_reach_the_steps_service():
    result, calls, _ = await run(
        [
            [("triage", {"message": "A-1001 を返品したい"})],
            [("get_order", {"order_id": "A-1001"}), ("search_policy", {"category": "return"})],
            "回答",
        ],
        "c1",
    )
    assert result["answer"] == "回答"
    assert result["failure"] is None
    assert calls[0]["step"] == "triage"
    assert {c["step"] for c in calls[1:]} == {"get_order", "search_policy"}


async def test_failure_is_shown_to_the_model_and_not_retried_in_code():
    _, calls, seen = await run([[("get_order", {"order_id": "A-1001"})], "終わり"], "c2", "F2")
    assert len(calls) == 1
    assert seen[-1].parts[0].function_response.response["code"] == 503


async def test_broken_json_reaches_the_model_as_text():
    _, _, seen = await run([[("search_policy", {"category": "return"})], "終わり"], "c3", "F6")
    assert isinstance(seen[-1].parts[0].function_response.response["result"], str)


async def test_endless_tool_calls_stop_at_the_limit():
    result, calls, _ = await run([[("get_order", {"order_id": "A-1001"})]], "c4")
    assert result["failure"] == "llm_call_limit"
    assert len(calls) == coordinator.MAX_LLM_CALLS


@pytest.mark.parametrize("approved", [True, False])
async def test_refund_answer_waits_for_a_decision(approved):
    turns = [[("request_approval", {"answer": "返金します"})], "終わり"]
    result, _, seen = await run(turns, f"a-{approved}")
    assert result["approval_id"]
    assert len(seen) == 1
    agent = coordinator.build_coordinator("L", Script(model="script", turns=turns[1:], seen=[]))
    decision = coordinator.Decision(
        run_id=f"a-{approved}", approval_id=result["approval_id"], approved=approved
    )
    result = await coordinator.resume(decision, agent)
    assert result["answer"] == "終わり"
    reply = agent.model.seen[-1].parts[0].function_response.response
    assert ("error" in reply) is not approved
