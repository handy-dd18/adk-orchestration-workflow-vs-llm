"""How the data reached the draft step: uv run python -m measure.handover results/main_L.jsonl

For each draft call, compare the policy text and order fields that were passed with what the
mock APIs had returned earlier in the same run.
"""

from __future__ import annotations

import re
import sys
from collections import Counter

from measure.analyze import load, output_of

PUNCTUATION = re.compile(r"[\s。、,，.．・:：()（）\-]")


def plain(text: object) -> str:
    return PUNCTUATION.sub("", str(text))


def main() -> None:
    clauses, lost, orders = Counter(), Counter(), Counter()
    for row in load(sys.argv[1:]):
        articles, order = [], {}
        for call in row["calls"]:
            if call["step"] == "search_policy":
                articles = output_of(call).get("articles", articles)
            if call["step"] == "get_order":
                order = output_of(call)
            if call["step"] != "draft":
                continue
            passed = plain(call["input"].get("policy_text", ""))
            whole = [plain(a["text"]) in passed for a in articles]
            clauses["clauses returned"] += len(whole)
            clauses["clauses passed word for word"] += sum(whole)
            clauses["draft calls"] += 1
            clauses["draft calls with every clause word for word"] += all(whole)
            for article, ok in zip(articles, whole, strict=True):
                if not ok:
                    lost[article["id"]] += 1
            if order.get("order_id"):
                info = str(call["input"].get("order_info", ""))
                orders["orders passed"] += 1
                price = str(order["price_yen"])
                orders["price kept"] += price in info.replace(",", "").replace("，", "")
                orders["status kept"] += order["status"] in info
                orders["sale flag kept"] += bool(re.search("sale_item|セール", info))
    for title, counter in (("policy", clauses), ("changed clauses", lost), ("order", orders)):
        print(title, dict(counter))


if __name__ == "__main__":
    main()
