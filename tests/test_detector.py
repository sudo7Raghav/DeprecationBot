from deprecationbot.detector import detect_file, flatten_attribute
import libcst as cst


def test_detects_all_calls_in_simple_fixture():
    dets = detect_file("tests/fixtures/simple_assistant.py")
    paths = [d.dotted_path for d in dets]
    assert "client.beta.assistants.create" in paths
    assert "client.beta.threads.create" in paths
    assert "client.beta.threads.messages.create" in paths
    assert "client.beta.threads.runs.create_and_poll" in paths
    assert "client.beta.threads.messages.list" in paths
    assert len(dets) == 5


def test_line_numbers_are_real():
    dets = detect_file("tests/fixtures/simple_assistant.py")
    for d in dets:
        assert d.line > 0
        assert d.file_path.endswith("simple_assistant.py")
    # detections should be in ascending line order after sorting
    lines = sorted(d.line for d in dets)
    assert lines == sorted(set(lines)), "no duplicate detections on same line"


def test_no_detections_in_clean_file():
    assert detect_file("tests/fixtures/no_match.py") == []


def test_surface_classification():
    dets = detect_file("tests/fixtures/simple_assistant.py")
    by_path = {d.dotted_path: d.surface for d in dets}
    assert by_path["client.beta.assistants.create"] == "assistants"
    assert by_path["client.beta.threads.messages.create"] == "messages"
    assert by_path["client.beta.threads.runs.create_and_poll"] == "runs"


def test_flatten_attribute():
    mod = cst.parse_module("a.b.c.d()")
    call = mod.body[0].body[0].value
    assert flatten_attribute(call.func) == "a.b.c.d"


def test_malformed_file_returns_empty(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text("def broken(:\n")
    assert detect_file(str(bad)) == []