"""The role agents behind their real A2A routes, in one process and without a cloud."""

import json
import re

import httpx
import pytest
from google.adk.models import BaseLlm, LlmResponse
from google.cloud import aiplatform
from google.genai import types
from starlette.applications import Starlette

from app.data import ORDERS, POLICIES
from app.stub import StepStub
from role_agents import client, record, server

ASK = "A-1001 を返品したい"


class RoleStub(StepStub):
    """order and policy: call the tool, then copy its result."""

    async def generate_content_async(self, llm_request, stream=False):
        system = str(llm_request.config.system_instruction)
        last = llm_request.contents[-1].parts
        if "一字も変えず" not in system:
            async for reply in super().generate_content_async(llm_request, stream):
                yield reply
            return
        if last[0].function_response:
            text = json.dumps(last[0].function_response.response, ensure_ascii=False)
            parts = [types.Part(text=text)]
        else:
            name, arg = (
                ("read_order", "order_id")
                if "read_order" in system
                else ("read_policy", "category")
            )
            value = re.split("[：:]", last[0].text)[-1].strip()
            parts = [types.Part(function_call=types.FunctionCall(name=name, args={arg: value}))]
        yield LlmResponse(content=types.Content(role="model", parts=parts))


class Script(BaseLlm):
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


@pytest.fixture
def world(monkeypatch, tmp_path):
    """Starts all agents. Returns a function that sends one message, and the log lines."""
    for kind, items in (("orders", ORDERS), ("policies", POLICIES)):
        (tmp_path / kind).mkdir()
        for key, value in items.items():
            body = {"articles": value} if kind == "policies" else value
            (tmp_path / kind / f"{key}.json").write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("A2A_AUTH", "none")
    aiplatform.init(project="local", location="us-central1", staging_bucket="gs://none")
    monkeypatch.setattr(server, "build_model", lambda: RoleStub(model="stub"))
    script = Script(model="script", turns=[], seen=[])
    real_build = server.build_orchestrator
    monkeypatch.setattr(
        server, "build_orchestrator", lambda approval=False: real_build(approval, script)
    )
    apps = {}
    for role in server.ROLES:
        agent = server.role_agent(role)
        agent.set_up()
        apps[role] = Starlette(routes=agent.rest_routes)
        monkeypatch.setenv(f"{role.upper()}_URL", f"http://{role}/a2a")

    class Router(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request):
            app = apps[request.url.host]
            return await httpx.ASGITransport(app=app).handle_async_request(request)

    real = httpx.AsyncClient
    monkeypatch.setattr(client.httpx, "AsyncClient", lambda **k: real(transport=Router(), **k))
    lines = []
    monkeypatch.setattr(record, "write", lambda r: lines.append(dict(r)))
    record.ATTEMPTS.clear()

    async def send(role, payload):
        async with real(transport=Router()) as http:
            return await http.post(
                f"http://{role}/a2a/message:send", json=payload, headers=client.VERSION
            )

    return send, lines, script


async def ask(send, role, body, fault=""):
    text = body if isinstance(body, str) else json.dumps(body, ensure_ascii=False)
    reply = await send(role, client.envelope(text, "r1", fault))
    assert reply.status_code == 200, reply.text
    return client.read_task(reply.json())


async def test_each_role_answers_in_one_blocking_call(world):
    send, lines, _ = world
    state, text = await ask(send, "triage", {"message": ASK})
    assert state == "TASK_STATE_COMPLETED"
    assert json.loads(text) == {"category": "return", "order_id": "A-1001"}
    _, text = await ask(send, "order", {"order_id": "A-1001"})
    assert json.loads(text) == ORDERS["A-1001"]
    _, text = await ask(send, "policy", {"category": "return"})
    assert json.loads(text)["articles"] == POLICIES["return"]
    assert [line["state"] for line in lines] == ["completed"] * 3
    assert lines[1]["source"] == ORDERS["A-1001"]


async def test_store_failure_is_a_failed_task_with_http_200(world):
    send, lines, _ = world
    state, _ = await ask(send, "order", {"order_id": "A-1001"}, "F1")
    assert state == "TASK_STATE_FAILED"
    state, _ = await ask(send, "order", {"order_id": "A-1001"}, "F1")
    assert state == "TASK_STATE_COMPLETED"
    assert [line["attempt"] for line in lines] == [1, 2]
    assert lines[0]["error"] == "read_order: Unavailable"


async def test_canned_faults(world):
    send, _, _ = world
    assert json.loads((await ask(send, "triage", {"message": ASK}, "F7"))[1])["category"] == (
        "unknown"
    )
    state, text = await ask(send, "draft", {"message": ASK}, "F8")
    assert (state, text) == ("TASK_STATE_COMPLETED", "")
    _, text = await ask(send, "policy", {"category": "return"}, "F6")
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)


async def test_orchestrator_calls_roles_and_records_the_calls(world):
    send, lines, script = world
    script.turns = [
        [("triage", {"message": ASK})],
        [("get_order", {"order_id": "A-1001"}), ("search_policy", {"category": "return"})],
        "回答",
    ]
    state, text = await ask(send, "orchestrator", ASK, "F5")
    assert (state, text) == ("TASK_STATE_COMPLETED", "回答")
    own = next(line for line in lines if line["role"] == "orchestrator")
    assert {(c["role"], c["status"]) for c in own["sent"]} == {
        ("triage", "ok"),
        ("order", "ok"),
        ("policy", "error"),
    }
    assert {line["run_id"] for line in lines} == {"r1"}


@pytest.mark.parametrize("approved", [True, False])
async def test_approval_pauses_and_resumes_over_a2a(world, approved):
    send, _, script = world
    script.turns = [[("request_approval", {"answer": "返金します"})], "終わり"]
    first = client.envelope(ASK, "r1", "")
    first["metadata"]["approval"] = True
    task = (await send("orchestrator", first)).json()["task"]
    assert task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
    second = client.approval_reply(task, "r1", approved)
    state, text = client.read_task((await send("orchestrator", second)).json())
    assert (state, text) == ("TASK_STATE_COMPLETED", "終わり")
    answer = script.seen[-1].parts[0].function_response
    assert answer.name == "request_approval"
    assert (answer.response == {"approved": True}) is approved
