from deprecationbot.detector import detect_file_raw
from deprecationbot.binder import find_openai_clients, filter_detections
import libcst as cst


def _wrap(path):
    src = open(path).read()
    return cst.MetadataWrapper(cst.parse_module(src))


def test_finds_openai_client_binding():
    w = _wrap("tests/fixtures/simple_assistant.py")
    names = find_openai_clients(w.module, w)
    assert "client" in names


def test_decoy_client_is_not_openai():
    w = _wrap("tests/fixtures/decoy_client.py")
    names = find_openai_clients(w.module, w)
    assert "client" not in names


def test_decoy_produces_zero_confirmed_detections():
    raw = detect_file_raw("tests/fixtures/decoy_client.py")
    assert len(raw) > 0, "raw detector should match the decoy (regex-level)"
    w = _wrap("tests/fixtures/decoy_client.py")
    names = find_openai_clients(w.module, w)
    confirmed, rejected, _ = filter_detections(raw, names)
    assert confirmed == []
    assert len(rejected) > 0


def test_simple_fixture_all_confirmed():
    raw = detect_file_raw("tests/fixtures/simple_assistant.py")
    w = _wrap("tests/fixtures/simple_assistant.py")
    names = find_openai_clients(w.module, w)
    confirmed, rejected, _ = filter_detections(raw, names)
    assert len(confirmed) == 5
    assert rejected == []


def test_aliased_import_form(tmp_path):
    f = tmp_path / "aliased.py"
    f.write_text(
        "import openai\n"
        "c = openai.OpenAI(api_key='x')\n"
        "t = c.beta.threads.create()\n"
    )
    raw = detect_file_raw(str(f))
    w = _wrap(str(f))
    names = find_openai_clients(w.module, w)
    confirmed, _, _ = filter_detections(raw, names)
    assert len(confirmed) == 1