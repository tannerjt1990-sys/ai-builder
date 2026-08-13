import { describe, expect, it } from "vitest";
import { deriveWorkerStatus } from "./workerState";

const now = Date.parse("2026-08-11T20:00:00Z");

describe("deriveWorkerStatus", () => {
  it("keeps unseen workers pending", () => expect(deriveWorkerStatus([], "ollama", now)).toBe("pending"));
  it("marks active workers working", () => expect(deriveWorkerStatus([{ worker: "ollama", status: "started", time: "2026-08-11T19:59:45Z" }], "ollama", now)).toBe("working"));
  it("marks terminal statuses honestly", () => {
    expect(deriveWorkerStatus([{ worker: "grok", status: "completed", time: "2026-08-11T19:59:45Z" }], "grok", now)).toBe("completed");
    expect(deriveWorkerStatus([{ worker: "grok", status: "failed", time: "2026-08-11T19:59:45Z" }], "grok", now)).toBe("failed");
  });
  it("marks a non-terminal event older than thirty seconds stalled", () => expect(deriveWorkerStatus([{ worker: "codex", status: "started", time: "2026-08-11T19:59:00Z" }], "codex", now)).toBe("stalled"));
  it("treats an event without a valid timestamp as stalled instead of pretending it is active", () => expect(deriveWorkerStatus([{ worker: "ollama", status: "started", time: "not-a-time" }], "ollama", now)).toBe("stalled"));
  it("uses the latest event for the named worker only", () => expect(deriveWorkerStatus([{ worker: "ollama", status: "completed", time: "2026-08-11T19:59:00Z" }, { worker: "ollama", status: "started", time: "2026-08-11T19:59:45Z" }, { worker: "grok", status: "failed", time: "2026-08-11T19:59:59Z" }], "ollama", now)).toBe("working"));
});
