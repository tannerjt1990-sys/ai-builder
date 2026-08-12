export type WorkerStatus = "pending" | "working" | "completed" | "failed" | "stalled";

export type WorkerEvent = {
  worker: string;
  status: string;
  time: string;
};

export function deriveWorkerStatus(events: WorkerEvent[], worker: string, now = Date.now()): WorkerStatus {
  const forWorker = events.filter((e) => e.worker === worker);
  if (forWorker.length === 0) return "pending";

  let latest = forWorker[0];
  for (let i = 1; i < forWorker.length; i++) {
    if (Date.parse(forWorker[i].time) >= Date.parse(latest.time)) {
      latest = forWorker[i];
    }
  }

  if (latest.status === "completed") return "completed";
  if (latest.status === "failed" || latest.status === "blocked") return "failed";

  const ageMs = now - Date.parse(latest.time);
  if (ageMs <= 30_000) return "working";
  return "stalled";
}
