# Plan Approval and Build Contract v1

**Status:** frozen before implementation  
**Depends on:** `PLAN_INTAKE_UI_CONTRACT_v1.md`, saved `PLAN_MANIFEST.json`, and existing guarded `POST /api/build`  
**Charter:** `MASTER_BUILD_CHARTER_v1_2.md`

## User outcome

After a real planning run reaches a validated, buildable state, the Command Center shows its saved final plan and lets the user deliberately press **APPROVE & BUILD**. Nothing builds merely because a plan exists. A successful approval/build request opens the real build run stream.

## Frozen backend contract

```text
GET /api/runs/{run_id}/plan
200 {
  "run_id": string,
  "plan_id": UUID-shaped string,
  "repo": existing directory string,
  "task": string,
  "selected_lead": string,
  "status": "planned" | "approved",
  "created_at": ISO timestamp,
  "final_plan_valid": true,
  "buildable": true,
  "final_plan": non-empty string
}

POST /api/build
body { "repo": string, "plan_id": UUID-shaped string }
202 { "job_id": string, "status": "started", ... }
```

`GET /api/runs/{run_id}/plan` must return 404 for a missing run, and 409 for an incomplete, invalid, expired, or non-buildable plan. It returns no council outputs, raw configuration, secrets, or unrelated artifacts. `POST /api/build` remains the only authority that approves the plan, starts work, validates repository identity, and rejects concurrent jobs.

## Frozen interface rules

- A selected run with `final_plan_valid` may show a **REVIEW PLAN** action. It fetches the new plan endpoint; no plan body is inferred from events.
- Render the saved plan read-only with preserve-whitespace formatting, run/lead/repository/plan-ID metadata, and a clear state label.
- **APPROVE & BUILD** appears only for a `buildable` plan and is an explicit button. It must be disabled while the request is pending and labelled `STARTING BUILD…` then.
- On a 202 build response: close the plan review, select the returned real `job_id`, refresh runs/state/events, and show a factual notice.
- On a request failure: keep the review open and render the server error; never fabricate an approval or build run.
- The pre-existing Plan Intake drawer, chat stream, sidebar, and run inspector continue to work.
- Desktop and 390px mobile: plan text scrolls within the drawer and the action remains reachable. Framer Motion and reduced-motion policy remain intact.

## Worker ownership

| Packet | Owner | Allowed files | Deliverable |
| --- | --- | --- | --- |
| `grok-plan-review-api-v1` | Grok Build | `panel.py`, `tests/test_panel.py` | guarded read-only plan endpoint + focused tests |
| `qwen-plan-review-qa-v1` | Qwen local | `packets/qwen_plan_review_qa_v1.md` only | isolated five-item acceptance checklist; no product edits |
| `grok-plan-review-ui-v1` | Grok Build, after API verification | `ui_next/app/page.tsx`, `ui_next/app/styles.css` | connected review/build drawer only |
| integration | Codex foreman | integration worktree | review, test, browser proof, commit accepted changes |

## Completion proof

1. Backend focused tests cover valid response, invalid/non-buildable rejection, and no final-plan leakage from the general run-detail endpoint.
2. Full Python test suite and production Next build pass.
3. Browser verification exercises: no review on a non-plan run; valid plan opens; plan text/metadata visible; error stays visible; build button only begins from a deliberate click.
4. A safe invalid build request proves no fake approval/run is created. No paid provider call is needed to verify this slice.
