"""Try, as each service account, what it should and should not be able to do.

    uv run python -m measure.permissions [--only-triage]

Prints the HTTP status per attempt. 200 is allowed, 403 is refused.
"""

from __future__ import annotations

import json
import os
import sys

import google.auth
import httpx
from google.auth import impersonated_credentials
from google.auth.transport.requests import Request

from role_agents.client import VERSION, envelope
from role_agents.deploy import client, deployed, infra, url

SAMPLE = {
    "triage": {"message": "領収書はどこで発行できますか？"},
    "order": {"order_id": "A-1001"},
    "policy": {"category": "other"},
}


def token(account: str) -> str:
    source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    credentials = impersonated_credentials.Credentials(
        source_credentials=source,
        target_principal=infra()["accounts"][account],
        target_scopes=["https://www.googleapis.com/auth/cloud-platform"],
    )
    credentials.refresh(Request())
    return credentials.token


def call_agent(account: str, role: str, resource: str) -> int:
    body = envelope(json.dumps(SAMPLE[role], ensure_ascii=False), "permission-check", "")
    headers = VERSION | {"Authorization": f"Bearer {token(account)}"}
    return httpx.post(
        f"{url(resource)}/message:send", json=body, headers=headers, timeout=120
    ).status_code


def read_object(account: str, bucket: str, key: str) -> int:
    name = infra()["buckets"][bucket]
    target = f"https://storage.googleapis.com/storage/v1/b/{name}/o/{key}.json?alt=media"
    return httpx.get(target, headers={"Authorization": f"Bearer {token(account)}"}).status_code


def call_model(account: str) -> int:
    target = (
        f"https://aiplatform.googleapis.com/v1/projects/{os.environ['PROJECT_ID']}"
        "/locations/global/publishers/google/models/gemini-3.5-flash-lite:generateContent"
    )
    body = {
        "contents": [{"role": "user", "parts": [{"text": "1"}]}],
        "generationConfig": {"maxOutputTokens": 1},
    }
    headers = {"Authorization": f"Bearer {token(account)}"}
    return httpx.post(target, json=body, headers=headers, timeout=60).status_code


def main() -> None:
    names = deployed(client())

    def agent(account: str, role: str):
        return lambda: call_agent(account, role, names[role])

    def data(account: str, bucket: str, key: str):
        return lambda: read_object(account, bucket, key)

    if "--only-triage" in sys.argv:
        print("workflow -> triage:", call_agent("workflow", "triage", names["triage"]))
        return
    checks = [
        ("workflow -> triage", 200, agent("workflow", "triage")),
        ("orchestrator -> policy", 200, agent("orchestrator", "policy")),
        ("triage -> order", 403, agent("triage", "order")),
        ("draft -> policy", 403, agent("draft", "policy")),
        ("order reads orders", 200, data("order", "orders", "A-1001")),
        ("policy reads orders", 403, data("policy", "orders", "A-1001")),
        ("order reads policies", 403, data("order", "policies", "return")),
        ("orchestrator reads orders", 403, data("orchestrator", "orders", "A-1001")),
        ("workflow reads orders", 403, data("workflow", "orders", "A-1001")),
        ("triage calls the model", 200, lambda: call_model("triage")),
        ("workflow calls the model", 403, lambda: call_model("workflow")),
    ]
    for label, expected, attempt in checks:
        status = attempt()
        print(f"{label}: {status} ({'as expected' if status == expected else 'UNEXPECTED'})")


if __name__ == "__main__":
    main()
