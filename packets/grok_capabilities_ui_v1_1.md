# Grok packet — capabilities UI integration v1.1

Implement the UI half of the already-verified capability endpoint.

## Scope

- Repo: `G:\codex\ai_builder_foreman_escalation\ui`
- Contract: `panel-contract-v1.1`; Charter `1.2.0`
- Allowed files: `src/api.ts`, `src/main.tsx`
- Do not change styles, worker-event semantics, backend files, package configuration, or unrelated UI behavior.

## Required implementation

1. Add a typed client for `GET /api/jobs/current/capabilities`.
2. In `main.tsx`, load/refetch capabilities alongside current-job polling.
3. Drive Pause, Resume, Stop, Replan, Grade now, and Ask worker button enabled state from the returned `actions` map.
4. For every disabled control, expose the backend-provided reason through an accessible `title` and keep the control non-invokable.
5. Do not claim an action was sent when the backend reports it unavailable.
6. Preserve the existing real Stop behavior through `DELETE /api/jobs/current`.

## Verification

Run `npm run build` and report exact output. Confirm only the two owned files changed. Do not add fake progress, mock capability state, or client timers.
