from deprecationbot.verifier import (
    check_syntax, extract_invariants, compare_invariants
)

OLD = '''
from openai import OpenAI
client = OpenAI()
a = client.beta.assistants.create(
    model="gpt-4o",
    instructions="Be concise.",
    tools=[{"type": "code_interpreter"}],
)
'''

GOOD_NEW = '''
from openai import OpenAI
client = OpenAI()
r = client.responses.create(
    model="gpt-4o",
    instructions="Be concise.",
    tools=[{"type": "code_interpreter"}],
)
'''

BAD_MODEL = GOOD_NEW.replace("gpt-4o", "gpt-4o-mini")
BAD_INSTR = GOOD_NEW.replace("Be concise.", "Be verbose.")
BAD_TOOLS = GOOD_NEW.replace('{"type": "code_interpreter"}', '{"type": "file_search"}')


def test_syntax_check_passes_valid():
    ok, err = check_syntax(GOOD_NEW)
    assert ok and err is None


def test_syntax_check_fails_invalid():
    ok, err = check_syntax("def broken(:\n")
    assert not ok and err


def test_identical_semantics_pass():
    rep = compare_invariants(extract_invariants(OLD), extract_invariants(GOOD_NEW))
    assert rep.passed is True


def test_model_change_is_caught():
    rep = compare_invariants(extract_invariants(OLD), extract_invariants(BAD_MODEL))
    assert rep.passed is False
    assert any("model" in c.name for c in rep.checks if not c.passed)


def test_instruction_change_is_caught():
    rep = compare_invariants(extract_invariants(OLD), extract_invariants(BAD_INSTR))
    assert rep.passed is False


def test_tool_schema_change_is_caught():
    rep = compare_invariants(extract_invariants(OLD), extract_invariants(BAD_TOOLS))
    assert rep.passed is False


def test_non_literal_is_unverified_not_passed():
    src = '''
from openai import OpenAI
client = OpenAI()
M = "gpt-4o"
r = client.responses.create(model=M, instructions="x")
'''
    inv = extract_invariants(src)
    assert any("model" in f for f in list(inv.non_literal_fields))
