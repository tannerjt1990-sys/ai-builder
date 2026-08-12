# AI Builder Panel — Shared Contract v1.3

**Status:** FROZEN AMENDMENT
**Supersedes:** `PANEL_CONTRACT_v1_2.md` only where this document conflicts
**Authority:** Product-owner-approved Control Panel build; Master Build Charter v1.2
**Date frozen:** 2026-08-11

All worker packets for this slice must name `panel-contract-v1.3`.

## Durable message inbox

### `POST /api/runs/<run_id>/messages`

Body:

```json
{"text":"Check the current test failure.","recipient":"ollama"}
```

- `run_id` must be the current active panel/builder job ID.
- `text` is 1–1000 non-whitespace characters.
- `recipient` defaults to `foreman`; allowed values are `foreman`, `ollama`, `codex`, `grok`, `claude`.
- The backend appends one `type: "message"`, `phase: "control"`, `worker: "user"`, `status: "queued"` event to that run's `events.jsonl`.
- The backend also appends the exact queue envelope to `control_inbox.jsonl` in the same run directory.
- Success: `202 {"message_id":"<uuid>","status":"queued"}`.
- No active/mismatched run: `409 {"error":"run is not active; message was not queued"}`.
- Invalid body/recipient: `400` with the standard error shape.

`queued` means durable receipt by the foreman inbox only. It does **not** claim that the named worker has read, accepted, or executed the message. Those are future worker-authored events.

## Capabilities amendment

While a run is active, `ask_worker: true` means the durable queue is available. Its UI label is **Queue message** and its helper text must state “queued for the next safe worker checkpoint.” It must never state “sent to” or “received by” a worker.

## Composer UI

- A selected active run shows recipient selector, text input, and Queue message button.
- Send only uses the endpoint above; on success it clears the input and waits for the persisted event poll to render the message.
- On failure the input is retained and an explicit retry is available.
- The event stream remains the only source for displayed messages. No optimistic chat bubbles.

## Verification

1. Backend tests: success persistence, invalid recipient/text, inactive/mismatched run rejection, exact event/inbox content.
2. React production build.
3. Live local API smoke: queue one message during an active local-only run and prove it appears in both JSONL files with the same message ID.
4. Browser composer interaction proof remains mandatory before final grade.
