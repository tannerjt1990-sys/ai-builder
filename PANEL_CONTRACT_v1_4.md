# Panel Contract v1.4.0 — Builder Memory Profile

**Status:** frozen before implementation
**Extends:** Panel Contract v1.3

## Endpoint

`GET /api/memory/profiles/<worker>`

- `worker` must be one of `ollama`, `grok`, `codex`, or `claude`.
- Response is read-only and derived from `.builder_state/memory/outcomes.jsonl`.
- No model call, provider call, file mutation, task dispatch, or score inference.

```json
{
  "worker": "ollama",
  "attempts": 0,
  "verified_completions": 0,
  "blocked": 0,
  "local_completion_rate": null,
  "escalations": {}
}
```

`local_completion_rate` is `null` until at least one valid terminal outcome
exists. The panel must render that as “No verified outcomes yet,” not `0%`.

## UI rendering

The evidence panel may show the factual fields above for Qwen Local. It must not
render invented domain scores, a projected trend, or a claim that memory changed
model weights.
