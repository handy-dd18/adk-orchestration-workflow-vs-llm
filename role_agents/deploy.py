"""Create, list and delete the role agents on Agent Runtime, and grant who may call them.

    uv run python -m role_agents.deploy create --role triage
    uv run python -m role_agents.deploy update --role triage
    uv run python -m role_agents.deploy grant --role triage --caller workflow
    uv run python -m role_agents.deploy revoke --role policy --caller workflow
    uv run python -m role_agents.deploy list
    uv run python -m role_agents.deploy delete --role triage

Needs PROJECT_ID, and the Terraform outputs in INFRA_OUTPUT (a JSON file outside the repository).
Prints no project ID, resource name or account.
"""

from __future__ import annotations

import argparse
import json
import os
import time

import google.auth
from google.auth.transport.requests import AuthorizedSession

LOCATION = "us-central1"
PREFIX = "exp2ar-"
ROLES = ("triage", "order", "policy", "draft", "review")
DATA = {"order": "orders", "policy": "policies"}
REQUIREMENTS = [
    "google-cloud-aiplatform[agent_engines]==2.11.0",
    "google-adk==2.17.1",
    "a2a-sdk[http-server]==1.4.0",
    "google-cloud-storage",
    "opentelemetry-instrumentation-httpx",
    "pydantic",
    "cloudpickle",
]
API = f"https://{LOCATION}-aiplatform.googleapis.com/v1beta1"


def infra() -> dict:
    with open(os.environ["INFRA_OUTPUT"], encoding="utf-8") as handle:
        return {k: v["value"] for k, v in json.load(handle).items()}


def client():
    import agentplatform

    return agentplatform.Client(
        project=os.environ["PROJECT_ID"],
        location=LOCATION,
        http_options={"api_version": "v1beta1"},
    )


def deployed(api) -> dict[str, str]:
    """Role => resource name, only for the agents of this experiment."""
    found = {}
    for runtime in api.runtimes.list():
        name = runtime.api_resource.display_name or ""
        if name.startswith(PREFIX):
            found[name.removeprefix(PREFIX)] = runtime.api_resource.name
    return found


def url(resource: str) -> str:
    return f"{API}/{resource}/a2a"


def config(role: str, names: dict[str, str]) -> dict:
    outputs = infra()
    env = {
        # Four processes by default, each with its own memory: a paused task was then found by one
        # request in about four. The tasks, sessions and attempt counts here live in memory.
        "NUM_WORKERS": "1",
        "GOOGLE_CLOUD_AGENT_ENGINE_ENABLE_TELEMETRY": "true",
        "MODEL": os.environ.get("MODEL", "gemini-3.5-flash-lite"),
        "ROLE_REVISION": os.environ.get("ROLE_REVISION", "base"),
    }
    if role in DATA:
        env["DATA_BUCKET"] = outputs["buckets"][DATA[role]]
    if role == "orchestrator":
        env |= {f"{r.upper()}_URL": url(names[r]) for r in ROLES}
    return {
        "display_name": PREFIX + role,
        "requirements": REQUIREMENTS,
        "extra_packages": ["app", "role_agents"],
        "env_vars": env,
        "min_instances": 0,
        "max_instances": 1,
        "resource_limits": {"cpu": "1", "memory": "2Gi"},
        "container_concurrency": 9,
        "labels": {"experiment": "exp2ar"},
        "staging_bucket": f"gs://{outputs['buckets']['staging']}",
        "gcs_dir_name": role,  # deploys run side by side and must not overwrite each other
        "service_account": outputs["accounts"][role],
    }


def set_caller(role: str, caller: str, allowed: bool) -> None:
    """Read, change and write back the policy of one agent."""
    outputs = infra()
    resource = deployed(client())[role]
    credentials, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    http = AuthorizedSession(credentials)
    reply = http.post(f"{API}/{resource}:getIamPolicy")
    reply.raise_for_status()
    policy = reply.json()
    member = f"serviceAccount:{outputs['accounts'][caller]}"
    members = {
        m
        for b in policy.get("bindings", [])
        if b["role"] == outputs["invoker_role"]
        for m in b["members"]
    }
    members = members | {member} if allowed else members - {member}
    others = [b for b in policy.get("bindings", []) if b["role"] != outputs["invoker_role"]]
    mine = [{"role": outputs["invoker_role"], "members": sorted(members)}] if members else []
    policy["bindings"] = others + mine
    http.post(f"{API}/{resource}:setIamPolicy", json={"policy": policy}).raise_for_status()
    print("granted" if allowed else "revoked", caller, "->", role)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "command", choices=["create", "update", "grant", "revoke", "list", "urls", "delete"]
    )
    parser.add_argument("--role", choices=[*ROLES, "orchestrator"])
    parser.add_argument("--caller", choices=["workflow", "orchestrator"])
    args = parser.parse_args()
    if args.command in ("grant", "revoke"):
        set_caller(args.role, args.caller, args.command == "grant")
        return
    api = client()
    names = deployed(api)
    if args.command == "list":
        print("\n".join(sorted(names)) or "none")
    elif args.command == "urls":  # for TF_VAR_agent_urls; keep it out of logs
        print(json.dumps({r: url(names[r]) for r in ROLES if r in names}))
    elif args.command == "delete":
        api.runtimes.delete(name=names[args.role], force=True)
        print("deleted", args.role)
    else:
        from .server import role_agent

        started = time.time()
        if args.command == "create" and args.role in names:
            raise SystemExit(f"{args.role} exists")
        call = {"agent": role_agent(args.role), "config": config(args.role, names)}
        if args.command == "create":
            api.runtimes.create(**call)
        else:
            api.runtimes.update(name=names[args.role], **call)
        print(args.command, args.role, f"{time.time() - started:.0f}s")


if __name__ == "__main__":
    main()
