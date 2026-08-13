# GROK BUILD PACKET — Plan Intake UI v1

- **Packet ID:** `grok-plan-intake-ui-v1`
- **Plan ID:** `b552b498-f28a-4bf7-aec1-5e7081c3bc50`
- **Contract version:** `PLAN_INTAKE_UI_CONTRACT_v1.md`
- **Charter version:** `MASTER_BUILD_CHARTER_v1_2.md`
- **Workspace:** `G:\codex\ai_builder_grok_plan_intake_ui`
- **Repository identity:** `79d13191e13bc5c6120b02d35340b8a31c9b0af4634388f00ab9af4c12867406`

## Own only

```text
ui_next/app/page.tsx
ui_next/app/styles.css
```

No backend, dependencies, tests, generated output, config, or other files. Read the frozen UI contract before modifying code.

## Implement

Add a compact, real **NEW PLAN** intake drawer/overlay to the existing command center.

1. Fetch `GET /api/projects` on initial load and on drawer open. Render saved projects in a native select/dropdown and also retain a visible manual existing-path text field. A selected saved project fills the same repo field.
2. Provide required multiline task field (max 2000), lead choices Auto/Codex/Qwen/Grok/Claude. Use API value `ollama` for Qwen. Default Auto.
3. Add a clearly labelled NEW PLAN control that opens this drawer; it must work desktop and mobile, animate with the existing Framer Motion/reduced-motion configuration, and have a reachable close control.
4. PLAN stays disabled until repo/task are nonblank. Submit `POST /api/plan` with `{repo,task,lead}`. While the request is pending, prevent duplicate submission and show factual `PLANNING…` copy.
5. For a 202 response, close the drawer, set selected run ID from `job_id`, refresh saved runs/current state/project history, and show a factual queued notice. For a failure, keep all entered fields, render the server error, and do not create/select a fake run.
6. Preserve the existing real chat stream, drawer, mobile rail, raw run info, capabilities-based composer, no-fake-progress rule, and visual language. Keep CSS cohesive: `#181818` canvas and `#221F20` intake surface, readable white/light text, no terminal-gimmick re-skin.
7. Do not modify the API or invent availability/progress data.

## Required proof

Run only safe relevant commands available in the worktree. At minimum run:

```text
git diff --check
git diff -- ui_next/app/page.tsx ui_next/app/styles.css
```

Report changed files, commands, actual result, and blockers. Do not commit; Codex will independently verify, commit, and integrate.
