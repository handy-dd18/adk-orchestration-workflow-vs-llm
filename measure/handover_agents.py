"""Where data changed on its way between the role agents.

    uv run python -m measure.handover_agents results-agent-runtime/main.jsonl

Compares three places: what the store held, what the order / policy agent replied, and what
draft and review received. A value counts as kept when it is present apart from punctuation.
"""

from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict

from measure.analyze import load, output_of
from measure.handover import plain


def values(source: dict) -> list[str]:
    """The clause texts of a policy, or the values of an order."""
    if "articles" in source:
        return [plain(a["text"]) for a in source["articles"]]
    # A flag has no single wording, so it is left out here.
    return [plain(v) for v in source.values() if not isinstance(v, bool)]


def decoded(text: str) -> str:
    """JSON with \\u escapes says the same as JSON without them."""
    try:
        return json.dumps(json.loads(text), ensure_ascii=False)
    except json.JSONDecodeError:
        return text


def kept(source: dict, text: str) -> bool:
    shown = plain(decoded(text))
    return all(v in shown for v in values(source))


def main() -> None:
    table = defaultdict(Counter)
    changed = []
    for row in load(sys.argv[1:]):
        count, stores = table[row["mode"]], {}
        for call in row["calls"]:
            step = call["step"]
            if step in ("get_order", "search_policy") and call.get("source"):
                if call["status"] != 200 or "error" in call["source"]:
                    continue
                stores[step] = call["source"]
                same = output_of(call) == call["source"]
                count[f"{step}: replies"] += 1
                count[f"{step}: not valid JSON"] += not output_of(call)
                count[f"{step}: identical JSON"] += same
                count[f"{step}: all values kept"] += kept(call["source"], call["output"])
                if not same:
                    changed.append((row["mode"], row["run_id"], step, call["output"][:200]))
            if step not in ("draft", "review"):
                continue
            for name, key in (("get_order", "order_info"), ("search_policy", "policy_text")):
                if name in stores:
                    text = str(call["input"].get(key, ""))
                    ok = kept(stores[name], text)
                    count[f"{step} <- {name}: received"] += 1
                    count[f"{step} <- {name}: all values kept"] += ok
                    count[f"{step} <- {name}: characters"] += len(text)
                    if not ok:
                        changed.append((row["mode"], row["run_id"], f"{step}/{key}", text[:200]))
    print(json.dumps(table, ensure_ascii=False, indent=1))
    for item in changed[:20]:
        print(*item)


if __name__ == "__main__":
    main()
