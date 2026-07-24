from unittest.mock import MagicMock
from deprecationbot.transformer import (
    load_recipe, build_prompt, transform_unit, apply_transform
)
from deprecationbot.detector import detect_file
from deprecationbot.grapher import build_units


def test_recipe_loads_and_validates():
    r = load_recipe("recipes/assistants_to_responses.yaml")
    assert r["provider"] == "openai"
    assert "map" in r and "invariants" in r


def test_prompt_contains_source_and_recipe():
    dets = detect_file("tests/fixtures/simple_assistant.py")
    unit = build_units(dets, {})[0]
    src = open("tests/fixtures/simple_assistant.py").read()
    r = load_recipe("recipes/assistants_to_responses.yaml")
    p = build_prompt(unit, src, r)
    assert "beta.assistants.create" in p
    assert "DEFER" in p
    assert "gpt-4o" in p


def test_transform_handles_defer_response():
    fake = MagicMock()
    fake.messages.create.return_value.content = [
        MagicMock(text="DEFER: streaming not supported by recipe")
    ]
    dets = detect_file("tests/fixtures/simple_assistant.py")
    unit = build_units(dets, {})[0]
    src = open("tests/fixtures/simple_assistant.py").read()
    r = load_recipe("recipes/assistants_to_responses.yaml")
    res = transform_unit(unit, src, r, fake)
    assert res.status == "deferred"
    assert "streaming" in res.reason


def test_transform_strips_markdown_fences():
    fake = MagicMock()
    fake.messages.create.return_value.content = [
        MagicMock(text="```python\nx = 1\n```")
    ]
    dets = detect_file("tests/fixtures/simple_assistant.py")
    unit = build_units(dets, {})[0]
    src = open("tests/fixtures/simple_assistant.py").read()
    r = load_recipe("recipes/assistants_to_responses.yaml")
    res = transform_unit(unit, src, r, fake)
    assert res.new_source is not None
    assert "```" not in res.new_source


def test_apply_transform_preserves_comments():
    src = "# keep me\nfrom openai import OpenAI\nclient = OpenAI()\nx = 1\n"
    out = apply_transform(src, None, "x = 2")
    assert "# keep me" in out