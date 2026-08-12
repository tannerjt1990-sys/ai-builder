# GROK BUILD PACKET — Plan Review API v1

- **Packet ID:** `grok-plan-review-api-v1`
- **Plan ID:** `b552b498-f28a-4bf7-aec1-5e7081c3bc50`
- **Contract:** `PLAN_APPROVAL_BUILD_CONTRACT_v1.md`
- **Charter:** `MASTER_BUILD_CHARTER_v1_2.md`
- **Workspace:** `G:\codex\ai_builder_grok_plan_review_api`
- **Repository identity:** `75c2e06d4c48c8591bda3ca40ac9ec111b09a02c0e9f50d363e4ebbe7d91a2a7`

## Own only

```text
panel.py
tests/test_panel.py
```

## Implement

Implement `GET /api/runs/{run_id}/plan` exactly as frozen in `PLAN_APPROVAL_BUILD_CONTRACT_v1.md`.

- Locate only the manifest belonging to this run directory. Do not scan or select a plan from a different repository.
- Return the explicit read-only plan object only when the run has `final_plan_valid: true`, a nonblank final plan, a UUID-shaped `plan_id`, existing `repo` directory, and manifest status `planned` or `approved`.
- Return JSON error: 404 for missing run; 409 for existing but incomplete, invalid, expired, non-buildable, or malformed plan state. Use existing validation helpers where appropriate.
- Do not alter the existing general `GET /api/runs/{run_id}` response: it must continue to omit both `final_plan` and `council_outputs`.
- Add focused tests for valid result, invalid/non-buildable rejection, missing run, and non-leakage from the existing detail endpoint.

No dependencies, config, UI, builder logic, generated files, or unrelated changes. Do not commit. Report `git diff --check`, the focused unittest command/result, changed files, and blockers.
