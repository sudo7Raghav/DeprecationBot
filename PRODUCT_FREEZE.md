# DeprecationBot — Product Freeze Assessment

> 2026-07-27 · YC Application · Engineer: Release-critical changes only.

---

## Section 7: Release Checklist (Must-Do)

All items are objective, measurable, and executable within 2 hours.

### 1. User-facing messages — rewrite implementation language → user language

**Current → Must become:**

| Current | Must become |
|---|---|
| `Processing unit 1/1` | `Migrating...` |
| `Migration unit(s)` | `migration(s)` (drop jargon) |
| `DEFERRED: file_exceeds_safe_size...` | `Skipped — file too large (N lines). Max 250 lines.` |
| `Verification FAILED — changes not applied` | `⚠️ Verification found differences. Changes not applied. Review the diff above before using --write.` |
| `ERROR:` (with stack trace feel) | `Failed —` (human, never stack-trace-like) |

**Implementation:** Edit ~15 string literals in `cli.py`.

---

### 2. Detection table — readable column widths

**Problem:** Rich table truncates long file paths and API call names with `…`.

**Fix:** In `_print_detections_table()`, set `min_width` on the File and API Call columns to show full paths. The table will be wider but actually readable.

File: `deprecationbot/cli.py`, `_print_detections_table()`

---

### 3. Scan output — add clear next step

**Current:** Scan shows table, then returns to prompt.

**Must become:** After the table, print:
```
Run `deprecationbot migrate <path>` for a dry-run preview.
```

---

### 4. Verification output — show evidence, not just PASS/FAIL

**Current:** Prints a Rich table with check names like "model_strings" and detail like "identical".

**Must become:** Human-readable lines:
```
✅  Model preserved        (gpt-4o)
✅  Instructions preserved  ("Be concise.")
✅  Tool schemas preserved  (1 tool)
✅  Message content preserved ("Solve 3x + 11 = 14")
✅  Syntax valid
```

Only show FAILED checks with details. Passed checks are a single line each.

File: `deprecationbot/verifier.py`, `render_report()`

---

### 5. Dry-run summary — show what happened

**Current:** After dry-run, shows "Dry run complete. Use --write to apply."

**Must become:**
```
── Migration complete ──
  File:    path/to/file.py
  Lines:   27 → 17
  Status:  ⚠️  Review needed — verification found differences in message ordering.
           Read the diff above. If it looks correct, run with --write.

  No files were modified.
```

---

### 6. Decoy scan — exit code 3 with clear message

**Current:** `No confirmed detections found.` with exit code 3.

**Must become:**
```
No OpenAI Assistants API usage detected in path/to/file.py
```
The word "confirmed" implies there might be unconfirmed ones — confusing. Also, the message should mention the file scanned.

---

### 7. Remove the "Migration Units" table from default scan output

**Problem:** Internal graph data structure exposed to user.

**Fix:** Move the Units table behind `--verbose`. Default scan shows only the Detection table + next-step hint.

---

### 8. Deferred output — tell the user what happens next

**Current:** `DEFERRED: file_exceeds_safe_size_for_whole_file_transform (file has 260 lines; safe limit is 250 lines. See bench/truncation_bench.py for evidence.)`

**Must become:**
```
⚠️  Deferred — file too large (260 lines). DeprecationBot safely handles files up to 250 lines.
    This file will be listed in the PR body for manual review.
```
The `bench/truncation_bench.py` reference is internal developer-facing. Drop it.

---

### 9. Stack traces — must never appear during normal operation

**Audit:** Scan the entire codebase for `sys.exit(1)` or uncaught exceptions that would dump a traceback. The only exit codes should be from our defined set (0/1/2/3).

**Check:** `pr.py`, `transformer.py`, `scanner.py` — all `RuntimeError` raises are caught at `cli.py` boundaries. Verify.

---

## Section 1: Trust — What Should Never Appear

During a YC demo, a stack trace is an immediate disqualifier. Audit the failure paths:

1. **DeepSeek auth failure** — currently: `ERROR: Authentication failed (401)...` followed by detailed error. ✅ This is acceptable (actionable, clear, no stack trace).

2. **File not found** — currently: click handles this. ✅

3. **LLM returns garbage** — currently: `Syntax error in LLM output`. ✅

4. **Verification fails** — currently: `Verification FAILED — changes not applied.` ⚠️ Needs: explain what failed and what to do.

5. **All units deferred** — currently: `No migration units were successfully verified.` ⚠️ Needs: clearer message explaining deferral vs failure.

---

## Section 5: YC Demo Design (90 seconds)

### 0:00–0:15 — Setup
```
$ deprecationbot scan main.py
```
Show the detection table. 5 calls found. One line: "Run `deprecationbot migrate main.py` for a dry-run preview."

**Why this works:** Instantly communicates what the tool does. No setup, no config — just scan a file.

### 0:15–0:45 — Migration
```
$ deprecationbot migrate main.py
```
Shows:
1. `Migrating...` (one second)
2. Unified diff (most of the screen time — this is the impressive part)
3. Verification summary: "✅ Model preserved · ✅ Instructions preserved · ✅ Tools preserved"
4. `── Migration complete ── ... No files were modified.`

**Why this works:** The diff is visual proof. The verification summary is trust. "No files modified" shows safety.

### 0:45–1:15 — Explain the safety system
```
Show a file > 250 lines:
$ deprecationbot migrate large_file.py
```
Shows: `⚠️  Deferred — file too large (260 lines). DeprecationBot safely handles files up to 250 lines.`

**Voiceover:** "If a file is too large, the tool refuses. It never produces a partial migration. This was measured — we benchmarked the LLM's context window."

**Why this works:** Demonstrates judgment. The tool knows its limits. This is more impressive than a tool that confidently produces broken output.

### 1:15–1:30 — Review bundle
```
$ python ops/prepare_review.py --repo owner/name --url ... --target main.py
```
Shows: `Bundle: ops/review_bundle.md`

**Voiceover:** "Before any PR, we produce a complete review bundle — original, migrated, diff, verification results — so a human can review every change."

**Why this works:** Human in the loop. Trustworthy.

---

## Section 6: Product Freeze Audit

### Category A — Must fix before YC

1. ✅ User-facing messages rewrite (items 1–8 above)
2. ✅ Verification output humanization
3. ✅ Scan next-step hint
4. ✅ Stack trace audit (verify no raw tracebacks leak)
5. ✅ 50/50 test suite passing

### Category B — Good after YC

1. Rich CLI colors/progress spinners
2. `--json` machine-readable output for all commands
3. Auto-suggestion of repos from `ops/discovered_repos.json`
4. `deprecationbot pr` command end-to-end testing
5. Multi-file migration support

### Category C — Delete forever

1. `_print_units_table()` from default scan output (moved to `--verbose`)
2. Internal metrics in user-facing output (`input_tokens`, `completion_tokens`)
3. Any mention of `cache_read_input_tokens` or `ThinkingBlock` in user output

---

## Section 8: Pushback

If you're about to ask for:

- **A new CLI flag** — No. The demo uses 3 commands: `scan`, `migrate`, `prepare_review`.
- **A new verification check** — No. The 5 invariants are sufficient for the demo.
- **Multi-file support** — No. Single-file demo is cleaner.
- **A config file** — No. The .env file is the only config.
- **Async/parallel processing** — No. Sequential is simpler and the demo files are small.
- **A dashboard/monitoring system** — No. Not relevant to this session.