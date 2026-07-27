# DeprecationBot — First PR Playbook

> Manual validation experiment. No engineering. Optimize for learning.

---

## Part 1: Filtering Pipeline (336 → 15 → 5)

### Stage 1: Eliminate obviously unsuitable (336 → ~80)

Open `ops/repos_metadata.json`. Scroll through every entry. Drop any repo that hits **any** of these:

| Eliminate if… | Why |
|---|---|
| `is_fork == true` | Maintainers don't accept PRs on forks; changes go upstream |
| `is_archived == true` | Read-only. No PR will be merged |
| `stargazer_count < 5` | Abandoned or personal toy project. Zero social proof. No one will see the PR |
| `stargazer_count > 5000` | Bureaucratic. Multiple reviewers, CLA requirements, slow merge cycles. Come back later |
| `pushed_at` older than 2024-01-01 | Dead project. No one will merge anything |
| `primary_language` is NOT Python | Detector won't find anything. Skip |

**After this pass:** write down how many remain. Record the elimination counts per reason.

---

### Stage 2: Read the README (remaining → ~40)

Open each remaining repo on GitHub. Read the README. Look at the top of the repo page. Spend **30 seconds per repo**. Drop any repo where:

| Eliminate if… | Why |
|---|---|
| README says "unmaintained" / "archived" / "deprecated" | Self-explanatory |
| README is empty or is only the default template | No maintainer effort. Project is abandoned |
| The project is a tutorial / course material / bootcamp exercise | Author won't maintain it long-term |
| The project has no installation instructions | Not a real project. Nobody uses it |
| The project mentions the Assistants API as optional / example-only | The migration isn't critical; maintainer may not care |

**After this pass:** write down how many remain.

---

### Stage 3: Check the Python files (~40 → 15)

Open the repo. Look at the Python files. Do a quick GitHub code search within the repo for `client.beta`. Spend **2 minutes per repo**.

| Promote to top 15 if… | Why |
|---|---|
| `client.beta.threads` or `client.beta.assistants` appears in a **non-test, non-example** file | Production usage. Migration matters |
| The call pattern looks like our test fixture (assistant → thread → messages → run → list) | Our pipeline handles this pattern best. Higher success probability |
| The file is under 250 lines (our size limit) | We can actually process it |
| The imports are clean: `from openai import OpenAI` then `client = OpenAI()` | Our binder will confirm it. No complex client construction |

| Eliminate if… | Why |
|---|---|
| `client.beta.*` only appears in comments, docs, or test fixtures | Nothing to migrate |
| The file is > 250 lines | Our transformer will defer it. Try it manually if you want, but it won't go through the pipeline |
| The imports are complex: multiple clients, environment-based construction, factory functions | Our binder may reject it. Higher risk of false positive/negative |
| The code uses streaming (`stream=True`) or function calling tools | Our recipe defers these. Manual review required |
| There's already a migration in progress (check recent commits for "responses" or "migrate") | Already being handled |

**After this pass:** you should have ~15 candidates. Rank them by gut feel — which maintainer seems most likely to appreciate a well-formed migration PR?

---

### Stage 4: Deep review of top 5

Pick your top 5. For each one, spend **10 minutes**:

1. Read the **CONTRIBUTING.md**. If it says "open an issue first," open an issue. Do NOT skip this.
2. Look at recent **merged PRs**. Are they from outside contributors? If yes, great. If only the owner merges, still fine — but the PR needs to be perfect.
3. Check the **issue tracker** for anything related to deprecation, migration, or API changes. If they've already discussed it, reference their discussion.
4. Run a **dry-run migration locally**: `deprecationbot migrate <file> --dry-run`. Read the diff. Does it look correct to your human eyes? If not, fix the recipe, not the code.
5. Check if the repo has **CI**. If yes, your PR needs to pass it. If no, still ensure `python -m py_compile` passes on the migrated file.

**Final ranking:** sort by (likelihood of merge × impact of migration). The repo where the migration fixes a real problem AND the maintainer is active AND the diff looks correct goes first.

---

## Part 2: Repository Review Checklist (per repo, ~5 minutes)

For each of the final 15 candidates, fill this out:

```
Repository: ____________________
URL: ____________________
Stars: ____  Last push: ____  Language: ____

[ ] README indicates project is maintained
[ ] Last commit was within 6 months
[ ] Has at least 1 merged PR from an outside contributor
[ ] CONTRIBUTING.md exists and is permissive (or absent)
[ ] No "no bot" / "no automated PR" language in CONTRIBUTING.md
[ ] Assistant API usage is in production code (not tests/examples/comments)
[ ] File containing API calls is ≤ 250 lines
[ ] Imports are simple (from openai import OpenAI; client = OpenAI())
[ ] No streaming, file_search, or tool-output patterns in use
[ ] No existing migration in progress
[ ] CI exists and passes on main branch
[ ] Issue tracker is active (issues opened/closed in past 3 months)

STATUS: [ ] PRIME CANDIDATE  [ ] CHECK ISSUE FIRST  [ ] SKIP FOR NOW
```

Mark `PRIME CANDIDATE` if all items are checked. Mark `CHECK ISSUE FIRST` if CONTRIBUTING.md exists and mentions opening issues. Mark `SKIP FOR NOW` if more than 3 items are unchecked.

---

## Part 3: PR Readiness Checklist (per PR, before opening)

Run through this checklist for every PR you open:

### Before running the pipeline

```
[ ] I have read the repo's CONTRIBUTING.md
[ ] I have opened an issue if the contributing guide requires it
[ ] The issue links to OpenAI's official deprecation notice
[ ] The issue explains what DeprecationBot does and links to our repo
```

### Migration verification

```
[ ] I ran `deprecationbot migrate <file> --dry-run` and read the diff
[ ] The diff is correct against OpenAI's official migration guide
[ ] Model, instructions, and tools are preserved
[ ] No import statements were dropped
[ ] No comments were lost
[ ] The polling loop was properly removed
[ ] messages.create(...) collapsed into input=[...]
[ ] messages.list correctly became response.output_text
```

### File-level checks

```
[ ] The migrated file is syntactically valid Python
[ ] The original file was NOT modified (use the preview mode first)
[ ] No unrelated files were changed
[ ] The diff only touches files with Assistants API usage
```

### Commit quality

```
[ ] Commit message explains what changed and why
[ ] Commit message links to OpenAI's deprecation notice
[ ] Commit is a single, focused change
```

### PR body

```
[ ] PR title is clear and descriptive
[ ] PR body includes OpenAI's deprecation quote
[ ] Verification report is included
[ ] Any deferred units are listed honestly
[ ] PR body states the PR was generated by DeprecationBot
[ ] PR body links back to our repo
```

### Pre-submit

```
[ ] CI passes (if the repo has CI)
[ ] I can explain every change in the diff to a maintainer in 60 seconds
[ ] I would personally merge this PR if it were submitted to my own repo
```

---

## Part 4: Maintainer Evaluation Signals

When reading a repository, look for these signals. They predict merge likelihood better than star count.

### HIGH chance of merge

| Signal | Why it matters |
|---|---|
| Repo has merged PRs from **multiple different** outside contributors in the past 6 months | Maintainer is receptive to external contributions |
| CONTRIBUTING.md says "PRs welcome" or has a clear contribution guide | Intentional open-source governance |
| Issues reference deprecation, migration, or new API versions | Maintainer is aware of the problem. You're solving something they want solved |
| Maintainer responds to issues within a week | Active. Will see and engage with your PR |
| Repo has CI that runs on PRs | Infrastructure exists to validate your change |
| There's a `pyproject.toml` or `setup.py` with pinned dependencies | The project is packaged properly. Maintainer cares about quality |
| The file with API calls is < 200 lines | The diff will be small and reviewable |

### MEDIUM chance of merge

| Signal | Why it matters |
|---|---|
| Only the owner merges PRs (no outside contributors) | They may merge if the PR is excellent and solves a real problem |
| CONTRIBUTING.md is absent | No explicit invitation, but no prohibition either |
| No issue tracker activity in 3 months | Maintainer may be slow to respond. Be patient |
| The project has a single maintainer | Bus factor of 1. If they're busy, your PR sits |
| Recent commits are small (typo fixes, dependency bumps) | Maintenance mode. A API migration may be welcome or may be seen as too large |

### LOW chance of merge

| Signal | Why it matters |
|---|---|
| CONTRIBUTING.md says "open an issue first" and you haven't | You'll get a "please open an issue first" comment and your PR closed |
| CONTRIBUTING.md says "no automated PRs" or "no bot PRs" | Immediate rejection. Don't bother |
| The last commit is > 6 months old and there are open, unanswered issues | Abandoned. No one will review |
| The project has a CLA (Contributor License Agreement) | Adds friction. Check before submitting |
| The repo has never merged an outside PR | Maintainer may prefer solo development |
| The project is a portfolio piece (single author, no releases, no stars) | Not a community project. Author may not want contributions |
| There's a "don't submit PRs" or "PRs will be closed" note anywhere | Self-explanatory |

### Signal that requires investigation

| Signal | What to do |
|---|---|
| The Assistants API code is in a file named `deprecated.py`, `legacy.py`, or `old_api.py` | They already know it's deprecated. Your PR may be welcome or they may already have a migration plan. Open an issue to ask |
| There's a `TODO` or `FIXME` comment near the Assistants API calls | They know it needs fixing. Reference the TODO in your PR description |
| The repo uses `openai<1.0` or a very old SDK version | They may need a two-stage migration (SDK upgrade first, then API migration). Don't attempt this |
| Multiple files have Assistants API usage | The pipeline handles one file at a time. Run on each file, review cumulative diff |

---

## Part 5: Validation Experiment Design

### Goal

Answer: **"Will maintainers merge PRs generated by DeprecationBot?"**

### Design

| Parameter | Value |
|---|---|
| Number of repositories to target | **5** (from the final filtering) |
| Number of PRs to open | **5** (one per repo) |
| Observation window | **14 days** from PR submission |
| Follow-up action | If no response after 7 days, post a polite comment asking if the maintainer had a chance to review |

### Metrics to record

For each PR, record:

| Metric | How to measure |
|---|---|
| **Time to first response** | Days from PR open to first comment (maintainer or bot) |
| **First response type** | Approve / Request changes / Comment / Close without merge / No response |
| **Final outcome** | Merged / Closed without merge / Still open after 14 days |
| **Requested changes** | Count of distinct change requests from maintainer |
| **PR opened to merged** | Days (if merged) |
| **Human interaction required** | Did you have to manually edit the PR, reply to questions, or fix something? Count of interactions |

### Success criteria

| Outcome | Classification | Decision |
|---|---|---|
| ≥ 3 out of 5 PRs merged | **Experiment succeeded** | Proceed to automate at scale (Task 4). Maintainers accept automated migration PRs when they're well-formed |
| 1–2 out of 5 merged | **Mixed results** | Analyze what differentiated the merged PRs. Was it repo size, maintainer engagement, diff quality, issue-first approach? Adapt strategy before scaling |
| 0 out of 5 merged | **Experiment failed** | Do NOT scale. Investigate why. Were PRs closed with feedback? No response at all? Wrong repos? Wrong approach? Learn before spending more engineering |
| ≥ 2 closed with "please open an issue first" | **Process issue** | The issue-first workflow is essential. Always open issues before PRs on repos with CONTRIBUTING.md |
| ≥ 2 closed with feedback about the migration being incorrect | **Quality issue** | Fix the recipe, the verifier, or the transformer before scaling. The migration isn't trustworthy enough yet |

### Decision tree after 14 days

```
Experiment complete
    │
    ├── ≥ 3 merged → GREEN LIGHT
    │   └── Proceed to Task 4 (scoring/ranking). Automate PR opening at modest scale.
    │
    ├── 1–2 merged → YELLOW LIGHT
    │   └── Analyze what worked. Refine approach. Try 5 more repos with lessons applied.
    │
    └── 0 merged → RED LIGHT
        ├── PRs closed with feedback → Fix pipeline based on feedback. Re-test.
        ├── No response → Wrong repos. Re-filter for more active maintainers.
        └── PRs closed without feedback → Maintainers don't want this. Reconsider approach.
```

### Rules during the experiment

1. **Do NOT open more than 5 PRs** during the experiment. The purpose is learning, not volume.
2. **Wait the full 14 days** before drawing conclusions. Maintainers are volunteers. Some respond on weekends.
3. **Do NOT argue with maintainers.** If a maintainer rejects the PR, thank them for their time and learn from the feedback.
4. **Do NOT submit a second PR to the same repo** during the experiment. One shot per repo.
5. **Record everything.** Screenshots of PR discussions, exact feedback, timelines. This is research data.
6. **If a PR is merged, celebrate.** That's the first proof that DeprecationBot produces acceptable work.

---

### Pre-flight check

Before you open ANY PR, answer these questions:

1. Have I personally read every line of the generated diff and confirmed it's correct?
2. Would I merge this PR if someone submitted it to my own project?
3. Am I prepared to respond to maintainer questions within 24 hours?
4. Do I understand what the code does well enough to defend the migration in a PR discussion?

If the answer to any of these is "no," do not open the PR.