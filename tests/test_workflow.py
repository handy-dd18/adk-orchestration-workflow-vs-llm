"""Static checks only. The branches are checked on real Workflows with the stub model."""

from pathlib import Path

import pytest
import yaml

from app import texts

SOURCES = {p.name: p.read_text(encoding="utf-8") for p in Path("workflow").glob("*.yaml")}


@pytest.mark.parametrize("source", SOURCES.values(), ids=SOURCES)
def test_yaml_parses_and_has_the_subworkflows(source):
    assert set(yaml.safe_load(source)) == {"main", "call_step", "order_or_note", "policy_as_text"}


def test_shared_subworkflows_are_the_same():
    """Workflows has no include, so the copies are compared here."""
    parsed = [yaml.safe_load(s) for s in SOURCES.values()]
    for name in ("call_step", "order_or_note", "policy_as_text"):
        assert parsed[0][name] == parsed[1][name]


@pytest.mark.parametrize("source", SOURCES.values(), ids=SOURCES)
def test_fixed_replies_match_the_coordinator(source):
    for text in (
        texts.ASK_ORDER_ID,
        texts.ESCALATE,
        texts.ORDER_UNAVAILABLE,
        texts.ORDER_NOT_FOUND,
    ):
        assert text in source
