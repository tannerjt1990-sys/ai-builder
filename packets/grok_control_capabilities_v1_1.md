# Grok packet — control capabilities v1.1

Implement exactly the first backend slice of `PANEL_CONTRACT_v1_1.md`.

## Scope and ownership

- Repository: `G:\codex\ai_builder_foreman_escalation`
- Contract: `panel-contract-v1.1`, Charter `1.2.0`
- Allowed files: `panel.py`, `tests/test_panel.py`
- Protect every other file. Do not add dependencies. Do not use external APIs or change provider configuration.

## Goal

Add `GET /api/jobs/current/capabilities` with real backend-derived action availability. It must never imply that an unsupported control works.

### Required response shape

```json
{
  "job_id": "<active job id or null>",
  "actions": {
    "pause": false,
    "resume": false,
    "stop": true,
    "replan": false,
    "grade_now": false,
    "ask_worker": false
  },
  "reasons": {
    "pause": "active CLI does not support cooperative pause",
    "resume": "active CLI does not support cooperative pause",
    "replan": "replan dispatch is not implemented yet",
    "grade_now": "no governed grade packet is active",
    "ask_worker": "durable worker inbox is not implemented yet"
  }
}
```

When there is no active job, `job_id` is null and `stop` is false with a clear reason. Keep any unsupported action false. Do not pretend pause/resume/replan/grade/ask are operational.

## Test requirements

Add focused unit coverage for the endpoint/capability derivation in `tests/test_panel.py`, including idle and active job behavior. Preserve the panel error-shape invariant. Run:

```text
python -m unittest tests.test_panel -v
python -m unittest discover -s tests -v
```

Report changed files, actual command results, and blockers only.
