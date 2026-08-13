# GROK ESCALATION PACKET — Plan Intake visual tokens recovery v1

- **Packet ID:** `grok-plan-intake-visual-tokens-recovery-v1`
- **Plan ID:** `b552b498-f28a-4bf7-aec1-5e7081c3bc50`
- **Contract:** `PLAN_INTAKE_SLICE_CONTRACT_v1.md`
- **Charter:** `MASTER_BUILD_CHARTER_v1_2.md`
- **Escalated from:** `qwen-plan-intake-visual-tokens-v1`
- **Qwen evidence:** attempt one made a malformed unsafe stylesheet patch; attempt two emitted invalid JSON before reading or changing a file. Neither result is accepted.
- **Workspace:** `G:\codex\ai_builder_grok_plan_intake_visuals_recovery`
- **Repository identity:** `48df92f686b64cdb8585b84d7c475974bfa397d33a01328682873e9058967e99`

## Goal

Complete exactly the original one-file visual-token task Qwen could not finish:

1. Read `ui_next/app/styles.css`.
2. Change only its existing `:root` visual-token values:
   - main canvas `--paper` is `#181818`;
   - offset panel `--panel` is `#221F20`;
   - light text remains readable (`--ink` stays `#f2f2ee` or equivalent light value);
   - UI/content font stack begins `Inter`, then `Segoe UI`;
   - metadata monospace stack begins `Inter`, then `Segoe UI`, while the existing selectors still decide where metadata uses it.
3. Preserve every selector, responsive rule, reduced-motion fallback, layout rule, and all content.
4. Run `git diff -- ui_next/app/styles.css`.

## Strict ownership

You may edit only:

```text
ui_next/app/styles.css
```

Do not modify dependencies, lockfiles, components, backend code, tests, or any other file. Do not create files. Do not use the web.

## Acceptance evidence

- `git diff --check` passes.
- Only `ui_next/app/styles.css` is modified.
- The exact color/font changes above are present.
- The stylesheet remains syntactically valid/minimally well formed.
- Report the exact commands, file changed, and any blocker. Do not commit; Codex will verify and integrate.
