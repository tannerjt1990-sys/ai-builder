# Grok bounded handoff — worker-status integration v1

Continue the exact blocked Qwen packet. Do not broaden the task.

## Scope

- Repository: `G:\codex\ai_builder_foreman_escalation\ui`
- Allowed file: `src/main.tsx` only.
- Protected: every other file, including `src/workerState.ts`, tests, API client, styles, package configuration, and build configuration.

## Prior evidence

- Qwen read `src/main.tsx` and `src/workerState.ts`.
- It made no edits and ran no commands because its local tool JSON became malformed.
- `src/workerState.ts` has already been independently tested: `npm run test:worker-state` passes 5/5.
- `main.tsx` currently duplicates a local `workerState` function.

## Required change

1. Read `src/main.tsx` and `src/workerState.ts`.
2. In `src/main.tsx`, import `deriveWorkerStatus` from `./workerState`.
3. Remove the duplicate local `workerState` helper.
4. Change the worker-badge class calculation to call `deriveWorkerStatus(events, worker)`.
5. Do not change worker names, event polling, controls, APIs, layout, or CSS.
6. Run `npm run build` and report its actual result.
7. Run `git diff -- src/main.tsx` and report the result.

Report only factual commands, changed files, build result, and blockers. No simulated evidence.
