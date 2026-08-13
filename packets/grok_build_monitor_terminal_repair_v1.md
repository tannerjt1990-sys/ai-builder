# GROK REPAIR PACKET — Build Monitor terminal truth v1

**Contract:** `BUILD_MONITOR_CONTRACT_v1.md`  
**Workspace:** `G:\codex\ai_builder_grok_build_monitor_ui`

Own only `ui_next/app/page.tsx`.

The RUN PULSE implementation currently derives `terminalBlock` by searching backwards for any `failed` or `blocked` event. That violates the contract: a terminal block may appear only when the **newest overall actual event** is `completed`, `failed`, or `blocked`; it must not surface an older terminal event after newer activity.

Make the smallest correction. Do not change CSS or any other behavior/file. Run `git diff --check` and report the exact diff. Do not commit.
