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


def test_small_file_not_deferred():
    """Files ≤ 250 lines proceed normally."""
    from deprecationbot.grapher import MigrationUnit
    from deprecationbot.detector import Detection
    from deprecationbot.transformer import load_recipe

    fake = MagicMock()
    fake.messages.create.return_value.content = [
        MagicMock(text="x = 1")
    ]
    unit = MigrationUnit(
        detections=[Detection(file_path="t.py", line=1, column=0,
                    dotted_path="c.b.a", root_name="c", method="a",
                    surface="assistants")],
        file_paths={"t.py"},
    )
    r = load_recipe("recipes/assistants_to_responses.yaml")
    # Build a source under the threshold
    src = "\n".join(["# line " + str(i) for i in range(100)])
    res = transform_unit(unit, src, r, fake)
    # Should NOT be deferred for size
    assert res.status != "deferred" or (
        "file_exceeds_safe_size" not in (res.reason or "")
    )


def test_large_file_is_deferred():
    """Files > 250 lines are deferred with explanation."""
    from deprecationbot.grapher import MigrationUnit
    from deprecationbot.detector import Detection
    from deprecationbot.transformer import load_recipe

    unit = MigrationUnit(
        detections=[Detection(file_path="t.py", line=1, column=0,
                    dotted_path="c.b.a", root_name="c", method="a",
                    surface="assistants")],
        file_paths={"t.py"},
    )
    r = load_recipe("recipes/assistants_to_responses.yaml")
    # Build source exceeding threshold
    src = "\n".join(["# line " + str(i) for i in range(260)])
    res = transform_unit(unit, src, r, None)
    assert res.status == "deferred"
    assert "file_exceeds_safe_size_for_whole_file_transform" in (res.reason or "")
    assert res.new_source is None


def test_apply_transform_returns_new_code_directly():
    """When the LLM returns a complete file, apply_transform returns it directly."""
    src = "# keep me\nfrom openai import OpenAI\nclient = OpenAI()\nx = 1\n"
    new_code = "# rewritten\nfrom openai import OpenAI\nclient = OpenAI()\nresponse = client.responses.create(model='gpt-4o')\n"
    out = apply_transform(src, None, new_code)
    assert out == new_code, "apply_transform should return new_code as-is when LLM returns complete file"
    # New code contains one copy of each statement (no splicing of original)
    assert out.count("from openai import OpenAI") == 1
    assert "# rewritten" in out
    assert "client.responses.create" in out
