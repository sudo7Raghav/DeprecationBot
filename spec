# DeprecationBot — Build Specification

**A tool that automatically migrates Python codebases off OpenAI's deprecated Assistants API (shutdown: 2026-08-26) to the Responses API, verifies the migration is semantically equivalent, and opens a tested pull request.**

---

## HOW TO USE THIS DOCUMENT

You are feeding this to an AI coding agent (DeepSeek via Cline / Roo Code / Continue in VS Code).

**Do NOT paste this entire document into the agent at once.** Long specs cause agents to hallucinate, skip steps, and lose context. Instead:

1. Save this file in your project root as `SPEC.md`.
2. Start a new agent session. Paste **only the "AGENT PRIMER"** section below.
3. Then paste **Part 0**. Let it build. Run the tests yourself. Confirm they pass.
4. Only then paste **Part 1**. Repeat.
5. After each part, commit to git: `git commit -am "Part N complete"`. If a later part goes wrong, you can roll back.

**Rule: never move to the next part until the current part's tests pass.** An agent that builds Parts 1–6 without testing produces 2000 lines of code that does not work and cannot be debugged.

---

## AGENT PRIMER

*(Paste this block first, at the start of every new agent session.)*

```
You are helping build a Python CLI tool called DeprecationBot.

PURPOSE: It scans Python repositories for code calling OpenAI's deprecated
Assistants API (client.beta.assistants.*, client.beta.threads.*), rewrites
that code to use the modern Responses API, verifies the rewrite preserves
semantics, and opens a GitHub pull request.

CRITICAL CONSTRAINTS — follow these exactly:

1. Use `libcst`, NOT the stdlib `ast` module, for all parsing and rewriting.
   libcst preserves comments and formatting. Stdlib ast destroys them, which
   produces huge unreadable diffs that maintainers reject. This is non-negotiable.

2. NEVER make network calls to OpenAI. This tool does not call the OpenAI API.
   It only reads and rewrites source code that calls it. The only network calls
   permitted are: (a) the Anthropic API for code transformation, (b) GitHub via
   the `gh` CLI.

3. Write small, testable modules. Every module gets a corresponding pytest file.

4. Never silently skip a code pattern you do not recognize. Record it in a
   `deferred` list with a reason. Silent skips produce broken migrations.

5. Use type hints throughout. Use `rich` for terminal output.

6. Do not invent OpenAI API method names. If unsure of a mapping, mark it
   deferred rather than guessing.

Ask me before making architectural changes not described in the spec.
Build only what the current part describes. Do not build ahead.
```

---

## PROJECT STRUCTURE (final state)

```
deprecationbot/
├── SPEC.md
├── pyproject.toml
├── .env                      # ANTHROPIC_API_KEY (gitignored)
├── .gitignore
├── recipes/
│   └── assistants_to_responses.yaml
├── deprecationbot/
│   ├── __init__.py
│   ├── detector.py           # Part 1
│   ├── binder.py             # Part 2
│   ├── grapher.py            # Part 3
│   ├── transformer.py        # Part 4
│   ├── verifier.py           # Part 5
│   ├── pr.py                 # Part 6
│   ├── scanner.py            # Part 7
│   └── cli.py                # Part 8
└── tests/
    ├── fixtures/
    │   ├── simple_assistant.py
    │   ├── decoy_client.py
    │   ├── multi_file/
    │   └── no_match.py
    ├── test_detector.py
    ├── test_binder.py
    ├── test_grapher.py
    ├── test_transformer.py
    ├── test_verifier.py
    └── test_pr.py
```

---

# PART 0 — Project Setup

### Goal
Working Python project skeleton with dependencies installed and test fixtures in place.

### Instructions for the agent

Create the following:

**`pyproject.toml`**
```toml
[project]
name = "deprecationbot"
version = "0.1.0"
description = "Automatically migrate code off deprecated AI provider APIs"
requires-python = ">=3.10"
dependencies = [
    "libcst>=1.1.0",
    "anthropic>=0.40.0",
    "rich>=13.0.0",
    "pyyaml>=6.0",
    "click>=8.1.0",
]

[project.optional-dependencies]
dev = ["pytest>=7.4.0", "pytest-cov"]

[project.scripts]
deprecationbot = "deprecationbot.cli:main"

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"
```

**`.gitignore`**
```
.venv/
__pycache__/
*.pyc
.env
.pytest_cache/
work/
*.egg-info/
```

**`deprecationbot/__init__.py`** — empty file.

**Test fixtures.** These are the ground truth for every later test. Create exactly:

**`tests/fixtures/simple_assistant.py`**
```python
"""A minimal but realistic use of the deprecated Assistants API."""
from openai import OpenAI

client = OpenAI()

assistant = client.beta.assistants.create(
    name="Math Tutor",
    instructions="You are a personal math tutor. Be concise.",
    model="gpt-4o",
    tools=[{"type": "code_interpreter"}],
)

thread = client.beta.threads.create()

client.beta.threads.messages.create(
    thread_id=thread.id,
    role="user",
    content="Solve 3x + 11 = 14",
)

run = client.beta.threads.runs.create_and_poll(
    thread_id=thread.id,
    assistant_id=assistant.id,
)

messages = client.beta.threads.messages.list(thread_id=thread.id)
print(messages)
```

**`tests/fixtures/decoy_client.py`** — this exists to prove the binder works. A naive regex matcher will produce false positives here. A correct binder produces zero detections.
```python
"""A file with a variable named `client` that is NOT an OpenAI client."""


class FakeSDK:
    class beta:
        class threads:
            @staticmethod
            def create():
                return {"id": "not_openai"}


client = FakeSDK()
thread = client.beta.threads.create()
print(thread)
```

**`tests/fixtures/no_match.py`**
```python
"""A file with no OpenAI usage at all."""
import json


def main():
    data = {"hello": "world"}
    return json.dumps(data)
```

### Setup commands (you run these, not the agent)
```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
```

### ✅ TEST PART 0
```bash
python -c "import libcst; import anthropic; import rich; print('deps ok')"
pytest --collect-only
```

**Acceptance criteria:**
- `deps ok` prints with no ImportError.
- `pytest --collect-only` runs without crashing (collecting 0 tests is fine here).
- All three fixture files exist and are valid Python: `python -m py_compile tests/fixtures/*.py` exits 0.

**Commit:** `git commit -am "Part 0: project skeleton"`

---

# PART 1 — The Detector

### Goal
Find every call to the deprecated Assistants API in a Python file, with accurate line numbers.

### Background the agent needs

In libcst, the call `client.beta.threads.messages.create(...)` parses as nested `Attribute` nodes:

```
Call(
  func=Attribute(
    value=Attribute(
      value=Attribute(
        value=Attribute(value=Name("client"), attr="beta"),
        attr="threads"),
      attr="messages"),
    attr="create")
)
```

So you need a helper that flattens an attribute chain back into a dotted string like `"client.beta.threads.messages.create"`.

### Instructions for the agent

Create `deprecationbot/detector.py` containing:

**A dataclass `Detection`** with fields:
- `file_path: str`
- `line: int`
- `column: int`
- `dotted_path: str` — e.g. `"client.beta.threads.create"`
- `root_name: str` — the leftmost identifier, e.g. `"client"`
- `method: str` — the final segment, e.g. `"create"`
- `surface: str` — one of `"assistants"`, `"threads"`, `"messages"`, `"runs"`, `"unknown"`

**A helper `flatten_attribute(node) -> str | None`** that walks nested `Attribute`/`Name` nodes and returns the dotted string, or `None` if the chain contains anything that isn't a plain attribute access (e.g. subscripts, calls in the middle).

**A visitor class `AssistantsDetector(cst.CSTVisitor)`** that:
- Declares `METADATA_DEPENDENCIES = (cst.metadata.PositionProvider,)`
- Overrides `visit_Call`
- Flattens the call's `func`
- Matches against these deprecated patterns (substring match on the dotted path, after the root variable):
  - `beta.assistants.`
  - `beta.threads.`
- Records a `Detection` with real line/column from `PositionProvider`
- Classifies `surface` by which segment appears: `assistants`, `messages`, `runs`, else `threads`

**A public function `detect_file(path: str) -> list[Detection]`** that reads the file, wraps it in `cst.MetadataWrapper(cst.parse_module(source))`, runs the visitor, and returns detections. It must not raise on files that fail to parse — catch `cst.ParserSyntaxError` and return an empty list.

**A public function `detect_repo(root: str) -> list[Detection]`** that walks a directory for `*.py` files (skipping `.venv`, `node_modules`, `.git`, `__pycache__`, `site-packages`) and aggregates detections.

### ✅ TEST PART 1

Create `tests/test_detector.py`:

```python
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
```

```bash
pytest tests/test_detector.py -v
```

**Acceptance criteria:** all 6 tests pass. Note `decoy_client.py` is *expected* to produce a false positive at this stage — Part 2 fixes it.

**Commit:** `git commit -am "Part 1: detector"`

---

# PART 2 — The Binder

### Goal
Eliminate false positives by confirming the root variable is actually an OpenAI client.

### Why this matters
Without this, any project with a variable named `client` that has a `.beta.threads` attribute gets a bogus PR. That is how you get your GitHub account flagged as a spammer. This part is what makes the tool trustworthy.

### Instructions for the agent

Create `deprecationbot/binder.py`.

Use libcst's `cst.metadata.ScopeProvider` to resolve names to their assignments. Implement:

**`find_openai_clients(module, wrapper) -> set[str]`** — returns the set of variable names bound to an OpenAI client. Detect these binding forms:
- `client = OpenAI()` / `client = AsyncOpenAI()`
- `client = openai.OpenAI()` / `client = openai.AsyncOpenAI()`
- `client = OpenAI(api_key=...)` — any kwargs
- `self.client = OpenAI()` — record as `self.client`
- Module-level `import openai` followed by direct `openai.beta.threads.*` usage — treat root `openai` as a client if `import openai` is present

**`filter_detections(detections, client_names) -> tuple[list, list]`** — returns `(confirmed, rejected)`. A detection is confirmed if its `root_name` is in `client_names`.

**Update `detect_file`** in `detector.py` (or add `detect_file_bound`) so the default public path runs detection *then* binding, returning only confirmed detections. Keep the raw version available for tests.

**Add an `unresolved` category:** if a detection's root name cannot be resolved at all (e.g. it comes from a function parameter or an import from another module), do NOT confirm and do NOT silently drop it — return it in a third list `unresolved` for manual review. Log it.

### ✅ TEST PART 2

Create `tests/test_binder.py`:

```python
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
    confirmed, rejected = filter_detections(raw, names)
    assert confirmed == []
    assert len(rejected) > 0


def test_simple_fixture_all_confirmed():
    raw = detect_file_raw("tests/fixtures/simple_assistant.py")
    w = _wrap("tests/fixtures/simple_assistant.py")
    names = find_openai_clients(w.module, w)
    confirmed, rejected = filter_detections(raw, names)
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
    confirmed, _ = filter_detections(raw, names)
    assert len(confirmed) == 1
```

```bash
pytest tests/test_binder.py -v
```

**Acceptance criteria:** all pass. **`test_decoy_produces_zero_confirmed_detections` is the single most important test in the project.** If it fails, stop and fix before continuing.

**Commit:** `git commit -am "Part 2: binder"`

---

# PART 3 — The Grapher

### Goal
Group related calls into migration units. You cannot migrate a single call in isolation — an assistant, a thread, its messages, and its run all collapse into ONE `responses.create()` call.

### Instructions for the agent

Create `deprecationbot/grapher.py`.

**Dataclass `MigrationUnit`:**
- `detections: list[Detection]`
- `file_paths: set[str]`
- `assistant_var: str | None` — variable holding the assistant
- `thread_var: str | None`
- `run_var: str | None`
- `is_complete: bool` — True if the unit contains at least an assistant-or-thread creation plus a run
- `crosses_files: bool`

**`build_units(detections, module_map) -> list[MigrationUnit]`**

Algorithm:
1. For each detection, determine what variable (if any) receives its result. Walk up to the enclosing `Assign` node — `assistant = client.beta.assistants.create(...)` binds `assistant`.
2. For each detection, extract the *identifier arguments* it consumes: the values passed to `thread_id=`, `assistant_id=`, `run_id=`. Record the variable they trace back to (`thread.id` → `thread`).
3. Build an undirected graph: an edge between detection A and detection B if A binds a variable that B consumes.
4. Take connected components. Each component is one `MigrationUnit`.
5. Mark `is_complete` if the component has both a creation call and a run call.

Use a plain `dict[str, set[str]]` adjacency map plus iterative DFS. Do not add a `networkx` dependency for this.

**Handle incomplete units:** if a component has a `threads.create()` but no run, it is still a unit — flag `is_complete=False` and let the transformer decide.

### ✅ TEST PART 3

Create `tests/test_grapher.py`:

```python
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
```

```bash
pytest tests/test_grapher.py -v
```

**Acceptance criteria:** all 4 pass. `test_two_independent_threads_form_two_units` proves your graph isn't just lumping everything together.

**Commit:** `git commit -am "Part 3: grapher"`

---

# PART 4 — The Recipe + Transformer

### Goal
Rewrite each `MigrationUnit` from Assistants API to Responses API.

### ⚠️ CRITICAL INSTRUCTION — read before building

**The exact Responses API surface must be verified against OpenAI's official migration guide before this part is written.** Do not rely on the agent's training data for method names and parameter names — it may be stale.

**You (the human) do this first:**
1. Open <https://platform.openai.com/docs/assistants/migration> (and the Responses API reference).
2. Copy the actual mapping table and a real before/after code example.
3. Paste that into the agent along with Part 4.

The recipe file below is a **template with the structure you need**. Fill the `map:` section from the live docs. If a mapping is uncertain, mark it `DEFER` rather than guessing — a wrong migration that silently changes behaviour is far worse than one that asks for human review.

### Instructions for the agent

**Create `recipes/assistants_to_responses.yaml`:**
```yaml
id: openai.assistants.v2->responses.v1
provider: openai
sunset_date: "2026-08-26"
source_doc: "https://platform.openai.com/docs/assistants/migration"

detect:
  requires_any:
    - beta.assistants.create
    - beta.threads.create

# FILL FROM OFFICIAL DOCS — do not guess
map:
  assistant.instructions: DEFER   # -> replace with verified target field
  assistant.model:        DEFER
  assistant.tools:        DEFER
  thread.messages:        DEFER
  run.poll_loop:          DEFER

invariants:
  - model_string_preserved
  - instructions_text_preserved
  - tool_schemas_preserved
  - message_order_preserved

defer_if:
  - streaming_used
  - file_search_tool_used
  - submit_tool_outputs_used
  - assistant_id_loaded_from_env_or_db
```

**Create `deprecationbot/transformer.py`:**

**`load_recipe(path) -> dict`** — parse YAML, validate required keys present.

**`build_prompt(unit, source_slice, recipe) -> str`** — construct the Anthropic API prompt. It must:
- Include the recipe mapping table verbatim
- Include the exact source code of the unit
- Instruct: return ONLY the rewritten code, no markdown fences, no explanation
- Instruct: preserve all comments, variable names, and surrounding code exactly
- Instruct: if any part of the mapping is marked DEFER or the pattern is unrecognized, return the literal string `DEFER: <reason>` instead of code

**`transform_unit(unit, source, recipe, client) -> TransformResult`** where `TransformResult` has `status` (`"ok"` | `"deferred"` | `"error"`), `new_source: str | None`, `reason: str | None`.

Call the Anthropic API with `model="claude-sonnet-4-6"`, `max_tokens=4000`, `temperature=0`. Read the key from `ANTHROPIC_API_KEY` env var. Strip markdown fences from the response defensively even though you asked for none.

**`apply_transform(original_source, unit, new_code) -> str`** — splice the new code back in. **Use libcst to replace the specific statement range, not string concatenation.** Implement a `cst.CSTTransformer` that replaces the matched statement nodes.

**Add a `--dry-run` mode** that prints the diff without writing files. Default to dry-run; require an explicit `--write` flag to modify anything.

### ✅ TEST PART 4

Create `tests/test_transformer.py`. **These tests must not hit the network** — mock the Anthropic client.

```python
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
```

```bash
pytest tests/test_transformer.py -v
```

**Manual smoke test (costs a few cents):**
```bash
export ANTHROPIC_API_KEY=sk-ant-...
python -m deprecationbot.cli migrate tests/fixtures/simple_assistant.py --dry-run
```
Read the printed diff **with your own eyes**. Does the rewrite look correct against the official docs? If not, fix the recipe, not the code.

**Acceptance criteria:** all 5 tests pass, and the manual dry-run produces a diff you personally judge to be correct.

**Commit:** `git commit -am "Part 4: transformer"`

---

# PART 5 — The Verifier

### Goal
Prove the rewrite didn't change what the model actually receives. **This is the component that makes maintainers merge your PR instead of closing it.**

Build two tiers. Tier 2 is explicitly out of scope for now.

### Instructions for the agent

Create `deprecationbot/verifier.py`.

**Tier 0 — Syntactic validity**

`check_syntax(source: str) -> tuple[bool, str | None]` — attempt `cst.parse_module(source)` and `compile(source, "<string>", "exec")`. Return `(False, error_message)` on failure. Any file failing Tier 0 must never reach a PR.

**Tier 1 — Static invariant extraction**

This is the real work. Extract semantically meaningful values from BOTH the old and new AST and compare them.

`extract_invariants(source: str) -> Invariants` where `Invariants` is a dataclass:
- `model_strings: set[str]` — every string literal passed to a `model=` kwarg
- `instruction_strings: set[str]` — every string passed to `instructions=` or `system=`
- `tool_schemas: list[dict]` — every dict literal in a `tools=` list, normalized (keys sorted, converted to JSON string for comparison)
- `message_contents: list[str]` — string literals passed to `content=`
- `non_literal_fields: set[str]` — fields whose value is a variable/f-string rather than a literal

`compare_invariants(old, new) -> VerificationReport` with:
- `passed: bool`
- `checks: list[Check]` — each with `name`, `passed`, `detail`
- Fail if: model strings differ, instruction strings differ, tool schemas differ, message contents differ or reorder

**Handle non-literals honestly.** If `model=MODEL_NAME` (a variable), you cannot statically verify it. Record it in `non_literal_fields` and emit a check with status `"unverified"` — NOT `"passed"`. The PR body must state exactly how many fields were verified and how many were unverified. Never claim verification you didn't perform.

`render_report(report) -> str` — markdown suitable for embedding in a PR body.

### ✅ TEST PART 5

Create `tests/test_verifier.py`:

```python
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
    assert "model" in inv.non_literal_fields
```

```bash
pytest tests/test_verifier.py -v
```

**Acceptance criteria:** all 7 pass. The three "is_caught" tests are the ones that matter — a verifier that never fails is worthless.

**Commit:** `git commit -am "Part 5: verifier"`

---

# PART 6 — The PR Emitter

### Goal
Fork, branch, commit, push, open PR — with hard safety rails.

### ⚠️ Safety rails are mandatory, not optional
Opening dozens of near-identical automated PRs is the exact signature GitHub's spam detection looks for. Getting flagged ends the project. These limits are part of the spec.

### Instructions for the agent

Create `deprecationbot/pr.py`. Shell out to the `gh` CLI via `subprocess`. Do not add a GitHub SDK dependency.

**`check_contributing(repo_dir) -> str | None`** — look for `CONTRIBUTING.md`, `.github/CONTRIBUTING.md`. If found, grep for phrases like `open an issue first`, `discuss before`, `no automated`, `no bot`. Return the matched phrase. **If matched, the tool must refuse to open a PR** and instead print guidance to open an issue manually.

**`fork_and_clone(repo, workdir) -> str`** — `gh repo fork {repo} --clone --remote` into `workdir`. Return local path.

**`create_branch(repo_dir, name)`** — branch name `deprecationbot/assistants-migration`.

**`commit_changes(repo_dir, message)`** — `git add -A` **restricted to only the files you modified** (pass explicit paths; never blanket-add). Then commit.

**`open_pr(repo, repo_dir, branch, title, body_path) -> str`** — push to fork, then `gh pr create --repo {repo} --head {user}:{branch} --title ... --body-file ...`. Return PR URL.

**`build_pr_body(unit_count, report, deferred, sunset_date) -> str`** — generate markdown containing:
- What changed and why (link to OpenAI's deprecation notice)
- The verification report table from Part 5
- An explicit count of verified vs unverified fields
- Any deferred units, listed honestly
- A line stating the PR was generated by DeprecationBot with a link to the repo

**Rate limiter class `PRBudget`:**
- `max_prs_total` — default **20**, hard cap 25
- `min_seconds_between` — default **300** (5 minutes)
- Persist state to `.deprecationbot_budget.json` so it survives restarts
- `can_open() -> tuple[bool, str]` — refuse with a reason when exhausted

**Hard refusals — the tool must exit non-zero and open no PR if:**
- Verification report `passed` is False
- Tier 0 syntax check failed
- `check_contributing` matched a restriction
- The diff touches any file that contains no detections (i.e. unrelated files)
- PR budget exhausted

### ✅ TEST PART 6

Create `tests/test_pr.py`. **Mock all subprocess calls — do not touch the network or GitHub in tests.**

```python
from unittest.mock import patch, MagicMock
from deprecationbot.pr import (
    check_contributing, build_pr_body, PRBudget
)


def test_contributing_restriction_detected(tmp_path):
    (tmp_path / "CONTRIBUTING.md").write_text(
        "Please open an issue first before submitting a PR."
    )
    assert check_contributing(str(tmp_path)) is not None


def test_contributing_permissive_passes(tmp_path):
    (tmp_path / "CONTRIBUTING.md").write_text("PRs welcome! Run tests first.")
    assert check_contributing(str(tmp_path)) is None


def test_no_contributing_file_is_fine(tmp_path):
    assert check_contributing(str(tmp_path)) is None


def test_pr_body_includes_verification_and_link():
    class R:
        passed = True
        checks = []
    body = build_pr_body(1, R(), [], "2026-08-26")
    assert "2026-08-26" in body
    assert "DeprecationBot" in body


def test_budget_blocks_after_limit(tmp_path):
    b = PRBudget(state_path=str(tmp_path / "b.json"), max_prs_total=2,
                 min_seconds_between=0)
    assert b.can_open()[0]
    b.record()
    assert b.can_open()[0]
    b.record()
    assert b.can_open()[0] is False


def test_budget_enforces_delay(tmp_path):
    b = PRBudget(state_path=str(tmp_path / "b.json"), max_prs_total=10,
                 min_seconds_between=300)
    b.record()
    ok, reason = b.can_open()
    assert ok is False
    assert "wait" in reason.lower() or "seconds" in reason.lower()


def test_budget_persists_across_instances(tmp_path):
    p = str(tmp_path / "b.json")
    b1 = PRBudget(state_path=p, max_prs_total=5, min_seconds_between=0)
    b1.record(); b1.record()
    b2 = PRBudget(state_path=p, max_prs_total=5, min_seconds_between=0)
    assert b2.count == 2


@patch("subprocess.run")
def test_fork_calls_gh(mock_run, tmp_path):
    from deprecationbot.pr import fork_and_clone
    mock_run.return_value = MagicMock(returncode=0, stdout="")
    fork_and_clone("owner/repo", str(tmp_path))
    args = mock_run.call_args[0][0]
    assert "gh" in args[0]
    assert "fork" in args
```

```bash
pytest tests/test_pr.py -v
```

**Manual dry test:** run the full pipeline against a repo **you own** (create a throwaway repo with the fixture code in it). Confirm the PR opens correctly and the body renders. Only then point it at third-party repos.

**Acceptance criteria:** all 8 pass, plus one successful real PR on your own throwaway repo.

**Commit:** `git commit -am "Part 6: PR emitter"`

---

# PART 7 — The Scanner (target discovery + dashboard data)

### Goal
Find candidate repos and produce the JSON that feeds your public dashboard.

### Instructions for the agent

Create `deprecationbot/scanner.py`.

**`search_github(query, max_results) -> list[RepoCandidate]`** — use `gh search code` and `gh search repos` via subprocess. Queries to run:
- `"client.beta.threads" language:python`
- `"beta.assistants.create" language:python`
- `"OpenAI-Beta: assistants=v2"`

`RepoCandidate`: `full_name`, `stars`, `last_push`, `url`, `match_count`.

**`rank_candidates(candidates) -> list[RepoCandidate]`** — sort by merge likelihood:
- stars between 10 and 5000 (too small = abandoned, too large = slow/bureaucratic)
- pushed within last 90 days
- has an existing merged PR from an outside contributor (bonus, via `gh pr list --state merged --limit 5`)

**`write_dashboard_data(candidates, prs_opened, out="docs/data.json")`** — emit:
```json
{
  "generated_at": "2026-07-26T14:00:00Z",
  "sunset_date": "2026-08-26",
  "repos_affected": 152,
  "total_stars_affected": 48210,
  "prs_opened": 20,
  "prs_merged": 4,
  "top_repos": [{"name": "...", "stars": 1200, "url": "..."}]
}
```

**Rate-limit awareness:** `gh` search is capped. Sleep between calls, handle 403s gracefully, cache results to `work/candidates.json` so you don't re-query.

### ✅ TEST PART 7

```python
# tests/test_scanner.py
from unittest.mock import patch, MagicMock
from deprecationbot.scanner import rank_candidates, write_dashboard_data, RepoCandidate
import json


def _c(name, stars, days_ago):
    from datetime import datetime, timedelta
    return RepoCandidate(
        full_name=name, stars=stars,
        last_push=(datetime.utcnow() - timedelta(days=days_ago)).isoformat(),
        url=f"https://github.com/{name}", match_count=3,
    )


def test_ranking_prefers_active_midsize():
    cands = [_c("a/huge", 90000, 5), _c("b/good", 800, 10), _c("c/dead", 50, 900)]
    ranked = rank_candidates(cands)
    assert ranked[0].full_name == "b/good"


def test_dead_repos_filtered():
    ranked = rank_candidates([_c("c/dead", 50, 900)])
    assert len(ranked) == 0


def test_dashboard_json_shape(tmp_path):
    out = tmp_path / "data.json"
    write_dashboard_data([_c("b/good", 800, 10)], prs_opened=5, out=str(out))
    d = json.loads(out.read_text())
    assert "sunset_date" in d and "repos_affected" in d
    assert d["prs_opened"] == 5
```

```bash
pytest tests/test_scanner.py -v
```

**Acceptance criteria:** 3 tests pass, and a real `gh search code "client.beta.threads" language:python --limit 20` returns actual repos.

**Commit:** `git commit -am "Part 7: scanner"`

---

# PART 8 — CLI Wiring

### Goal
One coherent command-line interface tying it all together.

### Instructions for the agent

Create `deprecationbot/cli.py` using `click`. Commands:

```
deprecationbot scan <path>
    Detect + bind + group. Print a rich table of units found. No changes made.

deprecationbot migrate <path> [--write] [--recipe PATH]
    Full pipeline: detect → group → transform → verify.
    Default is DRY RUN (prints unified diff). --write applies changes.
    Exits non-zero if verification fails.

deprecationbot verify <old_file> <new_file>
    Standalone invariant comparison. Prints the report.

deprecationbot search [--limit N] [--out FILE]
    Find candidate repos. Writes ranked JSON.

deprecationbot pr <owner/repo> [--yes]
    Fork, migrate, verify, open PR. Refuses on any safety-rail trip.
    Prompts for confirmation unless --yes.
```

Global flags: `--verbose`, `--json` (machine-readable output).

**Exit codes:** `0` success, `1` verification failed, `2` safety rail tripped, `3` nothing detected.

### ✅ TEST PART 8 — Full integration

```bash
# 1. Scan the fixture
python -m deprecationbot.cli scan tests/fixtures/simple_assistant.py
# expect: 1 unit, 5 detections

# 2. Scan the decoy — must find nothing
python -m deprecationbot.cli scan tests/fixtures/decoy_client.py
# expect: 0 units, exit code 3

# 3. Dry-run migration
python -m deprecationbot.cli migrate tests/fixtures/simple_assistant.py
# expect: readable diff, no files changed

# 4. Confirm nothing was written
git diff --exit-code tests/fixtures/
# expect: exit 0 (clean)

# 5. Full suite
pytest -v

# 6. Real search
python -m deprecationbot.cli search --limit 20 --out work/candidates.json
```

**Acceptance criteria:** all six behave as described, full pytest suite green.

**Commit:** `git commit -am "Part 8: CLI"`

---

# FINAL CHECKLIST BEFORE OPENING ANY REAL PR

Do not skip this. One bad PR wave is unrecoverable.

- [ ] `test_decoy_produces_zero_confirmed_detections` passes
- [ ] Verifier catches all three semantic-change tests
- [ ] You have personally read a generated diff and judged it correct against OpenAI's official migration guide
- [ ] You have successfully opened one PR on a throwaway repo you own
- [ ] `PRBudget` capped at ≤20 total with ≥5 min spacing
- [ ] `check_contributing` is wired in and blocking
- [ ] PR body honestly reports verified vs unverified field counts
- [ ] PR body links to your repo so maintainers can inspect the tool
- [ ] You are targeting repos with 10–5000 stars, pushed within 90 days

---

# HONEST SCOPE NOTES

**In scope for this build:** Python only, the Assistants→Responses migration, Tier 0 + Tier 1 verification, single-repo operation.

**Deliberately out of scope (this is your "what we'd build next" story):**
- TypeScript/JavaScript support
- Tier 2 wire-level differential replay (inject a fake `httpx` transport, capture and diff actual request payloads). This is the strongest form of verification and roughly a week of work on its own.
- The Watcher agent (auto-ingesting deprecation announcements from changelogs and OpenAPI diffs)
- Cross-repo dependency index
- Anthropic / Google / Azure recipes

**Known limitations to state plainly in your README and PR bodies:**
- Static verification cannot check values computed at runtime
- Units spanning multiple files are detected but migration across file boundaries is limited
- Streaming, file_search, and tool-output-submission flows are deferred to human review by design

Understating what the tool does is a feature. Maintainers merge PRs from tools that are honest about their limits.
