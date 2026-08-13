# AI Builder Master Build Charter v1.2.0

This is the active Charter for all new plans and packets. It incorporates the
product-blueprint, frozen-contract, isolated-worktree, evidence-gate, safe-change,
test-first, responsive UI, registry, role, and audit requirements in
`MASTER_BUILD_CHARTER_v1_1.md`, with the following controlling escalation policy.

## Verified escalation ladder

Every packet begins with the cheapest capable available worker and preserves its
exact plan ID, frozen contract, owned files, diff, commands, test output, blocker
evidence, and remaining acceptance criteria throughout the handoff.

1. **Qwen Local** — first choice for bounded implementation, repetitive work,
   tests, responsive fixes, lint/type errors, and straightforward bugs.
2. **Grok Build** — fast cloud implementation specialist receives the same
   blocked packet when Qwen has evidence-backed failure and Cloud Lock permits it.
3. **Codex Foreman takeover** — Codex directly owns and repairs the exact packet
   if Grok is unavailable or cannot verify it.
4. **Claude rescue** — Claude is consulted or assigned only for a proven hard
   blocker, architecture correction, deep debugging, or difficult integration.
5. **External paid API/model** — disabled by default; it requires explicit human
   approval, documented justification, and a bounded packet.

Never skip a rung merely for convenience. If a worker is unavailable, the
Foreman chooses the next available worker and records why. Escalation never
widens ownership, weakens sandboxing, changes approval rules, discards prior
work, or restarts the feature from scratch. After repair, the original failed
test and relevant regression checks must pass before the packet advances.

No worker-written claim can mark a packet passed. A blocked packet remains
visible with evidence and a next owner; no task may be silently dropped.
