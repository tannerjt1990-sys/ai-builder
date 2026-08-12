# AI Builder Panel — Shared Contract v1.1

**Status:** FROZEN AMENDMENT
**Supersedes:** `PANEL_CONTRACT_v1.md` only where this document conflicts
**Authority:** Product-owner-approved Control Panel build; Master Build Charter v1.2
**Date frozen:** 2026-08-11

Every implementation packet must name `panel-contract-v1.1` and must not overlap another packet's owned files.

## 1. Real command-stream amendment

The event schema remains append-only JSONL. `worker` additionally permits `user`; user messages are never fabricated by the UI.

```json
{
  "time": "2026-08-11T22:20:00",
  "job_id": "<run_id>",
  "type": "message",
  "phase": "control",
  "worker": "user",
  "status": "queued",
  "message": "Ask Qwen to stop changing frontend files",
  "recipient": "ollama",
  "message_id": "<uuid>"
}
```

`queued` means only that the backend durably wrote the request. It does **not** mean a worker received or obeyed it. A worker acknowledgement is a separate persisted event.

## 2. Added API endpoints

### `GET /api/jobs/current/capabilities`

Returns backend-derived, not UI-invented, capabilities.

```json
{
  "job_id": "...",
  "actions": {
    "pause": false,
    "resume": false,
    "stop": true,
    "replan": true,
    "grade_now": false,
    "ask_worker": true
  },
  "reasons": {"pause": "active CLI does not support cooperative pause"}
}
```

The UI must disable unavailable controls and display the backend reason. It must never send a request for a disabled capability.

### `POST /api/runs/<run_id>/messages`

Body: `{ "text": string[1-1000], "recipient"?: "foreman"|"ollama"|"codex"|"grok"|"claude" }`

- Validates the run id and text.
- Writes the user event and a matching envelope to the run's durable control inbox.
- Returns `202 {"message_id":"...","status":"queued"}`.
- If the run is not active, returns `409 {"error":"run is not active; message was not queued"}`.
- A send failure is explicit; the UI may offer a retry using the original text only.

### `POST /api/jobs/current/control`

Body: `{ "action": "pause"|"resume"|"replan"|"grade_now" }`

The backend is authoritative. Unsupported actions return `409` with a plain reason; no UI state changes as if the command succeeded. `stop` continues to use `DELETE /api/jobs/current`.

## 3. Control semantics

- **Pause/resume:** enabled only when the active worker runtime advertises a cooperative checkpoint mechanism.
- **Replan:** enabled only from a durable saved plan with its repository identity intact; it creates a fresh plan job, never mutates the old plan.
- **Grade now:** enabled only when a governed grade packet exists and its provider is permitted by Cloud Lock and the Charter.
- **Ask worker:** queues a durable user message. Workers may consume it only at a safe checkpoint and must emit an acknowledgement or blocker event.
- **Cloud Lock:** remains a physical backend dispatch guard; toggling it never retroactively starts a provider.

## 4. UI behavior

The chat composer requires a selected active run. It renders persisted `user`, `foreman`, and worker events in one chronological stream. It shows queued, acknowledged, failed, and blocked states from events only.

The raw log panel remains separate. Long messages may collapse visually, but their full plain text must remain available through an accessible detail control. Every new keyboard-focusable control has a visible `:focus-visible` state.

## 5. Verification gate

For any packet touching these APIs or the composer:

1. Unit-test success, validation failure, inactive-run rejection, and Cloud-Lock rejection where applicable.
2. Run the production React build.
3. Browser-test the enabled and disabled control states, text send, failure/retry, and resize behavior.
4. Record changed files, exact commands, and results in the packet handoff before dependent work begins.
