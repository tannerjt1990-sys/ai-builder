# Grok escalation packet: worker status helper

You are continuing an existing, bounded task packet. Do not redesign the UI,
change the task, edit tests, install dependencies, use network resources, or
touch files outside this exact scope.

## Original task and frozen scope

Implement `deriveWorkerStatus` in `src/workerState.ts`.

Owned file: `src/workerState.ts` only.

Protected files: all tests, `main.tsx`, package files, configuration, and every
other repository path.

## Qwen handoff evidence

Qwen read `src/workerState.ts` and `src/workerState.test.ts`. It made no
changes. It repeatedly attempted to edit before it ran the required failing
test, so the local adapter blocked it honestly. The repository is untouched.

The actual baseline failure from `npm run test:worker-state` is four failing
assertions because the current function always returns `pending`.

## Required behavior

- unseen worker: `pending`
- latest event status `completed`: `completed`
- latest event status `failed` or `blocked`: `failed`
- any other latest event within 30 seconds: `working`
- any other latest event older than 30 seconds: `stalled`
- derive state from the latest event for the named worker only

## Required execution and evidence

1. Read both source and test files.
2. Run `npm run test:worker-state` before editing and inspect the result.
3. Edit only `src/workerState.ts`.
4. Rerun `npm run test:worker-state`.
5. Run `git diff -- src/workerState.ts`.
6. Report only factual commands, changed file, and test result.

If blocked, do not claim success. Explain the exact local blocker and leave the
repository unchanged outside the owned file.
