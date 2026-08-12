# Local Worker Safety and Quality Policy v1

## Packet ownership

- A worker receives one packet at a time.
- Every packet names its owned read paths, editable paths, allowed commands, and required successful checks.
- Two pending packets may not own the same editable path.
- The next packet dispatches automatically only after the current packet completes and independent verification passes.

## Verification gate

- Every worker action is written to JSONL with the actual request and result.
- Every edit is checked immediately for repository containment, packet ownership, and a non-empty resulting file.
- Completion requires the actual required command exit codes, changed-file ownership checks, and the packet's required full test command.
- A packet can require proof that specific files were read and that a named test command genuinely failed before repair.
- A worker's written claim never substitutes for a command result, Git diff, or verification record.

## Destructive actions

- Delete, remove, move, rename, and write actions are unavailable to the local worker.
- Removing existing file content or emptying a file changes state to `WAITING_FOR_INPUT`; it cannot proceed without explicit human approval.
- Shell chaining, redirection, and non-allowlisted commands are blocked.

## UI quality gate

Before a UI packet can advance, its owner must provide real interaction evidence:

- no overlapping controls, accidental overlay, empty orphaned chat thread, or clipped content;
- normal chronological chat flow after send, reload, error, and retry;
- every visible control is clickable and has a clear empty/loading/error state;
- desktop and narrow-window checks are performed from the actual rendered interface.

Cloud Lock remains authoritative. Independent Grok review can be added only after Cloud Lock is deliberately disabled.
