const API = "http://127.0.0.1:8765";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, init);
  const contentType = response.headers.get("content-type") ?? "";
  const body = contentType.includes("application/json") ? await response.json() : await response.text();
  if (!response.ok) throw new Error(typeof body === "string" ? body : body.error ?? "Request failed");
  return body as T;
}

export type Run = { run_id: string; status: string; created_at: string | null; task: string; selected_lead: string | null; final_plan_valid: boolean; has_grade: boolean; has_events: boolean; incomplete: boolean };
export type JobEvent = { time: string; job_id: string; type: string; phase: string; worker: string; status: string; message: string; recipient?: string; message_id?: string; artifact?: string; score?: number; verdict?: string; command?: string; exit_code?: number };
export type ActiveJob = { job_id: string; kind: string; repo: string; plan_id?: string; status: "running" | "completed" | "failed"; exit_code?: number | null; started_at: string };

export const getRuns = () => request<Run[]>("/api/runs");
export const getRun = (id: string) => request<Record<string, unknown>>(`/api/runs/${encodeURIComponent(id)}`);
export const getEvents = (id: string, after: number) => request<{ events: JobEvent[]; total: number }>(`/api/runs/${encodeURIComponent(id)}/events?after=${after}`);
export const getArtifact = (id: string, name: string) => request<string>(`/api/runs/${encodeURIComponent(id)}/artifacts/${encodeURIComponent(name)}`);
export const getJobCurrent = () => request<{ job: ActiveJob | null }>("/api/jobs/current");
export type ControlAction = "pause" | "resume" | "stop" | "replan" | "grade_now" | "ask_worker";
export type Capabilities = {
  job_id: string | null;
  actions: Record<ControlAction, boolean>;
  reasons: Partial<Record<ControlAction, string>>;
};
export const getCapabilities = () => request<Capabilities>("/api/jobs/current/capabilities");
export const postPlan = (body: { task: string; repo: string; lead: string }) => request<{ job_id: string; status: string }>("/api/plan", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const postBuild = (body: { plan_id: string; repo: string }) => request<{ job_id: string; status: string; plan_id: string }>("/api/build", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const deleteJob = () => request<{ cancelled: boolean; job_id: string }>("/api/jobs/current", { method: "DELETE" });
export const postControl = (action: string) => request<{ status: string }>("/api/control", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ action }) });
export const postRunMessage = (runId: string, body: { text: string; recipient: string }) => request<{ message_id: string; status: "queued" }>(`/api/runs/${encodeURIComponent(runId)}/messages`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
export const getJobLog = () => request<{ log: string }>("/api/jobs/current/log");
export type Settings = { cloud_lock: boolean; cloud_spend_mode: string; providers: Record<string, string> };
export type WorkerProfile = { worker: string; attempts: number; verified_completions: number; blocked: number; local_completion_rate: number | null; escalations: Record<string, number> };
export const getSettings = () => request<Settings>("/api/settings");
export const getWorkerProfile = (worker: string) => request<WorkerProfile>(`/api/memory/profiles/${encodeURIComponent(worker)}`);
export const setCloudLock = (enabled: boolean) => request<Settings>("/api/settings/cloud-lock", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ enabled }) });
