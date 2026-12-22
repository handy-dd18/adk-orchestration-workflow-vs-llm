"""Wraps a role as the managed A2aAgent of Agent Runtime."""

from __future__ import annotations

import json
import os
import time

from a2a.types import AgentSkill, TaskState
from google.adk.a2a import _compat
from google.adk.a2a.converters.request_converter import convert_a2a_request_to_agent_run_request
from google.adk.a2a.executor.a2a_agent_executor import A2aAgentExecutor
from google.adk.a2a.executor.config import A2aAgentExecutorConfig, ExecuteInterceptor
from google.adk.agents import Agent
from google.adk.agents.run_config import RunConfig
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from vertexai.agent_engines.templates.a2a import A2aAgent, create_agent_card

from app.agents import DRAFT, REVIEW, Review, add_usage, build_model, prompt_for

from . import record
from .data import read_order, read_policy
from .orchestrator import MAX_LLM_CALLS, build_orchestrator
from .prompts import ORDER, POLICY, TRIAGE, Triage

ROLES = ("triage", "order", "policy", "draft", "review", "orchestrator")
BROKEN_POLICY = '{"articles": [{"id": "R1", "text": "商品の到着から14日以内で、未使用の場合に返品'


def user_prompt(role: str, text: str) -> str:
    """The user message of a role. Same wording as in the Cloud Run version where it existed."""
    if role == "orchestrator":
        return text
    body = json.loads(text)
    if role == "order":
        return f"注文番号：{body.get('order_id', '')}"
    if role == "policy":
        return f"分類：{body.get('category', '')}"
    return prompt_for(role, body)


def canned(role: str, fault: str) -> str | None:
    """A faulty reply given in place of running the model."""
    if role == "policy" and fault == "F6":
        return BROKEN_POLICY
    if role == "triage" and fault == "F7":
        return json.dumps({"category": "unknown", "order_id": "A-1001"})
    if role == "draft" and fault == "F8":
        return ""
    return None


def before_agent(callback_context) -> types.Content | None:
    now = record.current()
    text = canned(now["role"], now["fault"])
    if text is None:
        return None
    now["output"] = text
    return types.Content(role="model", parts=[types.Part(text=text)])


def after_model(callback_context, llm_response) -> None:
    now = record.current()
    if llm_response.error_code:
        now["error"] = str(llm_response.error_code)
    if llm_response.usage_metadata:
        add_usage(now, llm_response.usage_metadata)
    if llm_response.content and llm_response.content.parts:
        parts = llm_response.content.parts
        now["output"] = "".join(p.text or "" for p in parts if not p.thought)


def model_error(callback_context, llm_request, error) -> None:
    record.current()["error"] = f"model: {type(error).__name__} {getattr(error, 'code', '')}"


def tool_error(tool, args, tool_context, error) -> None:
    record.current()["error"] = f"{tool.name}: {type(error).__name__}"


def build_role(role: str, approval: bool = False) -> Agent:
    if role == "orchestrator":
        agent = build_orchestrator(approval)
    else:
        extra = {
            "triage": {"instruction": TRIAGE, "output_schema": Triage},
            "order": {"instruction": ORDER, "tools": [read_order]},
            "policy": {"instruction": POLICY, "tools": [read_policy]},
            "draft": {"instruction": DRAFT},
            "review": {"instruction": REVIEW, "output_schema": Review},
        }[role]
        agent = Agent(name=role, model=build_model(), **extra)
    agent.before_agent_callback = before_agent
    agent.after_model_callback = after_model
    agent.on_model_error_callback = model_error
    agent.on_tool_error_callback = tool_error
    return agent


class RoleExecutor(A2aAgentExecutor):
    """ADK's executor, plus the run ID, the fault and one log line per call."""

    def __init__(self, role: str, approval: bool = False) -> None:
        self.role = role
        runner = Runner(
            app_name=role,
            agent=build_role(role, approval),
            session_service=InMemorySessionService(),
        )
        config = A2aAgentExecutorConfig(
            request_converter=self._convert,
            execute_interceptors=[ExecuteInterceptor(after_agent=self._finished)],
        )
        super().__init__(runner=runner, config=config)
        # Which procedure applies is chosen per request, so one deployment covers the check.
        self.with_approval = (
            RoleExecutor(role, True) if role == "orchestrator" and not approval else None
        )

    def _convert(self, request, part_converter):
        run = convert_a2a_request_to_agent_run_request(request, part_converter)
        for part in run.new_message.parts:
            if part.text:
                record.current()["input"] = part.text
                part.text = user_prompt(self.role, part.text)
        run.run_config = RunConfig(max_llm_calls=MAX_LLM_CALLS)
        return run

    async def _finished(self, context, event):
        name = str(TaskState.Name(event.status.state))
        record.current()["state"] = name.removeprefix("TASK_STATE_").lower()
        return event

    async def execute(self, context, event_queue) -> None:
        meta = _compat.meta_to_dict(context.metadata) or {}
        if self.with_approval and meta.get("approval"):
            await self.with_approval.execute(context, event_queue)
            return
        now = record.begin(self.role, str(meta.get("run_id", "none")), str(meta.get("fault", "")))
        now["start"] = time.time()
        now["revision"] = os.environ.get("ROLE_REVISION", "")
        try:
            await super().execute(context, event_queue)
        finally:
            now.setdefault("state", "failed")
            now["end"] = time.time()
            record.write(now)


def role_agent(role: str) -> A2aAgent:
    """What `client.runtimes.create(agent=...)` takes. Streaming stays off, so that every call
    of both orchestrations is a message:send and draws on the same quota."""
    skill = AgentSkill(id=role, name=role, description=role, tags=["inquiry"])
    return A2aAgent(
        agent_card=create_agent_card(agent_name=role, description=role, skills=[skill]),
        agent_executor_builder=RoleExecutor,
        agent_executor_kwargs={"role": role},
    )
