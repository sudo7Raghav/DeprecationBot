# DeprecationBot — Automated OpenAI Assistants API → Responses API Migration

**Status:** Beta — ready for real-world testing on repos ≤ 250 lines per file.

DeprecationBot scans Python repositories for code calling OpenAI's deprecated Assistants API (`client.beta.assistants.*`, `client.beta.threads.*`), rewrites it to use the modern Responses API, verifies semantic equivalence, and opens a tested pull request.

---

## Quick Start

```bash
# 1. Install
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 2. Configure
cp .env.example .env
# Edit .env: add your DeepSeek API key
# DEEPSEEK_API_KEY=sk-...

# 3. Scan a file
deprecationbot scan path/to/file.py

# 4. Dry-run migration (no changes)
deprecationbot migrate path/to/file.py

# 5. Full PR pipeline (on a repo you own)
deprecationbot pr your-username/test-repo --yes
```

---

## How It Works

```
                                 ┌─────────────────────────────────────────────┐
                                 │                                             │
   1. DETECT  ─── libcst parses .py files, finds all calls to                 │
                 beta.assistants.* / beta.threads.*                           │
                                 │                                             │
   2. BIND    ─── confirms the root variable (e.g. `client`) is actually      │
                 an OpenAI() instance using ScopeProvider                     │
                                 │                                             │
   3. GRAPH   ─── groups related calls by variable-flow edges into            │
                 MigrationUnits (5 calls → 1 responses.create())              │
                                 │                                             │
   4. DEFER   ─── files > 250 lines → deferred (benchmarked LLM limit)        │
                                 │                                             │
   5. TRANSFORM ── sends complete file + recipe to DeepSeek LLM               │
                   (deepseek-v4-pro, anthropic-compatible API)                │
                                 │                                             │
   6. VERIFY  ─── extracts and compares 5 invariants:                         │
                 model, instructions, tools, content, non-literal fields      │
                                 │                                             │
   7. SYNTAX  ─── Tier 0 check: cst.parse_module() + compile()                │
                                 │                                             │
   8. COMMIT  ─── writes only affected files, git add -- <explicit paths>     │
                                 │                                             │
   9. PR      ─── gh pr create with verification report in body               │
                                 │                                             │
                                 └─────────────────────────────────────────────┘
```

---

## CLI Commands

| Command | Description |
|---|---|
| `deprecationbot scan <path>` | Detect, bind, group. Print rich tables. No changes. |
| `deprecationbot migrate <path> [--write]` | Full pipeline. Default dry-run. |
| `deprecationbot verify <old> <new>` | Standalone invariant comparison. |
| `deprecationbot search [--limit N]` | GitHub code search for affected repos. |
| `deprecationbot pr <owner/repo> [--yes]` | Fork → migrate → verify → PR. |

---

## Safety System

### Evidenced-Based File Size Limit

Benchmark data (`bench/truncation_bench.py`, 2026-07-25):

| File Size | DeepSeek v4-pro Behavior |
|---|---|
| ~100 lines | Clean — `end_turn`, valid Python |
| ~200 lines | Clean — `end_turn`, valid Python |
| ~300 lines | **Output begins truncating** — `finish_reason=max_tokens` |
| ~300 lines | **Structural integrity begins failing** — definitions go missing |

**Safety guard:** Files exceeding **250 lines** are automatically deferred with reason:
```
file_exceeds_safe_size_for_whole_file_transform
```

Deferred files are:
- **Never modified** — no partial output reaches disk
- **Never fail the migration** — they're listed in the PR body for manual review
- **Clearly explained** — CLI output and PR body state why

This is an intentional safety feature. We ship a trustworthy tool, not one that attempts unsafe transformations on files too large for the LLM to handle.

### PR Safety Rails

| Gate | What It Prevents |
|---|---|
| PRBudget (max 20, 5-min spacing) | GitHub spam detection |
| CONTRIBUTING.md check | PRs to repos that forbid bots |
| LLM syntax validation | Broken/fragmented LLM output |
| Invariant verification (5 checks) | Semantic changes (model, instructions, tools, content) |
| Final syntax validation | Broken Python after transformation |
| Diff preview before commit | User committing unseen changes |
| File size limit (250 lines) | LLM truncation on large files |

---

## Architecture

| Module | Lines | Purpose |
|---|---|---|
| `detector.py` | 157 | libcst-based API call detection |
| `binder.py` | 181 | ScopeProvider client binding |
| `grapher.py` | 252 | Variable-flow graph → MigrationUnits |
| `transformer.py` | 257 | LLM prompt + DeepSeek API + size guard |
| `verifier.py` | 389 | Tier 0 syntax + Tier 1 invariant extraction |
| `pr.py` | 330 | gh CLI fork/branch/commit/PR + PRBudget |
| `scanner.py` | 188 | GitHub code search + ranking |
| `cli.py` | 568 | click CLI (5 commands) |

Full architecture documentation: [`ARCHITECTURE.md`](ARCHITECTURE.md)

---

## Testing

**46/46 tests passing** (40 unit + 6 integration pipeline tests).

All LLM and GitHub interactions are mocked in tests.

---

## Design Decisions

1. **libcst over stdlib ast** — preserves comments and formatting for minimal diffs
2. **Whole-file generation over statement splicing** — LLM sees complete context; 250-line safety limit prevents truncation
3. **Static verification over runtime testing** — never calls OpenAI API
4. **Variable-flow graph over same-file grouping** — correctly separates independent migration chains
5. **Deferred migrations for unsafe patterns** — streaming, file_search, tool output submission get human review
6. **Inline config (no Prompt objects)** — OpenAI's Prompts are dashboard-only AND deprecated

---

## Known Limitations

- Python only (no TypeScript/JavaScript)
- Single-file focus (cross-file units detected but not transformed together)
- Whole-file approach requires ≤ 250 lines per file
- Static verification cannot check runtime values
- Streaming, file_search, and tool output submission are deferred

---

## License

MIT