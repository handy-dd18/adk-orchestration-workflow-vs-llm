"""Static checks only. The branches are checked on real Workflows with the stub model."""

from pathlib import Path

import yaml

from app import texts

SOURCE = Path("workflow/main.yaml").read_text(encoding="utf-8")


def test_yaml_parses_and_has_the_subworkflows():
    assert set(yaml.safe_load(SOURCE)) == {"main", "call_step", "order_or_note", "policy_as_text"}


def test_fixed_replies_match_the_coordinator():
    for text in (
        texts.ASK_ORDER_ID,
        texts.ESCALATE,
        texts.ORDER_UNAVAILABLE,
        texts.ORDER_NOT_FOUND,
    ):
        assert text in SOURCE
