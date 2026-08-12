# Grok packet — durable message inbox v1.3

Implement `PANEL_CONTRACT_v1_3.md` exactly.

## Scope

- Repository: `G:\codex\ai_builder_foreman_escalation`
- Contract: `panel-contract-v1.3`; Charter `1.2.0`
- Allowed files: `panel.py`, `tests/test_panel.py`, `ui/src/api.ts`, `ui/src/main.tsx`
- Protect all other files. No dependencies, provider changes, CSS edits, or fake timers.

## Required behavior

1. Add the validated durable `POST /api/runs/<run_id>/messages` endpoint and queue event/inbox writes exactly as v1.3 defines.
2. Set `ask_worker` capability true only for an active matching run and describe it as a durable queue, never delivery.
3. Add the typed frontend request and a compact composer with recipient selection, retained text on error, and no optimistic event insertion.
4. The current Ask worker control must not invoke the old unavailable control endpoint. Replace it with the real queue/composer flow while keeping all unavailable controls disabled from backend data.
5. Add focused backend tests for success persistence and all listed error paths.

## Verification

Run:

```text
python -m unittest tests.test_panel -v
python -m unittest discover -s tests -v
```

Run `npm run build` from `ui`.

Report exact commands/results, changed files, and blockers only.
