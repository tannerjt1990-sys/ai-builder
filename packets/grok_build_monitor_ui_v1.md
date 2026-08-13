# GROK BUILD PACKET — Real Event Build Monitor v1

- **Packet ID:** `grok-build-monitor-ui-v1`
- **Contract:** `BUILD_MONITOR_CONTRACT_v1.md`
- **Charter:** `MASTER_BUILD_CHARTER_v1_2.md`
- **Workspace:** `G:\codex\ai_builder_grok_build_monitor_ui`
- **Repository identity:** `423db5729fdfd54fec56cad8e876f45a31ae54e51a76cc250b06fd50184f17a7`

## Own only

```text
ui_next/app/page.tsx
ui_next/app/styles.css
```

## Implement

Add a compact **RUN PULSE** drawer/panel to the existing Command Center using only selected-run `events` already held in client state.

- Show the action only when `selectedId` exists.
- For Foreman, Qwen Local (`ollama`), Codex, Grok, and Claude, derive the newest actual event belonging to that worker. Display real phase/status/time/message. When absent, render `NO EVENT`; do not imply working.
- Derive a recent checks section from actual events whose phase/type/message indicate verification, test, or grade. Show only those actual events; otherwise show the explicit empty statement from the contract.
- Reuse the existing Run Inspector action instead of duplicating it. Keep command stream unchanged.
- Drawer has a reachable close control, motion/reduced-motion support, scrollable body, and responsive layout.
- No fake percentages, no provider availability disguised as worker state, no backend/dependency/config/test/generated-file edits.

## Proof

Run `git diff --check` and `git diff -- ui_next/app/page.tsx ui_next/app/styles.css`. Do not commit; report factual evidence only.
