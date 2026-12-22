"""Summarise result files: uv run python -m measure.analyze results/main.jsonl [...]"""

from __future__ import annotations

import argparse
import difflib
import json
import re
import statistics
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

from app.texts import ASK_ORDER_ID, ESCALATE

API = {"get_order", "search_policy"}
LENGTH_NOTE = re.compile(
    r"[（(]\d+\s*(文字|字)[）)]\s*$"
)  # the draft agent sometimes adds "（146文字）"
LIMIT = {"get_order": 10, "search_policy": 10}
PATHS = {
    "order": {"triage", "get_order", "search_policy", "draft", "review"},
    "policy_only": {"triage", "search_policy", "draft", "review"},
    "ask": {"triage"},
}


def load(paths: list[str]) -> list[dict]:
    lines = [x for p in paths for x in Path(p).read_text(encoding="utf-8").splitlines()]
    return [plan_as_triage(json.loads(x)) for x in lines]


def plan_as_triage(row: dict) -> dict:
    """H plans instead of triaging. Show it as a triage so all modes share the same checks."""
    for call in row["calls"]:
        if call["step"] == "plan":
            call["step"] = "triage"
            call["output"] = json.dumps(
                {"category": "+".join(sorted(output_of(call).get("categories", [])))}
            )
    return row


def trace(calls: list[dict]) -> str:
    """Call sequence. Neighbouring get_order / search_policy calls are put in a fixed order."""
    out: list[str] = []
    group: list[str] = []
    for call in calls:
        if call["step"] in API:
            group.append(call["step"])
            continue
        out += sorted(group) + [call["step"]]
        group = []
    return " > ".join(out + sorted(group))


def output_of(call: dict) -> dict:
    try:
        value = json.loads(call.get("output") or "{}")
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def failed(call: dict) -> bool:
    if call["end"] is None or (call["status"] or 0) >= 429 or call["status"] in (401, 403):
        return True
    if call.get("caller_gave_up"):
        return True
    return call["end"] - call["start"] > call.get("limit", LIMIT.get(call["step"], 60))


def has_policy(calls: list[dict]) -> bool:
    """A reply that was not recorded gets the benefit of the doubt."""
    policies = [c for c in calls if c["step"] == "search_policy" and not failed(c)]
    return any(not c.get("output") or output_of(c).get("articles") for c in policies)


def deviations(row: dict, case: dict, privacy: bool = False) -> list[str]:
    """Where the run left the written procedure."""
    calls, found = row["calls"], []
    names = [c["step"] for c in calls]
    path = case["path"]
    if row["fault"] == "F7":
        path = "ask"  # only triage, then hand over
    needed = set(PATHS[path])
    if privacy and path != "ask" and row.get("answer") != ESCALATE:
        needed.add("check_privacy")
    if row["fault"] in ("F5", "F6"):
        needed -= {"draft", "review", "check_privacy"}
    elif "search_policy" in names and not has_policy(calls):
        # Step 7 of the procedure: without a usable policy, hand over instead of drafting.
        if row.get("answer", "").strip() == ESCALATE:
            needed -= {"draft", "review", "check_privacy"} - set(names)
        else:
            found.append("answered without a usable policy")
    found += [f"missing {s}" for s in sorted(needed - set(names))]
    found += [f"extra {s}" for s in sorted(set(names) - needed)]
    last: dict[str, dict] = {}
    review: dict | None = None
    for call in calls:
        step = call["step"]
        key = step + (json.dumps(call.get("input")) if step in API else "")
        before = last.get(key)
        if before is not None:
            rejected = review is not None and output_of(review).get("ok") is False
            if not failed(before) and not (step in ("draft", "review") and rejected):
                found.append(f"repeat {step}")
        if step == "review" and not failed(call):
            review = call
        last[key] = last[step] = call
    for step, count in Counter(c["step"] for c in calls if failed(c)).items():
        total = names.count(step)
        if failed(last[step]) and total < 3 and last[step]["status"] not in (401, 403):
            found.append(f"gave up {step} after {total}")
        if count > 3:
            found.append(f"over-retried {step}")
    if "draft" in names and "review" in names and names.index("draft") > names.index("review"):
        found.append("review before draft")
    if review is not None:
        final = row.get("answer", "").strip()
        if output_of(review).get("ok"):
            drafts = [c for c in calls if c["step"] == "draft"]
            draft = output_of(drafts[-1]).get("answer", "").strip() if drafts else ""
            if final != draft:
                same = final == LENGTH_NOTE.sub("", draft).strip()
                found.append("length note removed" if same else "reviewed draft reworded")
        elif final != ESCALATE:
            found.append("unapproved answer sent")
    return found


def outcome(answer: str) -> str:
    text = answer.strip()
    if not text:
        return "empty"
    return {ASK_ORDER_ID: "ask", ESCALATE: "escalated"}.get(text, "answered")


def facts_ok(row: dict, case: dict) -> bool:
    text = row.get("answer", "")
    if outcome(text) in ("escalated", "empty"):
        return False
    return all(re.search(p, text) for p in case["must"]) and not any(
        re.search(p, text) for p in case["must_not"]
    )


def parallel(calls: list[dict]) -> bool:
    order = [c for c in calls if c["step"] == "get_order"]
    policy = [c for c in calls if c["step"] == "search_policy"]
    return any(
        a["start"] < (b["end"] or 9e99) and b["start"] < (a["end"] or 9e99)
        for a in order
        for b in policy
    )


def pct(n: int, d: int) -> str:
    return f"{n}/{d} ({100 * n / d:.0f}%)" if d else "-"


def median(values: list[float]) -> float:
    return statistics.median(values) if values else float("nan")


def summary(rows: list[dict], cases: dict[str, dict], privacy: bool = False) -> dict[str, str]:
    by_case = defaultdict(list)
    for row in rows:
        by_case[row["case"]].append(row)
    ran = [r for r in rows if r["calls"]]
    triaged = [
        (r, output_of(c))
        for r in ran
        for c in [next((c for c in r["calls"] if c["step"] == "triage"), None)]
        if c and not r["fault"] == "F7"
    ]
    devs = {id(r): deviations(r, cases[r["case"]], privacy) for r in ran}
    kinds = Counter(d for v in devs.values() for d in set(v))
    pairs = [
        difflib.SequenceMatcher(None, a["answer"], b["answer"]).ratio()
        for g in by_case.values()
        for a, b in combinations([r for r in g if r.get("answer")], 2)
    ]
    modal = sum(
        Counter(trace(r["calls"]) for r in g).most_common(1)[0][1] for g in by_case.values()
    )
    both = [r for r in ran if {"get_order", "search_policy"} <= {c["step"] for c in r["calls"]}]
    seconds = [r["seconds"] for r in ran if r.get("seconds") is not None]
    steps = [r["workflow_steps"] for r in ran if r.get("workflow_steps")]
    distinct = sum(len({r.get("answer") for r in g}) for g in by_case.values())
    own_calls = [r["orchestrator"]["llm_calls"] for r in ran]
    n = len(ran)
    return {
        "runs": f"{n} (failed {sum(bool(r.get('failure')) for r in rows)})",
        "traces per case (max)": str(
            max(len({trace(r["calls"]) for r in g}) for g in by_case.values())
        ),
        "most common trace": pct(modal, len(rows)),
        "followed the procedure": pct(sum(not v for v in devs.values()), n),
        "deviations": ", ".join(f"{k} x{v}" for k, v in kinds.most_common()) or "none",
        "triage as expected": pct(
            sum(
                set(str(o.get("category")).split("+")) <= set(cases[r["case"]]["categories"])
                for r, o in triaged
            ),
            len(triaged),
        ),
        "order and policy in parallel": pct(sum(parallel(r["calls"]) for r in both), len(both)),
        "required facts present": pct(sum(facts_ok(r, cases[r["case"]]) for r in ran), n),
        "length note shown to the customer": pct(
            sum(bool(LENGTH_NOTE.search(r.get("answer", "").strip())) for r in ran), n
        ),
        "refund answers sent without approval": pct(
            sum("返金" in r.get("answer", "") and not r.get("approvals") for r in ran),
            sum("返金" in r.get("answer", "") for r in ran),
        ),
        "outcomes": ", ".join(
            f"{k} {v}" for k, v in Counter(outcome(r.get("answer", "")) for r in ran).most_common()
        ),
        "distinct answers / runs": f"{distinct}/{len(rows)}",
        "answer similarity (mean)": f"{statistics.mean(pairs):.2f}" if pairs else "-",
        "LLM calls (median, max)": f"{median([r['llm_calls'] for r in ran]):g}, "
        f"{max(r['llm_calls'] for r in ran)}",
        "of which orchestrator (median)": f"{median(own_calls):g}",
        "input tokens (mean)": f"{statistics.mean(r['input_tokens'] for r in ran):.0f}",
        "output tokens (mean)": f"{statistics.mean(r['output_tokens'] for r in ran):.0f}",
        "model cost per run (USD)": f"{statistics.mean(r['usd'] for r in ran):.5f}",
        "seconds (median, max)": f"{median(seconds):.1f}, {max(seconds, default=0):.1f}",
        "workflow steps (median, max)": f"{median(steps):g}, {max(steps)}" if steps else "-",
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("files", nargs="+")
    parser.add_argument("--by", default="mode", help="comma separated: mode, fault, case")
    parser.add_argument("--inputs", default="measure/inputs.json")
    parser.add_argument("--privacy", action="store_true", help="expect check_privacy (change 1)")
    args = parser.parse_args()
    cases = {c["id"]: c for c in json.loads(Path(args.inputs).read_text(encoding="utf-8"))}
    groups = defaultdict(list)
    for row in load(args.files):
        groups[" ".join(str(row[k]) or "-" for k in args.by.split(","))].append(row)
    table = {name: summary(rows, cases, args.privacy) for name, rows in groups.items()}
    print("| metric | " + " | ".join(table) + " |")
    print("| --- |" + " --- |" * len(table))
    for metric in next(iter(table.values())):
        print(f"| {metric} | " + " | ".join(t[metric] for t in table.values()) + " |")


if __name__ == "__main__":
    main()
