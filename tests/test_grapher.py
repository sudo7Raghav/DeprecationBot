from deprecationbot.detector import detect_file
from deprecationbot.grapher import build_units


def test_simple_fixture_forms_one_unit():
    dets = detect_file("tests/fixtures/simple_assistant.py")
    units = build_units(dets, {})
    assert len(units) == 1, f"expected 1 unit, got {len(units)}"
    u = units[0]
    assert len(u.detections) == 5
    assert u.is_complete is True


def test_unit_identifies_variables():
    dets = detect_file("tests/fixtures/simple_assistant.py")
    u = build_units(dets, {})[0]
    assert u.assistant_var == "assistant"
    assert u.thread_var == "thread"


def test_two_independent_threads_form_two_units(tmp_path):
    f = tmp_path / "two.py"
    f.write_text(
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "a1 = client.beta.assistants.create(model='gpt-4o', instructions='x')\n"
        "t1 = client.beta.threads.create()\n"
        "r1 = client.beta.threads.runs.create(thread_id=t1.id, assistant_id=a1.id)\n"
        "a2 = client.beta.assistants.create(model='gpt-4o', instructions='y')\n"
        "t2 = client.beta.threads.create()\n"
        "r2 = client.beta.threads.runs.create(thread_id=t2.id, assistant_id=a2.id)\n"
    )
    dets = detect_file(str(f))
    units = build_units(dets, {})
    assert len(units) == 2


def test_incomplete_unit_flagged(tmp_path):
    f = tmp_path / "partial.py"
    f.write_text(
        "from openai import OpenAI\n"
        "client = OpenAI()\n"
        "t = client.beta.threads.create()\n"
    )
    dets = detect_file(str(f))
    units = build_units(dets, {})
    assert len(units) == 1
    assert units[0].is_complete is False