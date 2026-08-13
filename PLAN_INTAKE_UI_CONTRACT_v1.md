# Plan Intake UI Contract v1

**Status:** frozen before implementation  
**Depends on:** `PLAN_INTAKE_SLICE_CONTRACT_v1.md` and `GET /api/projects`  
**Charter:** `MASTER_BUILD_CHARTER_v1_2.md`

## User outcome

From the command center, a user can open a compact Plan Intake drawer, choose a real existing project from saved history or type an existing local project path, describe the task, choose the lead, and press **PLAN**. The UI starts the existing real planning job, then selects that actual run and renders its real stream. It must never create fake threads, status, progress, or a simulated plan.

## Frozen client/server contract

```text
GET /api/projects
200 { "projects": [{ "path": string, "label": string, "last_used_at": string }] }

POST /api/plan
body { "repo": string, "task": string, "lead": "auto" | "codex" | "ollama" | "grok" | "claude" }
202 { "job_id": string, "status": "started", ... }
```

The existing server remains authoritative for path validation, accepted dispatch, durable project history, and worker choice. The frontend sends no provider credentials and implements no orchestration policy.

## Interface rules

- Open with a clearly labelled **NEW PLAN** action; use Framer Motion drawer transitions and respect reduced motion.
- Project control: saved-project dropdown plus manual existing-path entry. Choosing history fills the same controlled value.
- Task control: multiline, required, 2,000-character maximum; show a compact factual validation message.
- Lead control: Auto, Codex, Qwen (`ollama` API value), Grok, Claude. Default Auto.
- PLAN is disabled until a repository value and nonblank task exist; while submitting, prevent duplicate submission and show `PLANNING…`.
- On HTTP 202: close the drawer, select `job_id`, refresh runs/state/project history, and show a factual queued notice.
- On error: preserve user fields, show server error, do not create/select a fake run.
- Existing conversation history, chat stream, raw run inspector, and only-backed composer controls remain intact.
- Desktop and 390px mobile must be usable. The drawer must not cover the only close control and the form must scroll inside the viewport.
- Visual language: `#181818` canvas, `#221F20` elevated panel, light readable type, Inter/Segoe UI first, restrained hover/motion. No terminal gimmick styling.

## Worker ownership

| Packet | Owner | Allowed files | Deliverable |
| --- | --- | --- | --- |
| `qwen-plan-intake-ui-review-v1` | Qwen local | `packets/qwen_plan_intake_ui_review_v1.md` only | isolated acceptance/edge-case review of this contract; no product-code edits |
| `grok-plan-intake-ui-v1` | Grok Build | `ui_next/app/page.tsx`, `ui_next/app/styles.css` only | connected Plan Intake drawer and responsive styling |
| verification/integration | Codex foreman | integration worktree only | inspect diffs, run tests/build/browser checks, commit accepted work |

No worker may write outside its owned paths. Qwen's review must be considered before final acceptance, but it cannot block implementation or silently change the contract.

## Completion proof

1. Existing Python panel contract tests pass.
2. Next build passes.
3. Browser verification confirms drawer open/close, history fill, manual path, all five lead choices, disabled state, real plan submission behaviour, error preservation, and 390px layout.
4. Only actual `/api/plan` response can select/create a displayed new run.
5. Commit only after all relevant proof passes.
