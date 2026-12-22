"""Put the mock data into the two buckets.

uv run python -m role_agents.upload            # the three categories of the main runs
uv run python -m role_agents.upload --billing  # change 2 adds one more
"""

from __future__ import annotations

import json
import os
import sys

from google.cloud import storage

from app.data import ORDERS, POLICIES

from .deploy import infra


def main(billing: bool) -> None:
    buckets = infra()["buckets"]
    api = storage.Client(project=os.environ["PROJECT_ID"])
    policies = {k: {"articles": v} for k, v in POLICIES.items() if billing or k != "billing"}
    for name, items in (("orders", ORDERS), ("policies", policies)):
        for key, value in items.items():
            text = json.dumps(value, ensure_ascii=False)
            blob = api.bucket(buckets[name]).blob(f"{key}.json")
            blob.upload_from_string(text, content_type="application/json")
        print(name, len(items))


if __name__ == "__main__":
    main("--billing" in sys.argv)
