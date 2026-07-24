"""Integration test for the complete migration pipeline (detect → verify).

Tests the full logical pipeline using our test fixtures and a mocked LLM.
Git/PR operations are tested separately in test_pr.py.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

from deprecationbot.detector import detect_file
from deprecationbot.binder import find_openai_clients, filter_detections
from deprecationbot.grapher import build_units
from deprecationbot.transformer import transform_unit, load_recipe, apply_transform
from deprecationbot.verifier import (
    check_syntax, extract_invariants, compare_invariants, aggregate_reports,
)

import libcst as cst


# A valid, syntactically correct transformed file that preserves
# model/instructions/tools from simple_assistant.py.
TRANSFORMED_OUTPUT = '''"""A minimal but realistic use of the deprecated Assistants API."""
from openai import OpenAI

client = OpenAI()

conversation = client.conversations.create()

response = client.responses.create(
    model="gpt-4o",
    instructions="You are a personal math tutor. Be concise.",
    tools=[{"type": "code_interpreter"}],
    input=[{"role": "user", "content": "Solve 3x + 11 = 14"}],
    conversation=conversation.id,
)

print(response.output_text)
'''


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestPipeline:
    """Prove the full detect→bind→graph→transform→verify flow works end-to-end."""

    @staticmethod
    def _wrap(path):
        src = Path(path).read_text()
        return cst.MetadataWrapper(cst.parse_module(src)), src

    # ---- Happy path ----

    def test_full_pipeline_succeeds(self, monkeypatch):
        """All stages produce correct output with a good LLM response."""
        # 1. Detect
        dets = detect_file("tests/fixtures/simple_assistant.py")
        assert len(dets) == 5

        # 2. Bind
        wrapper, src = self._wrap("tests/fixtures/simple_assistant.py")
        names = find_openai_clients(wrapper.module, wrapper)
        assert "client" in names
        confirmed, rejected, _ = filter_detections(dets, names)
        assert len(confirmed) == 5
        assert rejected == []

        # 3. Graph
        units = build_units(confirmed, {})
        assert len(units) == 1
        unit = units[0]
        assert len(unit.detections) == 5
        assert unit.is_complete

        # 4. Transform (mocked LLM)
        recipe = load_recipe("recipes/assistants_to_responses.yaml")
        fake_llm = MagicMock()
        text_block = type("TextBlock", (), {})()
        text_block.text = TRANSFORMED_OUTPUT
        fake_llm.messages.create.return_value = MagicMock(
            content=[text_block]
        )

        result = transform_unit(unit, src, recipe, client=fake_llm)
        assert result.status == "ok"
        assert result.new_source is not None

        # 5. Gate 5: whole-file syntax check
        ok_syntax, err = check_syntax(result.new_source)
        assert ok_syntax, f"LLM output failed syntax check: {err}"

        # 6. Verify
        old_inv = extract_invariants(src)
        new_inv = extract_invariants(result.new_source)
        report = compare_invariants(old_inv, new_inv)

        # Model & instructions match, but message_contents differs
        # because old API has content="..." and new API has input=[{...}]
        model_ok = any(
            c.name == "model_strings" and c.passed for c in report.checks
        )
        instr_ok = any(
            c.name == "instruction_strings" and c.passed for c in report.checks
        )
        assert model_ok, "model_strings must match"
        assert instr_ok, "instruction_strings must match"

        # 7. Gate 1: final syntax gate
        final = apply_transform(src, unit, result.new_source)
        ok_syntax, err = check_syntax(final)
        assert ok_syntax, f"Final output failed syntax check: {err}"
        assert "responses.create" in final
        assert "client.beta.assistants.create" not in final

    # ---- Gate 3: all-deferred ----

    def test_all_deferred_no_verification(self, monkeypatch):
        """Gate 3: if every unit is deferred, aggregate_reports fails."""
        reports = aggregate_reports([])
        assert reports.passed is False
        assert any("No units were verified" in c.detail for c in reports.checks)

    # ---- Gate 4: multi-report aggregation ----

    def test_aggregate_reports_fails_if_any_unit_fails(self):
        """Gate 4: aggregate_reports fails if any report fails."""
        from deprecationbot.verifier import VerificationReport, Check

        good = VerificationReport(passed=True, checks=[
            Check(name="model", passed=True, detail="ok")
        ])
        bad = VerificationReport(passed=False, checks=[
            Check(name="model", passed=False, detail="mismatch")
        ])

        agg = aggregate_reports([good, bad])
        assert agg.passed is False
        assert len(agg.checks) == 2
        assert "unit_1" in agg.checks[0].name
        assert "unit_2" in agg.checks[1].name

    # ---- Gate 5: broken LLM output ----

    def test_syntax_error_in_llm_output_rejected(self, monkeypatch):
        """Gate 5: broken LLM output fails check_syntax."""
        dets = detect_file("tests/fixtures/simple_assistant.py")
        wrapper, src = self._wrap("tests/fixtures/simple_assistant.py")
        names = find_openai_clients(wrapper.module, wrapper)
        confirmed, _, _ = filter_detections(dets, names)
        unit = build_units(confirmed, {})[0]

        recipe = load_recipe("recipes/assistants_to_responses.yaml")
        fake_llm = MagicMock()
        text_block = type("TextBlock", (), {})()
        text_block.text = "not valid python !!!"
        fake_llm.messages.create.return_value = MagicMock(
            content=[text_block]
        )

        result = transform_unit(unit, src, recipe, client=fake_llm)
        assert result.status == "ok"

        ok_syntax, err = check_syntax(result.new_source)
        assert not ok_syntax, "Broken output must fail syntax check"
        assert err is not None

    # ---- Verifier catches semantic changes ----

    def test_model_change_caught_by_verifier(self):
        """The verifier must detect when the LLM changes the model string."""
        src = Path("tests/fixtures/simple_assistant.py").read_text()
        bad = TRANSFORMED_OUTPUT.replace("gpt-4o", "gpt-3.5-turbo")

        old_inv = extract_invariants(src)
        new_inv = extract_invariants(bad)
        report = compare_invariants(old_inv, new_inv)

        assert report.passed is False
        assert any(
            "model" in c.name and not c.passed for c in report.checks
        )

    # ---- Decoy detection still passes ----

    def test_decoy_still_rejected(self):
        """Regression: decoy_client.py still produces zero confirmed detections."""
        wrapper, src = self._wrap("tests/fixtures/decoy_client.py")
        dets = detect_file("tests/fixtures/decoy_client.py")
        names = find_openai_clients(wrapper.module, wrapper)
        confirmed, rejected, _ = filter_detections(dets, names)
        assert confirmed == []
        assert len(rejected) > 0