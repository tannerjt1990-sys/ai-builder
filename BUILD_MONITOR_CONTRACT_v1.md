# Build Monitor Contract v1

**Status:** frozen before implementation  
**Depends on:** existing incremental `GET /api/runs/{run_id}/events` and saved run summaries  
**Charter:** `MASTER_BUILD_CHARTER_v1_2.md`

## User outcome

When a real run is selected, the Command Center provides a compact **RUN PULSE** view showing what has actually happened: latest phase, worker state, most recent event message, terminal failure/block reason, and test/check events when emitted. It never guesses percentage complete, fabricates workers, or claims a task is active without an event.

## Frozen data contract

No backend route or event schema changes. The UI consumes only the existing event fields:

```text
time, job_id, type, phase, worker, status, message, score?, verdict?
```

It may derive, per worker, the newest event for the selected run. It must label absent evidence as `NO EVENT`, and terminal status only when the newest real event has a terminal status (`completed`, `failed`, or `blocked`).

## Interface rules

- Add a visible **RUN PULSE** action only when a run is selected.
- A responsive drawer/panel lists Foreman, Qwen Local, Codex, Grok, and Claude using the newest actual event per worker. Show phase, status, timestamp, and message. Do not use global provider availability as a job state.
- Include a compact recent-check section containing only actual test/verification/grade events, if any; otherwise say `No verification event recorded.`
- Include a link/button that opens the existing Run Inspector, not a duplicate action surface.
- Keep the command-stream event text as the source of truth; Run Pulse is a structured summary, not an alternate log.
- Preserve reduced motion and mobile scroll/reachability. No backend, dependencies, generated files, or orchestration changes.

## Worker ownership

| Packet | Owner | Allowed files | Deliverable |
| --- | --- | --- | --- |
| `grok-build-monitor-ui-v1` | Grok Build | `ui_next/app/page.tsx`, `ui_next/app/styles.css` | real-event monitor panel |
| verification | Codex foreman | integration worktree | test/build/browser proof and commit |

Qwen receives no product-code packet in this slice because its adapter is currently returning safety-blocked malformed/repeated actions. Its next assignment is adapter recovery, not another throwaway UI failure.

## Completion proof

1. Next build passes.
2. Browser with existing run events shows only facts from those events.
3. Browser with a run that has no verification event shows the explicit empty state.
4. Mobile-sized viewport has a reachable close/action surface and scrollable content.
