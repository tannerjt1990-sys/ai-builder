# Grok packet — durable run identity v1.2

Implement `PANEL_CONTRACT_v1_2.md` exactly.

## Scope

- Repository: `G:\codex\ai_builder_foreman_escalation`
- Contract: `panel-contract-v1.2`; Charter `1.2.0`
- Allowed files: `builder.py`, `panel.py`, `tests/test_builder.py`, `tests/test_panel.py`
- Protect all other files. Do not add dependencies. Do not change provider routing, Cloud Lock policy, plan manifests, or UI files.

## Required behavior

1. Add optional `--run-id` CLI support to `builder.py` for plan/build/review execution paths.
2. Validate the exact ID format in v1.2.
3. Thread the supplied ID into run creation instead of generating a second timestamp ID.
4. Safely reject a preexisting run directory unless it is the empty/panel-log-only directory prepared by `panel.py`; never overwrite builder artifacts.
5. In `panel.py`, use the generated panel `job_id` as the builder run ID by passing exactly one `--run-id <job_id>` in bounded argv.
6. Preserve no-shell subprocess safety and single-flight behavior.
7. Add focused tests for parser/validation/collision and for panel argv job-ID propagation.

## Verification

Run:

```text
python -m unittest tests.test_builder -v
python -m unittest tests.test_panel -v
python -m unittest discover -s tests -v
```

Report only actual commands/results, changed files, and blockers.
