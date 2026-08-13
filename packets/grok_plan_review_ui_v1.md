# GROK BUILD PACKET — Plan Review and Approve Build UI v1

- **Packet ID:** `grok-plan-review-ui-v1`
- **Plan ID:** `b552b498-f28a-4bf7-aec1-5e7081c3bc50`
- **Contract:** `PLAN_APPROVAL_BUILD_CONTRACT_v1.md`
- **Charter:** `MASTER_BUILD_CHARTER_v1_2.md`
- **Workspace:** `G:\codex\ai_builder_grok_plan_review_ui`
- **Repository identity:** `ef139b3703a497e88a37852f255811f73bcbba353d9166dd3123e707c7cb7166`

## Own only

```text
ui_next/app/page.tsx
ui_next/app/styles.css
```

## Implement

Wire a compact, read-only Plan Review drawer into the existing command center. Read the frozen contract and current page/styles before editing.

1. A selected run that has `final_plan_valid` shows **REVIEW PLAN**. Other runs do not show a review/approve affordance.
2. On action, request `GET /api/runs/{run_id}/plan`. Render returned saved plan text preserving whitespace, plus plan ID, lead, repository, created timestamp, and planned/approved state. Do not obtain plan contents from events/general run detail.
3. If the endpoint rejects, keep the drawer open and render its real error. Do not show **APPROVE & BUILD** without `buildable: true`.
4. **APPROVE & BUILD** calls `POST /api/build` with only `{repo, plan_id}` after explicit click. While pending it says `STARTING BUILD…` and prevents a second request.
5. On 202, close review, select returned `job_id`, refresh runs/current state, and show a factual notice. On error, leave plan review and text intact. Never fabricate approval/build status.
6. Keep the existing intake drawer, chat, inspector, and responsive layouts intact. Use existing Framer Motion/reduced-motion behaviour. On mobile, review content scrolls inside its drawer and the build action stays visible/reachable.

## Boundaries

- No API/server changes, dependencies, generated output, tests, config, or other files.
- No automatic build, no confirmation dialog that performs a request, and no fake action state.
- Do not commit; Codex will independently verify and integrate.

## Required evidence

```text
git diff --check
git diff -- ui_next/app/page.tsx ui_next/app/styles.css
```

Report exact changed files, commands/results, and blockers.
