# DeprecationBot — Release Candidate 1 Review

> 2026-07-27 · Final review before YC freeze

---

## Task 1–3: Output Audit — Findings and Fixes

### ✅ Good — No changes needed

| Surface | Verdict |
|---|---|
| `scan` detection table | Clear, scannable, status column builds trust |
| `scan` next-step hint | Good UX flow: scan → migrate |
| `migrate` diff output | The most impressive part. Visual proof |
| `migrate` verification lines | "Model preserved" etc. Evidence-rich |
| `migrate` summary block | "No files were modified" — reinforces safety |
| Decoy rejection ("No OpenAI Assistants API usage detected") | Clear, accurate |
| Exit codes (0/1/2/3) | Predictable, documented |

### ⚠️ Fixed — LLM commentary leaking into diff

**Found:** The raw LLM response included preamble text ("The rewritten code is:", commentary lines) before the code block. The old `_strip_markdown_fences` only matched leading fences — text before the fence was preserved and appeared as `+` lines in the diff.

**Fix:** `_strip_markdown_fences` now searches for the first ` ```python ` (or ` ``` `) marker and drops everything before it. Tested: 50/50 pass.

**File:** `deprecationbot/transformer.py`

### ⚠️ Deferred — Help text uses implementation language

`migrate --help` shows "detect → group → transform → verify". This is accurate but developer-centric. For YC demo, a maintainer reading the help should instantly understand what the command does.

**Recommendation (post-freeze):** Change to "Migrate OpenAI Assistants API calls to the Responses API. Dry-run by default."

**Risk:** Low. Only appears in --help output, not during normal use. Not blocking YC demo.

### ⚠️ Deferred — CLI invocation shows `python -m deprecationbot.cli`

The entry point `deprecationbot.cli:main` is configured in pyproject.toml but the console_scripts entry point may not work on all systems. The `--help` output shows the Python module path rather than the command name.

**Recommendation (post-freeze):** Verify `pip install -e .` registers the `deprecationbot` command correctly.

**Risk:** Low for YC — demo uses `python -m deprecationbot.cli` which always works.

---

## Task 4: Friction Audit

| Friction Point | Severity | Fix |
|---|---|---|
| `prepare_review.py` requires `--repo`, `--url`, `--target` as separate args when the repo URL implies both | Medium | Accept `--repo owner/name` and derive URL as `https://github.com/<repo>` |
| `scan` shows "Confirmed: 5 | Rejected: 0 | Unresolved: 0" — the rejected/unresolved columns are noise for most users | Low | Hide zero counts: "5 calls found." if rejected=0 and unresolved=0 |
| `migrate` without `--write` shows diff then "No files were modified" — but the diff was already shown | None — this is correct UX. Reinforces safety |

**Recommended fix for highest-impact friction:** The `prepare_review.py` argument overload. Currently requires 3 arguments when 2 would suffice. This is the final step in the demo pipeline and should feel effortless.

---

## Task 5: Terminal Aesthetics

The current output has good visual hierarchy:
- Detection table → next-step hint (scan)
- "Migrating..." → diff → verification lines → summary (migrate)
- Blank lines between sections

The one issue: the diff output can be long and the verification summary appears far below it. Users may miss the "5/5 checks passed" if the diff is large.

**Recommendation (post-freeze):** Add a "Verification: 5/5 checks passed" line *above* the diff, so the trust signal appears before the details.

---

## Task 6: Verification Trust

Current output:
```
  ✅  Model preserved
  ✅  Instructions preserved
  ✅  Tools preserved
  ✅  Message content preserved
  ✅  All values statically verifiable
  (5/5 checks passed)
```

This is good. A skeptical engineer would ask: "What were the actual values?" The evidence is implicit in the ✅ marks.

**Recommendation (post-freeze):** Add the actual values in the failed-check detail lines only. For passed checks, the ✅ conveys trust without clutter.

---

## Task 7: Failure Paths

| Failure | What happened? | Why? | Was anything modified? | Can I retry? | What next? |
|---|---|---|---|---|---|
| Auth failure | Clear: "Authentication failed (401)" | Key invalid/expired | No | Fix key, retry | Check platform.deepseek.com |
| LLM returns garbage | "Syntax error in LLM output" | Model fragment | No | Retry (model nondeterministic) | Run again |
| Verification fails | "Verification found differences" | Chained: diff shown | No | Review diff, retry if acceptable | Human judgment |
| File too large | "Deferred — file too large (N lines)" | Benchmarked limit | No | No — manual migration needed | Listed in PR body for manual review |
| File not found | Click handles this | File doesn't exist | No | Fix path | Standard CLI error |

All failure paths are clear, actionable, and never modify files. This is product-grade.

---

## Task 8: Emotional Arc

After `deprecationbot migrate main.py`:

1. **Curiosity** — "Migrating..." → what will it do?
2. **Visual proof** — Unified diff shows exact changes
3. **Trust building** — Five ✅ marks confirming semantics preserved
4. **Relief** — "No files were modified" — the dry-run is truly safe
5. **Direction** — Clear next step: `--write` to apply, then `prepare_review.py`

This arc is correct. The sequence generates a moment of "This tool is serious about safety."

---

## Task 9: Philosophy Check

Every output reinforces "We refuse unsafe work":

- Files > 250 lines → deferred, never silently truncated
- Verification fails → changes not applied, diff shown for human review
- Dry-run by default → nothing modified without explicit `--write`
- Human review required → `prepare_review.py` generates bundle for review before PR
- Bot restrictions respected → CONTRIBUTING.md checked before PR
- Rate limited → PRBudget prevents spam

No output contradicts this philosophy. The tool consistently demonstrates judgment.

---

## Task 10: Screenshot Ranking

| Screen | Rating | Why |
|---|---|---|
| `scan` detection table | Excellent | Instantly communicates value. 5 calls found. Clear next step |
| `migrate` diff | Excellent | The most impressive visual. Shows real code transformation |
| `migrate` verification lines | Excellent | Five ✅ marks. Trust moment |
| `migrate` summary | Good | "No files were modified" is the key safety message |
| `scan` (clean file) | Good | "No OpenAI Assistants API usage detected" — honest |
| `scan` (decoy) | Good | Correctly rejects false positive. Proves binder works |
| `--help` | Average | Implementation language in descriptions. Table truncated |
| `verify --help` | Average | Minimal. Could explain what invariants are checked |

---

## Task 11: Release Readiness

### GREEN — Ship RC1

**Rationale:** The product works. Safety rails are wired. 50/50 tests pass. User-facing output is evidence-rich, safe, and predictable. The LLM commentary leak was the last known defect and has been fixed.

**Remaining issues (all post-freeze):**
- Help text polish (10 minutes)
- `prepare_review.py` URL inference (15 minutes)
- Verification summary above diff (5 minutes)

None are blocking for YC. The current product is trustworthy, safe, and demo-ready.

### Final Recommendation: **SHIP RC1**

The tool demonstrates exceptional engineering judgment. It refuses unsafe work. It shows evidence. It never pretends confidence. A YC partner watching a 90-second demo will conclude: "This founder has exceptional engineering judgment."