# DeprecationBot — Architecture Handoff Document

> For: Senior engineer performing architecture review  
> Date: 2026-07-24  
> Lines of code: 3,016 (excluding tests: 2,308 implementation + 708 test)  

---

## 1. Repository Structure

```
deprecationbot/                       # Project root (3,016 total LOC)
├── pyproject.toml                    # PEP 621 packaging, deps, entry point
├── .env.example                      # Template for DEEPSEEK_API_KEY
├── .gitignore                        # Excludes .env, .venv, __pycache__, work/
├── ARCHITECTURE.md                   # ← this document
├── SPEC.md                           # Original build specification
│
├── recipes/
│   └── assistants_to_responses.yaml  # Migration mapping (verified against live docs)
│
├── deprecationbot/                   # Source package (2,308 LOC)
│   ├── __init__.py                   # Empty
│   ├── detector.py                   # Part 1 — libcst-based API call detection
│   ├── binder.py                     # Part 2 — client variable resolution
│   ├── grapher.py                    # Part 3 — variable-flow graph → MigrationUnits
│   ├── transformer.py                # Part 4 — LLM-powered code transformation
│   ├── verifier.py                   # Part 5 — semantic invariant verification
│   ├── pr.py                         # Part 6 — GitHub fork/branch/commit/PR
│   ├── scanner.py                    # Part 7 — GitHub code search + ranking
│   └── cli.py                        # Part 8 — click CLI (5 commands)
│
└── tests/                            # Test suite (708 LOC)
    ├── fixtures/
    │   ├── simple_assistant.py       # Ground truth: 5 deprecated API calls
    │   ├── decoy_client.py           # False-positive test (NOT an OpenAI client)
    │   └── no_match.py               # Clean file (zero detections)
    ├── test_detector.py              # 6 tests
    ├── test_binder.py                # 5 tests (decoy test is critical)
    ├── test_grapher.py               # 4 tests
    ├── test_transformer.py           # 5 tests (all mocked)
    ├── test_verifier.py              # 7 tests
    ├── test_pr.py                    # 8 tests (all mocked)
    ├── test_scanner.py               # 3 tests
    └── test_pipeline.py              # 6 end-to-end pipeline tests
```

### File Responsibilities

| File | Responsibility |
|---|---|
| `detector.py` | Parse Python files with libcst; find calls matching `beta.assistants.*` or `beta.threads.*`; return line-level `Detection` records |
| `binder.py` | Resolve leftmost identifiers (e.g., `client` in `client.beta.threads.create()`) to their assignments; confirm they are actually `OpenAI()`/`AsyncOpenAI()` instances |
| `grapher.py` | Build a variable-flow adjacency graph connecting detections that produce/consume the same variables; extract connected components as `MigrationUnit` objects |
| `transformer.py` | Construct an LLM prompt with the recipe + original source; send to DeepSeek via Anthropic-compatible API; return rewritten code |
| `verifier.py` | Extract semantic invariants (model, instructions, tools, content) from both old and new code; compare; produce `VerificationReport` |
| `pr.py` | Shell out to `gh` CLI for fork/clone/branch/commit/PR; includes `PRBudget` rate limiter and `check_contributing()` safety rail |
| `scanner.py` | Run `gh search code` queries; rank results by star count and recency; write dashboard JSON |
| `cli.py` | Five click commands: `scan`, `migrate`, `verify`, `search`, `pr`; wires all modules together |

---

## 2. End-to-End Pipeline

```
                    ┌──────────────┐
                    │   scan / pr  │  User invokes CLI command
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │   DETECT     │  detector.py
                    │              │
                    │  Input:  .py file(s)
                    │  Output: list[Detection]
                    │              │
                    │  libcst CSTVisitor walks AST
                    │  flatten_attribute() extracts dotted path
                    │  Matches beta.assistants.*, beta.threads.*
                    │  Records file/line/column/surface
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │    BIND      │  binder.py
                    │              │
                    │  Input:  detections + parsed module
                    │  Output: (confirmed, rejected, unresolved)
                    │              │
                    │  ScopeProvider finds variable assignments
                    │  Matches OpenAI() / openai.OpenAI() / AsyncOpenAI()
                    │  Rejects variables bound to non-OpenAI objects
                    │  Fills "unresolved" for unanalyzable names
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │    GRAPH     │  grapher.py
                    │              │
                    │  Input:  confirmed detections + source code
                    │  Output: list[MigrationUnit]
                    │              │
                    │  Per detection: find bound variable (producer)
                    │                  find consumed variables (consumers)
                    │  Edge if A.produces in B.consumes
                    │  DFS connected components → MigrationUnits
                    │  Marks is_complete if has creation + run
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │  TRANSFORM   │  transformer.py
                    │              │
                    │  Input:  MigrationUnit + source + recipe
                    │  Output: TransformResult (ok/deferred/error)
                    │              │
                    │  1. build_prompt(unit, source, recipe)
                    │  2. Send to DeepSeek (Anthropic-compatible API)
                    │     model: deepseek-v4-pro
                    │     max_tokens: 4000, temperature: 0
                    │  3. Parse response (TextBlock extraction)
                    │  4. Strip markdown fences defensively
                    │  5. Check for DEFER: prefix
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │ GATE 5: LLM  │  check_syntax(result.new_source)
                    │   SYNTAX     │  Reject if not valid Python
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │   VERIFY     │  verifier.py
                    │              │
                    │  Input:  old source + new source
                    │  Output: VerificationReport
                    │              │
                    │  extract_invariants(old) + extract_invariants(new)
                    │  compare_invariants() → 5 checks
                    │  Aggregate across units via aggregate_reports()
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │ GATE 1:      │  check_syntax(final_source)
                    │  FINAL SYNTAX│  Reject if not valid Python
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │ GATE 2:      │  unified_diff(original, new)
                    │  DIFF PREVIEW│  Printed to console before commit
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │   COMMIT     │  pr.py
                    │              │
                    │  Write files to disk
                    │  git add (explicit paths only)
                    │  git commit
                    └──────┬───────┘
                           ▼
                    ┌──────────────┐
                    │     PR       │  pr.py
                    │              │
                    │  git push origin <branch>
                    │  gh pr create
                    │  PRBudget.record()
                    │  Return PR URL
                    └──────────────┘
```

### Safety Gates (Sequential)

| Order | Gate | Location | What It Checks | Exit Code on Failure |
|---|---|---|---|---|
| 1 | PRBudget | `cli.py:356` | ≤20 total PRs, ≥5 min spacing | 2 (SAFETY_TRIP) |
| 2 | User confirmation | `cli.py:363` | Interactive prompt (skip with --yes) | 0 (clean abort) |
| 3 | CONTRIBUTING.md | `cli.py:382` | Bot restriction phrases | 2 (SAFETY_TRIP) |
| 4 | Gate 5: LLM syntax | `cli.py:454` | `check_syntax(result.new_source)` — rejects broken LLM output | 1 (VERIFY_FAILED) |
| 5 | Verification | `cli.py:474` | Invariant comparison (model, instructions, tools, content) | 1 (VERIFY_FAILED) |
| 6 | Gate 1: Final syntax | `cli.py:478` | `check_syntax(final_source)` — rejects broken spliced output | 1 (VERIFY_FAILED) |
| 7 | Gate 3: No counterfeit PASSED | `cli.py:495` | `any_unit_verified` must be True | 1 (VERIFY_FAILED) |
| 8 | Gate 4: Aggregate reports | `cli.py:508` | All unit reports combined; any fail → overall fail | 1 (VERIFY_FAILED) |
| 9 | Gate 2: Diff preview | `cli.py:511` | `unified_diff()` shown to user before commit | (informational only) |

---

## 3. Core Architecture

### 3.1 Detector (`detector.py` — 157 LOC)

**Purpose:** Find every call to `client.beta.assistants.*` or `client.beta.threads.*` in Python source.

**Key types:**
```python
@dataclass
class Detection:
    file_path: str        # Path to the Python file
    line: int             # 1-based line number
    column: int           # 1-based column
    dotted_path: str      # "client.beta.threads.create"
    root_name: str        # "client" (leftmost identifier)
    method: str           # "create" (final attribute)
    surface: str          # "assistants" | "threads" | "messages" | "runs" | "unknown"
```

**Key functions:**
- `flatten_attribute(node) → str | None` — walks nested `Attribute`/`Name` nodes to produce dotted string
- `AssistantsDetector(cst.CSTVisitor)` — visitor using `PositionProvider` metadata
- `detect_file(path) → list[Detection]` — parse, visit, return detections
- `detect_repo(root) → list[Detection]` — walk `*.py` files, skip `.venv`/`__pycache__`/`.git`

**Matching strategy:** Substring match on `beta.assistants.` or `beta.threads.` within the dotted path. `flatten_attribute` returns `None` for chains containing subscripts or calls (e.g., `get_client().beta.threads.create()` is silently skipped).

### 3.2 Binder (`binder.py` — 181 LOC)

**Purpose:** Confirm the root variable (e.g., `client`) is actually an OpenAI client instance.

**Key functions:**
- `find_openai_clients(module, wrapper) → set[str]` — visitor using `ScopeProvider` to find variable names bound to `OpenAI()`/`AsyncOpenAI()`
- `filter_detections(detections, client_names) → (confirmed, rejected, unresolved)` — splits detections into three buckets

**Detection forms:**
- `client = OpenAI()` — direct constructor
- `client = openai.OpenAI()` — qualified import
- `client = OpenAI(api_key=...)` — with kwargs
- `self.client = OpenAI()` — class attribute
- `import openai` → `openai.beta.threads.*` — module-level usage

**Why this exists:** Without binding, `tests/fixtures/decoy_client.py` (a FakeSDK with a `client` variable) would produce false-positive detections. Binding confirms the root variable is an actual OpenAI client before proceeding.

### 3.3 Graph Builder (`grapher.py` — 252 LOC)

**Purpose:** Group related API calls into `MigrationUnit` objects. Five calls (assistant.create, thread.create, message.create, run.create_and_poll, message.list) all collapse into one `responses.create()` call. You cannot transform them individually.

**Key type:**
```python
@dataclass
class MigrationUnit:
    detections: list[Detection]
    file_paths: set[str]
    assistant_var: str | None    # e.g., "assistant"
    thread_var: str | None       # e.g., "thread"
    run_var: str | None          # e.g., "run"
    is_complete: bool            # has creation call + run call
    crosses_files: bool          # spans multiple files
```

**Algorithm:**
1. For each detection, find the variable it binds (if assigned: `assistant = client.beta.assistants.create(...)`)
2. For each detection, find the variables it consumes (via `thread_id=`, `assistant_id=`, `run_id=` kwargs)
3. Build adjacency graph: edge between A and B if A produces a variable B consumes
4. DFS connected components → one `MigrationUnit` per component
5. Mark `is_complete` if component has both a creation call (assistant or thread) and a run call

**Key design decision:** No same-file edge. Only variable-flow edges. This correctly separates two independent chains (`a1→t1→r1` vs `a2→t2→r2`) in the same file. All detections in `simple_assistant.py` connect through the `thread` variable.

### 3.4 Transformer (`transformer.py` — 243 LOC)

**Purpose:** Rewrite `MigrationUnit` code from Assistants API to Responses API via LLM.

**Flow:**
1. `load_recipe(path)` — parse YAML recipe, validate required keys
2. `build_prompt(unit, source, recipe)` — construct prompt with recipe + full source code
3. `_get_deepseek_client()` — create Anthropic client pointed at `https://api.deepseek.com/anthropic` with `DEEPSEEK_API_KEY`
4. `transform_unit(unit, source, recipe, client)` — send prompt to `deepseek-v4-pro`, parse response
5. `apply_transform(src, unit, new_code)` — returns `new_code` directly (whole-file approach)

**LLM configuration:**
```python
anthropic.Anthropic(
    api_key=os.environ["DEEPSEEK_API_KEY"],
    base_url="https://api.deepseek.com/anthropic",
)
# model: "deepseek-v4-pro"
# max_tokens: 4000
# temperature: 0
```

**Response parsing:** DeepSeek returns mixed `TextBlock` + `ThinkingBlock` objects. Code filters for blocks with `.text` attribute, concatenates them, strips markdown fences, checks for `DEFER:` prefix.

### 3.5 Verifier (`verifier.py` — 389 LOC)

**Purpose:** Prove the rewrite preserves semantics by extracting and comparing invariants.

**Tier 0 — Syntax validity:** `check_syntax(source)` attempts both `cst.parse_module()` and `compile()`.

**Tier 1 — Invariant extraction:** `extract_invariants(source)` walks all `Call` nodes and collects:
- `model_strings: set[str]` — values passed to `model=`
- `instruction_strings: set[str]` — values passed to `instructions=` or `system=`
- `tool_schemas: list[str]` — dict literals in `tools=`, normalized as sorted JSON
- `message_contents: list[str]` — values passed to `content=`
- `non_literal_fields: set[str]` — fields whose value is a variable/f-string

**Comparison:** `compare_invariants(old, new)` produces a `VerificationReport` with per-check pass/fail. All five checks must pass for the report to pass.

**Aggregation:** `aggregate_reports(reports)` combines multiple `VerificationReport` objects. Overall passes only if every unit's report passes. Checks are prefixed with `unit_N:` labels.

### 3.6 CLI (`cli.py` — 568 LOC)

**Five commands:**

| Command | Signature | Description |
|---|---|---|
| `scan` | `scan <path>` | Detect + bind + group. Print rich tables. No changes. |
| `migrate` | `migrate <path> [--write] [--recipe]` | Full pipeline. Default dry-run, --write applies. |
| `verify` | `verify <old_file> <new_file>` | Standalone invariant comparison. |
| `search` | `search [--limit N] [--out FILE]` | GitHub code search → ranked JSON. |
| `pr` | `pr <owner/repo> [--yes] [--recipe]` | Fork → migrate → verify → PR. Safety gates enforced. |

**Global flags:** `--verbose`, `--json` (machine-readable output).

**Exit codes:** 0=success, 1=verification failed, 2=safety rail tripped, 3=nothing detected.

### 3.7 PR System (`pr.py` — 330 LOC)

**Operations:** All via `subprocess.run(["gh", ...])` — no GitHub SDK dependency.

- `fork_and_clone(repo, workdir)` — `gh repo fork --clone --remote`
- `create_branch(repo_dir, name)` — `git checkout -b deprecationbot/assistants-migration`
- `commit_changes(repo_dir, message, files)` — `git add -- <files>` (explicit paths, never blanket add)
- `open_pr(repo, repo_dir, branch, title, body_path)` — `git push origin`, then `gh pr create`
- `check_contributing(repo_dir)` — scans CONTRIBUTING.md for bot restriction phrases

**PRBudget rate limiter:** Persisted to `.deprecationbot_budget.json`. Max 20 total PRs, min 300 seconds (5 minutes) between PRs. Both defaults, both configurable.

**PR body:** Generated by `build_pr_body()` — includes what changed, verification report, deferred units list, OpenAI deprecation quote, DeprecationBot attribution.

---

## 4. Current Transformer Design

### 4.1 Prompt Construction

`build_prompt()` takes the `MigrationUnit`, the full source code, and the loaded recipe. It produces a prompt with four sections:

1. **CRITICAL RULES** — 5 rules including "return ONLY the rewritten code, no markdown fences, no explanation"
2. **MIGRATION RECIPE** — the entire `assistants_to_responses.yaml` in YAML
3. **DETECTED API CALLS** — list of `dotted_path (line N)` for each detection in the unit
4. **ORIGINAL SOURCE CODE** — the complete file content in a code block

The prompt explicitly says: "return ONLY the complete file, no fences, no explanation."

### 4.2 LLM Interaction

The Anthropic client is configured with DeepSeek's Anthropic-compatible endpoint:

```python
client = anthropic.Anthropic(
    api_key=os.environ["DEEPSEEK_API_KEY"],
    base_url="https://api.deepseek.com/anthropic",
)
resp = client.messages.create(
    model="deepseek-v4-pro",
    max_tokens=4000,
    temperature=0,
    messages=[{"role": "user", "content": prompt}],
)
```

Response parsing handles DeepSeek's mixed content blocks:
```python
text_blocks = [
    block.text
    for block in resp.content
    if hasattr(block, "text")  # TextBlock has .text; ThinkingBlock does not
]
raw_output = "".join(text_blocks)
```

### 4.3 Whole-File Generation

The LLM is instructed to return the *complete* rewritten file. The `apply_transform()` function returns `new_code` directly — no statement-level splicing.

**Why splicing was removed:** The previous implementation had a 96-line `_StatementReplacer` CSTTransformer that only matched `SimpleStatementLine` nodes. It never activated for multi-line function calls (like `assistant = client.beta.assistants.create(\n    name=...\n)`), falling through to a fallback that prepended comment lines from the original source. Since the LLM already returned a complete file (docstring, imports, everything), this produced output with duplicate docstrings, imports, and `client = OpenAI()` lines.

The current `apply_transform()` is one line: `return new_code`.

### 4.4 Syntax Validation

`check_syntax(source)` is called twice during the PR pipeline:

1. **Gate 5** — on `result.new_source` (raw LLM output) before invariant extraction. Catches LLM fragments, markdown instead of code, truncated responses.
2. **Gate 1** — on `apply_transform(src, unit, result.new_source)` before writing to disk. Catches any corruption introduced during transformation.

`check_syntax` uses both `cst.parse_module()` and `compile(source, "<string>", "exec")`.

### 4.5 Verification

After the LLM response passes syntax validation, invariants are extracted from both the original source and the LLM output. `compare_invariants()` checks five dimensions:
- model strings (exact match)
- instruction strings (exact match)
- tool schemas (normalized JSON, sorted keys)
- message contents (order-preserving exact match)
- non-literal fields (failure if any are present)

The verifier treats non-literal fields (variables/f-strings instead of string literals) as a failure — it cannot statically verify them.

---

## 5. Verification System

### 5.1 Invariants

Five invariants are extracted via libcst's CSTVisitor walking all `Call` nodes:

| Invariant | Extraction | Comparison |
|---|---|---|
| `model_strings` | Every string literal passed to `model=` or `model_id=` | Set equality |
| `instruction_strings` | Every string literal passed to `instructions=` or `system=` | Set equality |
| `tool_schemas` | Every dict literal in a `tools=` list | Sorted JSON comparison |
| `message_contents` | Every string literal passed to `content=` | Ordered list equality |
| `non_literal_fields` | Every keyword argument whose value is a variable/f-string | Empty set expected |

### 5.2 Report Structure

```python
@dataclass
class Check:
    name: str       # "model_strings", "instruction_strings", etc.
    passed: bool
    detail: str     # Human-readable explanation

@dataclass
class VerificationReport:
    passed: bool            # True only if ALL checks pass
    checks: list[Check]
```

### 5.3 Aggregation

`aggregate_reports(reports)` handles multi-unit scenarios:

- Overall `passed = False` if any unit's report fails
- Empty reports list → `passed = False` with check "No units were verified"
- Checks are prefixed with `unit_N:` labels so the PR body shows per-unit results
- Used in Gate 4 of the PR pipeline

### 5.4 Failure Handling

- Any invariant mismatch → `passed = False` → PR pipeline aborts with exit code 1
- Non-literal fields → `passed = False` (the verifier never claims verification it cannot perform)
- `render_report(report)` produces a markdown table suitable for PR body inclusion

### 5.5 Deferred Units

The recipe YAML defines `defer_if` conditions:
- `streaming_used` — SSE event semantics changed
- `file_search_tool_used` — vector_store_ids wiring differs
- `submit_tool_outputs_used` — tool loop is now explicit
- `assistant_id_from_env_or_db` — config not statically visible
- `thread_id_persisted_externally` — old thread IDs need backfill

When the transformer encounters these patterns, it returns `DEFER: <reason>`. Deferred units are listed in the PR body under "Deferred (Requires Manual Review)" but do not block the PR.

When ALL units are deferred/errored, Gate 3 blocks the PR (`any_unit_verified` must be True).

---

## 6. Safety System

### Gate Summary

| # | Gate | File:Line | Type | Prevents |
|---|---|---|---|---|
| — | PRBudget | `cli.py:356` | Rate limit | GitHub spam detection flagging |
| — | User confirmation | `cli.py:363` | Interactive | Accidental PRs |
| — | CONTRIBUTING check | `cli.py:382` | Policy | PRs to repos that forbid bots |
| 5 | LLM syntax | `cli.py:454` | Correctness | Broken/fragmented LLM output reaching verification |
| — | Verification | `cli.py:474` | Correctness | Semantic changes (model, instructions, tools, content) |
| 1 | Final syntax | `cli.py:478` | Correctness | Broken Python after transformation |
| 3 | No counterfeit PASSED | `cli.py:495` | Honesty | Fabricated `VerificationReport(passed=True)` when nothing was verified |
| 4 | Aggregate reports | `cli.py:508` | Completeness | Silent overwrite of earlier units' verification failures |
| 2 | Diff preview | `cli.py:511` | Transparency | User committing changes they haven't seen |

### Hard Refusals (exit code 2)

- PR budget exhausted
- `check_contributing` matched a bot restriction
- `fork_and_clone` or `open_pr` raises RuntimeError

### Soft Refusals (exit code 1)

- Verification report `passed` is False
- Check syntax failed (Gate 1 or Gate 5)
- No unit reached verification (Gate 3)
- Aggregate report fails (Gate 4)

---

## 7. Testing

### Unit Tests (38 tests)

| File | Tests | What They Cover |
|---|---|---|
| `test_detector.py` | 6 | All 5 calls detected, line numbers, surface classification, clean files, malformed files, flatten_attribute |
| `test_binder.py` | 5 | Client binding, decoy rejection (CRITICAL), all confirmed, aliased imports |
| `test_grapher.py` | 4 | Single unit, variable identification, two independent units, incomplete flag |
| `test_transformer.py` | 5 | Recipe loading, prompt content, DEFER handling, markdown stripping, whole-file apply_transform |
| `test_verifier.py` | 7 | Syntax pass/fail, identical pass, model/instruction/tool changes caught, non-literal fields |
| `test_pr.py` | 8 | Contributing detection, body content, budget limits/delay/persistence, fork CLI args |
| `test_scanner.py` | 3 | Ranking preferences, dead repo filtering, dashboard JSON shape |

### Integration Tests (6 tests) — `test_pipeline.py`

| Test | What It Proves |
|---|---|
| `test_full_pipeline_succeeds` | Detect→Bind→Graph→Transform→Syntax→Verify→Syntax all connected correctly |
| `test_all_deferred_no_verification` | Gate 3: empty reports ≠ counterfeit PASSED |
| `test_aggregate_reports_fails_if_any_unit_fails` | Gate 4: multi-unit aggregation preserves failures |
| `test_syntax_error_in_llm_output_rejected` | Gate 5: broken LLM output caught before verification |
| `test_model_change_caught_by_verifier` | Verifier detects model string changes |
| `test_decoy_still_rejected` | Regression: decoy_client.py still blocked |

### Test Characteristics

- All LLM interactions mocked (no network calls in tests)
- All GitHub operations mocked (no real PRs opened)
- `tests/fixtures/simple_assistant.py` is ground truth — 5 calls, 1 unit
- `tests/fixtures/decoy_client.py` is the critical binder test — proves false positives are rejected
- Coverage: 44/44 passing

---

## 8. Known Limitations

### Current Limitations

1. **Python only** — no TypeScript/JavaScript support. The detector, binder, grapher, and verifier are all libcst-based (Python-specific).

2. **Single-file focus** — `build_units` accepts a `module_map` for multi-file support and `MigrationUnit.crosses_files` is tracked, but the transformer and PR pipeline process files one at a time. Cross-file migration units would need the transformer to see all files simultaneously.

3. **Whole-file rewrite required** — the LLM must return a complete file. If the LLM returns a fragment (despite the prompt), the tool writes only the fragment to disk. Gate 5 (syntax check) catches syntactically invalid fragments, but a valid-but-incomplete file (e.g., only the transformed statements without imports) would pass syntax and verification but produce a broken file.

4. **Message content comparison always fails for non-trivial migrations** — old API uses `content="..."` in `messages.create()`; new API uses `input=[{"role": "user", "content": "..."}]` in `responses.create()`. The string values may be identical but the structures differ, so the verifier's `message_contents` check usually fails.

5. **No runtime verification** — the verifier only performs static analysis. Values computed at runtime (function calls, database lookups, environment variables) are marked as `non_literal_fields` and cause verification failure.

6. **Streaming, file_search, and tool output submission are deferred** — these patterns are recognized by the `defer_if` conditions in the recipe and require human review.

### Intentional Tradeoffs

1. **libcst over stdlib ast** — libcst preserves comments and formatting. Stdlib ast destroys them, producing unreadable diffs that maintainers reject. The tradeoff is a heavier dependency and a larger API surface to learn.

2. **Whole-file generation over statement splicing** — the LLM sees the complete file context, which produces better rewrites (imports, docstrings, surrounding code all visible). The tradeoff: the LLM must not lose any content; Gate 5 catches syntactic failures but not semantic omissions.

3. **Static verification over runtime testing** — no API calls to OpenAI to verify behavior. The tradeoff: can't verify runtime-dependent values; marked as `non_literal_fields`.

4. **`gh` CLI over GitHub SDK** — no extra dependency, leverages existing `gh auth`. The tradeoff: subprocess error handling is coarser than SDK exception handling.

5. **Variable-flow graph over same-file grouping** — only explicit variable dependencies connect detections. The tradeoff: correctly separates independent chains but requires perfect variable tracking.

### Future Improvements

1. Tier 2 wire-level verification — inject a fake `httpx` transport to capture and diff actual API request payloads
2. TypeScript/JavaScript support
3. Cross-repo dependency index for assessing ecosystem-wide impact
4. The Watcher agent — auto-ingesting deprecation announcements from changelogs and OpenAPI diffs
5. Anthropic / Google / Azure migration recipes

---

## 9. Design Decisions

### 9.1 libcst for All Code Manipulation

**Alternatives considered:** stdlib `ast`, `astor`, `redbaron`, regex matching.

**Why libcst:** The stdlib `ast` module does not preserve comments, whitespace, or formatting. A tool that rewrites code must produce minimal diffs. libcst is a Concrete Syntax Tree library that preserves every token including comments and blank lines. It also provides metadata providers (`PositionProvider`, `ScopeProvider`) that the detector and binder depend on.

### 9.2 Whole-File Generation

**Alternatives considered:** Statement-level splicing via libcst CSTTransformer.

**Why whole-file:** The previous implementation had a CSTTransformer that tried to splice LLM output into the original file. It only handled `SimpleStatementLine` nodes — multi-line function calls (the most common pattern in OpenAI API usage) never matched. The fallback prepended comments from the original, producing duplicate content. The fix was to accept that the LLM was already told to return a complete file and simply pass it through.

**Current state:** `apply_transform()` returns `new_code` directly (1 line).

### 9.3 Semantic Verification Over Runtime Testing

**Alternatives considered:** Calling the real OpenAI API with both old and new code and comparing responses.

**Why static:** The tool's charter explicitly states it never makes network calls to OpenAI. Static verification is the only option. The verifier extracts all string literals in known keyword arguments and compares them. Non-literals (variables, f-strings) are marked as unverified rather than passed.

### 9.4 Migration Graph

**Alternatives considered:** Processing calls individually, or lumping all same-file detections together.

**Why variable-flow graph:** Five API calls (assistant.create, thread.create, message.create, run.create_and_poll, message.list) collapse into one `responses.create()` call. You cannot migrate them individually. The graph connects calls by variable dependencies — if `assistant` is produced by `assistants.create` and consumed by `runs.create(assistant_id=assistant.id)`, they belong together. Same-file grouping was considered but rejected because it incorrectly lumps independent chains.

### 9.5 Deferred Migrations

**Alternatives considered:** Attempting to handle all patterns, or silently skipping unrecognized patterns.

**Why deferred:** The spec mandates "Never silently skip a code pattern you do not recognize." Unrecognized patterns are recorded with a reason. The recipe YAML lists specific `defer_if` conditions. Deferred units appear in the PR body so maintainers can handle them manually.

### 9.6 PRBudget Rate Limiter

**Alternatives considered:** No rate limiting, or using GitHub's API rate limit as the only constraint.

**Why explicit:** GitHub flags accounts that open dozens of near-identical automated PRs as spam. The PRBudget caps total PRs at 20 and enforces a 5-minute minimum spacing. It persists state to a JSON file so it survives restarts. These are hard-coded defaults, not suggestions.

### 9.7 DeepSeek via Anthropic-Compatible API

**Alternatives considered:** OpenAI API, Anthropic API directly, local model.

**Why DeepSeek:** The user provided DeepSeek API credentials and specified the Anthropic-compatible endpoint format. The `anthropic` Python SDK is used with a custom `base_url`. The model is `deepseek-v4-pro`. DeepSeek's response includes `ThinkingBlock` objects (reasoning content) alongside `TextBlock` objects; the transformer filters for blocks with a `.text` attribute.

### 9.8 Inline Configuration (No Prompt Objects)

**Alternatives considered:** Creating Prompt objects as OpenAI's migration guide recommends.

**Why inline:** OpenAI's guide says convert each Assistant into a Prompt object. But prompts can only be created in the dashboard (no API), so that step is fundamentally unautomatable. Additionally, the same guide warns that reusable prompt objects are themselves deprecated as of 2026-06-03. Following OpenAI's advice would route users through a dying intermediate object. DeprecationBot inlines `model`/`instructions`/`tools` directly into `responses.create()` and skips prompt objects entirely.

---

## 10. Questions for Claude

These are architectural questions for the reviewer. Do not answer them here — they are provided for discussion.

1. **Whole-file generation vs. localized transformation** — OpenAI's migration guide shows a before/after where 5 API calls become 2. Is whole-file generation the correct approach for this class of migration, or would a hybrid approach (libcst to identify and replace specific statement ranges + LLM to rewrite only those ranges) be more robust?

2. **Verifier message_contents always fails** — Because the old API uses `content="..."` on `messages.create()` and the new API uses `input=[{"role": "user", "content": "..."}]` on `responses.create()`, the message_contents check nearly always fails for non-trivial migrations. Should this check be restructured to compare extracted content strings regardless of their structural position, or is the current behavior (fail → human review) correct?

3. **Single `apply_transform` vs. per-unit splicing** — Currently, `apply_transform` returns the entire LLM output. If a file has multiple `MigrationUnit` objects, each transformation overwrites the previous file content. Should `apply_transform` splice each unit's changes into the file incrementally, or should multiple units in one file be merged into a single LLM invocation?

4. **Static verification ceiling** — The verifier can never handle runtime-dependent values (`model=os.getenv("MODEL")`, `instructions=load_prompt()`). Is marking these as unverified + failing the report the right behavior, or should the tool defer the entire unit when non-literal fields are detected?

5. **Cross-file migration units** — The grapher tracks `crosses_files` but the transformer and PR pipeline don't use it. If a `MigrationUnit` spans two files (e.g., assistant created in `setup.py`, run triggered in `main.py`), should both files be transformed together in a single LLM invocation?

6. **PR body honesty** — The PR body states exactly how many fields were verified vs. unverified and lists deferred units. Is this enough disclosure for maintainers, or should PRs with any unverified or deferred units be blocked entirely (require human to run the tool interactively)?

7. **Recipe extensibility** — The recipe YAML format hardcodes OpenAI-specific mappings. If the tool expands to Anthropic/Google/Azure deprecations, should recipes be pluggable (discovered from a directory) or is the current single-recipe approach sufficient?

8. **Git workflow safety** — The tool writes transformed files directly to disk in the cloned repo. Should there be a backup step (copy original to `.deprecationbot_backup/`) before writing, or is the git history sufficient?