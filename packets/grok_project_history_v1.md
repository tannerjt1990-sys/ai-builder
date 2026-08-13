# Grok packet — project history API v1

**Packet ID:** `grok-project-history-v1`

**Plan ID:** `b552b498-f28a-4bf7-aec1-5e7081c3bc50`

**Contract:** `PLAN_INTAKE_SLICE_CONTRACT_v1.md`

**Charter:** `1.2.0`

**Repository ID:** `3247d145941abff4763f0cbd3e13d19833c21e8c8a289602e86e0705972b8f89`
**Workspace:** `G:\codex\ai_builder_grok_plan_intake_api` (isolated branch)

## Mission

Implement only the persisted project-history API that the frozen Plan Intake
Slice Contract requires. This is a real backend feature for the later UI; do
not build UI, use mock data, change the job engine, or change provider policy.

## Exact allowed ownership

- `panel.py`
- `tests/test_panel.py`

No other file may be edited. Do not install dependencies, access credentials,
use web search, alter `config.json`, delete/move/rename anything, or modify
existing plan/build behavior beyond this exact history addition.

## Required behavior

1. Add a bounded local project-history store below the existing `.builder_state`
   directory. It must contain only accepted local repository paths and a
   timestamp; it must never scan disks or infer projects.
2. Add `GET /api/projects`, returning the exact JSON shape:
   `{"projects":[{"path":"...","label":"...","last_used_at":"..."}]}`.
   Exclude invalid/nonexistent paths; return newest first; deduplicate by
   resolved path; limit to 20.
3. After `POST /api/plan` validates the repo and successfully starts the
   planning job, record that repo in the history. A rejected request must not
   create history.
4. Preserve all existing response/error shapes and the single-flight job guard.
5. Add focused tests for empty history, persistence/order/deduplication,
   nonexisting-path exclusion, successful accepted plan recording, and rejected
   plan non-recording. Use temp state directories only.

## Required proof

Run exactly:

```powershell
G:\codex\ai_builder_foreman\.venv\Scripts\python.exe -m unittest tests.test_panel -v
git diff -- panel.py tests/test_panel.py
```

Report the exact commands, exit codes, changed paths, and any blocker. Do not
claim completion without their real output. Commit nothing; Codex will review
and create the integration checkpoint after independent verification.

## Escalation

If blocked, stop with the exact failing command/output and do not broaden file
ownership. Codex receives this same packet and evidence only after the block is
verified.
