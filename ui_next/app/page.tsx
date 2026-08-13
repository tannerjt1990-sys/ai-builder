"use client";

import { AnimatePresence, MotionConfig, motion, useReducedMotion } from "framer-motion";
import { FormEvent, ReactNode, useEffect, useMemo, useRef, useState } from "react";

type Run = {
  run_id: string;
  status: string;
  created_at: string | null;
  task: string;
  selected_lead: string | null;
  final_plan_valid: boolean;
  has_grade: boolean;
  incomplete?: boolean;
};
type Event = {
  time: string;
  job_id: string;
  type: string;
  phase: string;
  worker: string;
  status: string;
  message: string;
  recipient?: string;
  message_id?: string;
  score?: number;
  verdict?: string;
};
type ActiveJob = { job_id: string; status: "running" | "completed" | "failed"; kind: string; started_at: string };
type Capabilities = { job_id: string | null; actions: { stop: boolean; ask_worker: boolean }; reasons: Partial<Record<"stop" | "ask_worker", string>> };
type Settings = { cloud_lock: boolean; providers: Record<string, string> };
type WorkerProfile = { worker: string; attempts: number; verified_completions: number; blocked: number; local_completion_rate: number | null; escalations: Record<string, number> };
type Project = { path: string; label: string; last_used_at: string };
type Lead = "auto" | "codex" | "ollama" | "grok" | "claude";
/** Read-only plan payload from GET /api/runs/{run_id}/plan only. Never inferred from events or run detail. */
type RunPlan = {
  run_id: string;
  plan_id: string;
  repo: string;
  task: string;
  selected_lead: string;
  status: string;
  created_at: string;
  final_plan_valid: boolean;
  buildable: boolean;
  final_plan: string;
};

const TASK_MAX = 2000;
const LEAD_OPTIONS: { value: Lead; label: string }[] = [
  { value: "auto", label: "Auto" },
  { value: "codex", label: "Codex" },
  { value: "ollama", label: "Qwen" },
  { value: "grok", label: "Grok" },
  { value: "claude", label: "Claude" },
];

const workers: Record<string, string> = {
  foreman: "FOREMAN",
  ollama: "QWEN LOCAL",
  codex: "CODEX",
  grok: "GROK",
  claude: "CLAUDE",
  user: "YOU",
};

/** Workers listed in RUN PULSE — fixed set from the build-monitor contract. */
const PULSE_WORKERS = ["foreman", "ollama", "codex", "grok", "claude"] as const;

/** True when an event is actual verification / test / grade evidence. */
function isCheckEvent(event: Event): boolean {
  const phase = (event.phase ?? "").toLowerCase();
  const type = (event.type ?? "").toLowerCase();
  const message = (event.message ?? "").toLowerCase();
  if (type === "grade") return true;
  if (phase === "verification" || phase === "grading" || phase.includes("test") || phase.includes("verif") || phase.includes("grade")) return true;
  if (type.includes("verif") || type.includes("test") || type.includes("grade")) return true;
  return /\b(verification|verify|verified|test|tests|testing|grade|grading|grader)\b/.test(message);
}

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  const body = await response.json().catch(() => ({ error: "Invalid server response" }));
  if (!response.ok) throw new Error(body.error ?? "Request failed");
  return body as T;
}

function conciseTime(value: string | null): string {
  if (!value) return "unknown";
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? value : parsed.toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
}

function eventTime(value: string): string {
  const parsed = new Date(value);
  return Number.isNaN(parsed.valueOf()) ? "" : parsed.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
}

function inlineText(value: string): ReactNode[] {
  return value.split(/(\*\*[^*]+\*\*)/g).filter(Boolean).map((part, index) =>
    part.startsWith("**") && part.endsWith("**")
      ? <strong key={index}>{part.slice(2, -2)}</strong>
      : part,
  );
}

const RAIL_FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

function railFocusables(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(RAIL_FOCUSABLE)).filter((el) => el.offsetParent !== null);
}

function MessageBody({ text }: { text: string }) {
  const normalized = text.replace(/\r/g, "").replace(/\s*#{1,3}\s+/g, "\n");
  const lines = normalized.split("\n").filter((line, index, values) => line.trim() || (index > 0 && values[index - 1].trim()));
  return <div className="message-copy">{lines.map((line, index) => {
    const heading = line.match(/^#{1,3}\s+(.+)$/);
    const bullet = line.match(/^[-*]\s+(.+)$/);
    const numbered = line.match(/^\d+[.)]\s+(.+)$/);
    const content = heading?.[1] ?? (bullet || numbered ? `— ${(bullet ?? numbered)![1]}` : line);
    return <p key={index}>{inlineText(content)}</p>;
  })}</div>;
}

export default function CommandCenter() {
  const reduceMotion = useReducedMotion();
  const [runs, setRuns] = useState<Run[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [events, setEvents] = useState<Event[]>([]);
  const [eventOffset, setEventOffset] = useState(0);
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [job, setJob] = useState<ActiveJob | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [qwenProfile, setQwenProfile] = useState<WorkerProfile | null>(null);
  const [composer, setComposer] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [pulseOpen, setPulseOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [planOpen, setPlanOpen] = useState(false);
  const [projects, setProjects] = useState<Project[]>([]);
  const [planRepo, setPlanRepo] = useState("");
  const [planTask, setPlanTask] = useState("");
  const [planLead, setPlanLead] = useState<Lead>("auto");
  const [planSubmitting, setPlanSubmitting] = useState(false);
  const [planError, setPlanError] = useState("");
  const [reviewOpen, setReviewOpen] = useState(false);
  const [reviewPlan, setReviewPlan] = useState<RunPlan | null>(null);
  const [reviewLoading, setReviewLoading] = useState(false);
  const [reviewError, setReviewError] = useState("");
  const [buildSubmitting, setBuildSubmitting] = useState(false);
  const streamRef = useRef<HTMLDivElement>(null);
  const railRef = useRef<HTMLElement>(null);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const sidebarWasOpen = useRef(false);
  const planOpenRef = useRef(false);
  const reviewOpenRef = useRef(false);

  const selectedRun = useMemo(() => runs.find((run) => run.run_id === selectedId) ?? null, [runs, selectedId]);
  const canMessage = Boolean(selectedId && selectedId === capabilities?.job_id && capabilities.actions.ask_worker);
  const canStop = Boolean(capabilities?.actions.stop);
  const currentGrade = useMemo(() => [...events].reverse().find((event) => event.type === "grade" && event.score !== undefined), [events]);
  /** Newest real event per pulse worker — derived only from selected-run events in client state. */
  const pulseWorkers = useMemo(() => PULSE_WORKERS.map((worker) => {
    const latest = [...events].reverse().find((entry) => entry.worker === worker) ?? null;
    return { worker, latest };
  }), [events]);
  /** Recent checks: only events whose phase/type/message indicate verification, test, or grade. */
  const pulseChecks = useMemo(() => {
    const matched = events.filter(isCheckEvent);
    return matched.slice(-12).reverse();
  }, [events]);
  const latestPulseEvent = useMemo(() => events.length ? events[events.length - 1] : null, [events]);
  const terminalBlock = useMemo(() => {
    // Only the newest overall event may surface a terminal block (contract: completed/failed/blocked).
    const newest = events.length ? events[events.length - 1] : null;
    if (!newest) return null;
    if (newest.status === "completed" || newest.status === "failed" || newest.status === "blocked") return newest;
    return null;
  }, [events]);
  const canPlan = Boolean(planRepo.trim() && planTask.trim() && !planSubmitting);
  const canReview = Boolean(selectedRun?.final_plan_valid);
  const canApproveBuild = Boolean(reviewPlan?.buildable && !buildSubmitting && !reviewLoading);
  const savedProjectValue = projects.some((project) => project.path === planRepo) ? planRepo : "";
  const taskLength = planTask.length;
  const taskValidation = taskLength > TASK_MAX
    ? `Task must be at most ${TASK_MAX} characters.`
    : `${taskLength}/${TASK_MAX}`;

  const movement = reduceMotion ? { duration: 0 } : { type: "spring" as const, stiffness: 360, damping: 32, mass: 0.7 };

  async function refreshRuns() {
    try {
      const next = await api<Run[]>("/api/runs");
      // Older panel processes may still expose internal state folders while a
      // launcher is running.  Hide those manifest-less entries here as a
      // second guard so the command center never opens a fake blank thread.
      const governed = next.filter((run) => !run.incomplete);
      setRuns(governed);
      setSelectedId((current) => current ?? governed[0]?.run_id ?? null);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not load conversations"); }
  }

  async function refreshState() {
    try {
      const [nextJob, nextCapabilities, nextSettings] = await Promise.all([
        api<{ job: ActiveJob | null }>("/api/jobs/current"),
        api<Capabilities>("/api/jobs/current/capabilities"),
        api<Settings>("/api/settings"),
      ]);
      setJob(nextJob.job); setCapabilities(nextCapabilities); setSettings(nextSettings);
      if (nextJob.job?.status === "running") setSelectedId(nextJob.job.job_id);
      try {
        setQwenProfile(await api<WorkerProfile>("/api/memory/profiles/ollama"));
      } catch {
        setQwenProfile(null);
      }
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not refresh command center state"); }
  }

  async function refreshProjects() {
    try {
      const data = await api<{ projects: Project[] }>("/api/projects");
      setProjects(Array.isArray(data.projects) ? data.projects : []);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not load saved projects");
    }
  }

  useEffect(() => { void refreshRuns(); void refreshState(); void refreshProjects(); }, []);
  useEffect(() => {
    const timer = window.setInterval(() => { void refreshRuns(); void refreshState(); }, job?.status === "running" ? 5000 : 30000);
    return () => window.clearInterval(timer);
  }, [job?.status]);

  useEffect(() => {
    if (!selectedId) return;
    setEvents([]); setEventOffset(0); setDetail(null);
    void api<Record<string, unknown>>(`/api/runs/${encodeURIComponent(selectedId)}`).then(setDetail).catch((cause: Error) => setError(cause.message));
  }, [selectedId]);

  useEffect(() => {
    if (!selectedId) return;
    let active = true;
    const poll = async () => {
      try {
        const data = await api<{ events: Event[]; total: number }>(`/api/runs/${encodeURIComponent(selectedId)}/events?after=${eventOffset}`);
        if (!active || data.events.length === 0) return;
        setEvents((current) => [...current, ...data.events]); setEventOffset(data.total);
      } catch (cause) { if (active) setError(cause instanceof Error ? cause.message : "Could not load command stream"); }
    };
    void poll();
    const timer = window.setInterval(poll, job?.status === "running" ? 2000 : 30000);
    return () => { active = false; window.clearInterval(timer); };
  }, [selectedId, eventOffset, job?.status]);

  useEffect(() => {
    streamRef.current?.scrollTo({ top: streamRef.current.scrollHeight, behavior: reduceMotion ? "auto" : "smooth" });
  }, [events, reduceMotion]);

  // Drop a loaded review if the selected run changes under it (e.g. active job takeover).
  useEffect(() => {
    if (!reviewOpenRef.current || !reviewPlan) return;
    if (selectedId !== reviewPlan.run_id) closeReview();
  }, [selectedId, reviewPlan]);

  // RUN PULSE requires a selected run; close when selection is cleared.
  useEffect(() => {
    if (!selectedId) setPulseOpen(false);
  }, [selectedId]);

  useEffect(() => {
    if (!sidebarOpen) return;
    const html = document.documentElement;
    const body = document.body;
    const prevHtmlOverflow = html.style.overflow;
    const prevBodyOverflow = body.style.overflow;
    html.style.overflow = "hidden";
    body.style.overflow = "hidden";
    return () => {
      html.style.overflow = prevHtmlOverflow;
      body.style.overflow = prevBodyOverflow;
    };
  }, [sidebarOpen]);

  useEffect(() => {
    if (sidebarOpen) {
      sidebarWasOpen.current = true;
      return;
    }
    if (!sidebarWasOpen.current) return;
    sidebarWasOpen.current = false;
    if (!planOpen && !reviewOpen && !pulseOpen && !detailsOpen) menuButtonRef.current?.focus();
  }, [sidebarOpen, planOpen, reviewOpen, pulseOpen, detailsOpen]);

  useEffect(() => {
    if (!sidebarOpen) return;
    const rail = railRef.current;
    if (!rail) return;
    const closeButton = rail.querySelector<HTMLElement>(".close-rail");
    (closeButton ?? railFocusables(rail)[0])?.focus();
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        if (planOpen || reviewOpen || pulseOpen || detailsOpen) return;
        event.preventDefault();
        setSidebarOpen(false);
        return;
      }
      if (event.key !== "Tab") return;
      const items = railFocusables(rail);
      if (!items.length) { event.preventDefault(); return; }
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement as HTMLElement | null;
      if (event.shiftKey && (active === first || !rail.contains(active))) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && (active === last || !rail.contains(active))) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [sidebarOpen, planOpen, reviewOpen, pulseOpen, detailsOpen]);

  async function sendMessage(event: FormEvent) {
    event.preventDefault();
    const text = composer.trim();
    if (!text) return;
    if (!canMessage || !selectedId) {
      setError(capabilities?.reasons.ask_worker ?? "Start an active run before sending a command.");
      return;
    }
    try {
      const recipient = text.toLowerCase().startsWith("/ask qwen") ? "ollama" : "foreman";
      const message = text.toLowerCase().startsWith("/ask qwen") ? text.replace(/^\/ask qwen\s*/i, "") : text;
      if (!message.trim()) { setError("Write an instruction after /ask qwen."); return; }
      const result = await api<{ message_id: string }>(`/api/runs/${encodeURIComponent(selectedId)}/messages`, {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: message, recipient }),
      });
      setComposer(""); setCommandOpen(false); setNotice(`SENT ${result.message_id.slice(0, 8)} · the local crew is responding in this chat`);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not queue instruction"); }
  }

  async function stopRun() {
    if (!canStop) { setError(capabilities?.reasons.stop ?? "No active run to stop."); return; }
    try {
      const value = await api<{ job_id: string }>("/api/jobs/current", { method: "DELETE" });
      setNotice(`STOPPED ${value.job_id}`); setCommandOpen(false); await refreshState();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not stop the active run"); }
  }

  function chooseRun(runId: string) {
    setSelectedId(runId);
    setSidebarOpen(false);
    if (reviewOpenRef.current) closeReview();
  }
  function dismiss() { setError(""); setNotice(""); }

  function openPlan() {
    if (reviewOpenRef.current) closeReview();
    setDetailsOpen(false);
    setPulseOpen(false);
    setSidebarOpen(false);
    planOpenRef.current = true;
    setPlanOpen(true);
    setPlanError("");
    void refreshProjects();
  }

  function openPulse() {
    if (!selectedId) return;
    if (reviewOpenRef.current) closeReview();
    planOpenRef.current = false;
    setPlanOpen(false);
    setDetailsOpen(false);
    setSidebarOpen(false);
    setPulseOpen(true);
  }

  function closePulse() {
    setPulseOpen(false);
  }

  /** Reuse the existing Run Inspector surface — do not duplicate its fields. */
  function openInspectorFromPulse() {
    setPulseOpen(false);
    setDetailsOpen(true);
  }

  function closePlan() {
    planOpenRef.current = false;
    setPlanOpen(false);
    // Keep entered fields so a failed or abandoned attempt can be resumed.
  }

  function closeReview() {
    reviewOpenRef.current = false;
    setReviewOpen(false);
    setReviewPlan(null);
    setReviewError("");
    setReviewLoading(false);
    setBuildSubmitting(false);
  }

  async function openReview() {
    if (!selectedId || !selectedRun?.final_plan_valid) return;
    planOpenRef.current = false;
    setPlanOpen(false);
    setDetailsOpen(false);
    setPulseOpen(false);
    setSidebarOpen(false);
    reviewOpenRef.current = true;
    setReviewOpen(true);
    setReviewPlan(null);
    setReviewError("");
    setBuildSubmitting(false);
    setReviewLoading(true);
    try {
      // Plan body comes only from this endpoint — never from events or run detail.
      const plan = await api<RunPlan>(`/api/runs/${encodeURIComponent(selectedId)}/plan`);
      if (!reviewOpenRef.current) return;
      setReviewPlan(plan);
    } catch (cause) {
      if (!reviewOpenRef.current) return;
      setReviewError(cause instanceof Error ? cause.message : "Could not load plan");
    } finally {
      if (reviewOpenRef.current) setReviewLoading(false);
    }
  }

  async function approveAndBuild() {
    if (!reviewPlan?.buildable || buildSubmitting) return;
    setBuildSubmitting(true);
    setReviewError("");
    try {
      const result = await api<{ job_id: string; status: string }>("/api/build", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ repo: reviewPlan.repo, plan_id: reviewPlan.plan_id }),
      });
      reviewOpenRef.current = false;
      setReviewOpen(false);
      setReviewPlan(null);
      setReviewError("");
      setError("");
      setSelectedId(result.job_id);
      setNotice(`BUILD STARTED · ${result.job_id}`);
      await Promise.all([refreshRuns(), refreshState()]);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not start build";
      // Keep drawer and plan text intact; surface the real server error only.
      if (reviewOpenRef.current) setReviewError(message);
      else setError(message);
    } finally {
      setBuildSubmitting(false);
    }
  }

  async function submitPlan(event: FormEvent) {
    event.preventDefault();
    const repo = planRepo.trim();
    const task = planTask.trim();
    if (!repo || !task || planSubmitting) return;
    if (task.length > TASK_MAX) {
      setPlanError(`Task must be at most ${TASK_MAX} characters.`);
      return;
    }
    setPlanSubmitting(true);
    setPlanError("");
    try {
      const result = await api<{ job_id: string; status: string }>("/api/plan", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ repo, task, lead: planLead }),
      });
      planOpenRef.current = false;
      setPlanOpen(false);
      setPlanTask("");
      setPlanError("");
      setError("");
      setSelectedId(result.job_id);
      setNotice(`PLAN QUEUED · ${result.job_id}`);
      await Promise.all([refreshRuns(), refreshState(), refreshProjects()]);
    } catch (cause) {
      const message = cause instanceof Error ? cause.message : "Could not start plan";
      // Preserve fields always. Surface the server error in the drawer when open,
      // otherwise in the main notice strip if the user closed during the request.
      if (planOpenRef.current) setPlanError(message);
      else setError(message);
    } finally {
      setPlanSubmitting(false);
    }
  }

  return <MotionConfig reducedMotion="user"><main className="shell">
    <AnimatePresence>{sidebarOpen && <motion.button className="scrim" type="button" aria-label="Close conversations" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setSidebarOpen(false)} />}</AnimatePresence>

    <motion.aside ref={railRef} className={`conversation-rail ${sidebarOpen ? "is-open" : ""}`} initial={false} role={sidebarOpen ? "dialog" : undefined} aria-modal={sidebarOpen} aria-label="Conversations">
      <div className="rail-top"><div className="wordmark"><span aria-hidden>◼</span><div><b>AI BUILDER</b><small>COMMAND CENTER</small></div></div><button className="icon-button close-rail" onClick={() => setSidebarOpen(false)} aria-label="Close conversations">×</button></div>
      <button className="new-conversation" type="button" onClick={openPlan}><span>+</span> NEW PLAN</button>
      <div className="rail-label"><span>CONVERSATIONS</span><button type="button" onClick={() => void refreshRuns()} aria-label="Refresh conversations">↻</button></div>
      <nav className="conversation-list">{runs.length ? runs.map((run) => <motion.button type="button" layout="position" transition={movement} className={`conversation ${run.run_id === selectedId ? "selected" : ""}`} key={run.run_id} onClick={() => chooseRun(run.run_id)} whileHover={reduceMotion ? undefined : { x: 2 }}>
        <span className={`run-sigil ${run.status}`}>{run.run_id === selectedId ? "◆" : "◇"}</span><span className="conversation-copy"><b>{run.task || "Untitled command"}</b><small>{run.selected_lead ? `${run.selected_lead} · ` : ""}{conciseTime(run.created_at)}</small></span><em>{run.status.replace(/_/g, " ")}</em>
      </motion.button>) : <div className="rail-empty">NO SAVED CONVERSATIONS<br /><span>Your real runs will appear here.</span></div>}</nav>
      <div className="rail-status"><div><span className={settings?.cloud_lock ? "status-dot locked" : "status-dot"}></span><b>{settings?.cloud_lock ? "LOCAL ONLY" : "CLOUD READY"}</b></div><small>{settings?.cloud_lock ? "Cloud dispatch physically blocked" : "Cloud dispatch may follow the charter"}</small></div>
    </motion.aside>

    <section className="workspace">
      <header className="command-header"><div className="header-left"><button className="icon-button mobile-menu" ref={menuButtonRef} type="button" onClick={() => setSidebarOpen(true)} aria-label="Open conversations">☰</button><div><p>SESSION / {job?.status === "running" ? "ACTIVE" : "STANDBY"}</p><h1>{selectedRun?.task || "Select a conversation"}</h1></div></div><div className="header-actions"><button className="plan-trigger" type="button" onClick={openPlan} aria-label="New plan">NEW PLAN</button>{canReview && <button className="review-trigger" type="button" onClick={() => void openReview()} aria-label="Review plan">REVIEW PLAN</button>}<div className="live-indicator"><span className={job?.status === "running" ? "active" : ""}></span>{job?.status === "running" ? "LIVE" : "IDLE"}</div>{selectedId && <button className="pulse-trigger" type="button" onClick={openPulse} aria-label="Open run pulse" aria-expanded={pulseOpen}>RUN PULSE</button>}<button className="details-trigger" type="button" onClick={() => setDetailsOpen(true)} disabled={!selectedId}>RUN INFO <span>→</span></button></div></header>
      <AnimatePresence>{(error || notice) && <motion.div className={`notice ${error ? "error" : ""}`} initial={{ opacity: 0, y: -8 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, y: -8 }}><span>{error || notice}</span><button type="button" onClick={dismiss} aria-label="Dismiss message">×</button></motion.div>}</AnimatePresence>

      <div className="crew-strip">{["foreman", "ollama", "codex", "grok", "claude"].map((worker) => {
        const latest = [...events].reverse().find((entry) => entry.worker === worker);
        const label = latest?.status === "completed" ? "DONE" : latest?.status === "failed" || latest?.status === "blocked" ? "BLOCKED" : latest ? "ACTIVE" : "WAIT";
        return <div className="crew-member" key={worker}><span className={`crew-state ${label.toLowerCase()}`}></span><b>{workers[worker]}</b><small>{label}</small></div>;
      })}</div>

      <div className="chat-frame">
        <div className="chat-heading"><span>/// COMMAND STREAM</span><small>{selectedId ? `RUN ${selectedId}` : "AWAITING RUN"}</small></div>
        <div className="stream" ref={streamRef} aria-live="polite">{events.length ? <AnimatePresence initial={false}>{events.map((entry, index) => <motion.article className={`message ${entry.worker === "user" ? "from-user" : ""}`} key={`${entry.time}-${index}-${entry.message_id ?? ""}`} initial={reduceMotion ? false : { opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.24, ease: "easeOut" }}>
          <div className="message-meta"><span className="speaker">{workers[entry.worker] ?? entry.worker.toUpperCase()}</span><span>{eventTime(entry.time)}</span><span className="message-state">{entry.status}</span></div><MessageBody text={entry.message} />{entry.recipient && <small className="recipient">TO {workers[entry.recipient] ?? entry.recipient.toUpperCase()}</small>}
        </motion.article>)}</AnimatePresence> : <div className="empty-stream"><span>_</span><p>{selectedId ? "NO EVENTS RECORDED FOR THIS RUN" : "SELECT A SAVED RUN TO OPEN ITS REAL COMMAND STREAM"}</p><small>Nothing is simulated here.</small></div>}</div>
        <form className="composer" onSubmit={sendMessage}><div className="prompt-mark">›</div><textarea value={composer} onChange={(event) => { setComposer(event.target.value); if (event.target.value.startsWith("/")) setCommandOpen(true); }} onFocus={() => composer.startsWith("/") && setCommandOpen(true)} placeholder={canMessage ? "Type an instruction or / for commands" : "Start an active run to send a command"} disabled={!canMessage} maxLength={1000} rows={1} aria-label="Command message" />
          <button className="slash-button" type="button" onClick={() => { setCommandOpen((open) => !open); if (!composer) setComposer("/"); }} disabled={!canMessage} aria-label="Open command menu">/</button><button className="send-button" type="submit" disabled={!canMessage || !composer.trim()}>SEND <span>↵</span></button>
          <AnimatePresence>{commandOpen && canMessage && <motion.div className="command-menu" initial={reduceMotion ? false : { opacity: 0, y: 8, scale: 0.98 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={reduceMotion ? undefined : { opacity: 0, y: 6, scale: 0.98 }} transition={{ duration: 0.16 }}><button type="button" onClick={() => { setComposer("/ask qwen "); setCommandOpen(false); }}><b>/ask qwen</b><span>Queue local worker instruction</span></button>{canStop && <button type="button" className="stop-command" onClick={() => void stopRun()}><b>/stop</b><span>Stop the active job</span></button>}<small>Only commands backed by the foreman are shown.</small></motion.div>}</AnimatePresence>
        </form>
        <p className="composer-note">{canMessage ? "REAL CHAT: your message and the local crew's response are saved in this conversation." : (capabilities?.reasons.ask_worker ?? "NO ACTIVE RUN — COMPOSER LOCKED")}</p>
      </div>
    </section>

    <AnimatePresence>{pulseOpen && selectedId && <><motion.button className="pulse-scrim" type="button" aria-label="Close run pulse" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={closePulse} /><motion.aside className="pulse-drawer" initial={reduceMotion ? false : { x: 400 }} animate={{ x: 0 }} exit={reduceMotion ? undefined : { x: 400 }} transition={movement} aria-label="Run pulse" role="dialog" aria-modal="true">
      <div className="drawer-head"><div><p>RUN PULSE</p><h2>Live event summary</h2></div><button className="icon-button" type="button" onClick={closePulse} aria-label="Close run pulse">×</button></div>
      <div className="pulse-body">
        <section className="pulse-summary" aria-label="Latest event">
          <span className="pulse-section-label">Latest</span>
          {latestPulseEvent ? (
            <div className="pulse-latest">
              <div className="pulse-latest-meta">
                <b>{workers[latestPulseEvent.worker] ?? latestPulseEvent.worker.toUpperCase()}</b>
                <span>{eventTime(latestPulseEvent.time) || conciseTime(latestPulseEvent.time)}</span>
              </div>
              <div className="pulse-kv"><span>PHASE</span><em>{latestPulseEvent.phase || "—"}</em></div>
              <div className="pulse-kv"><span>STATUS</span><em className={latestPulseEvent.status === "failed" || latestPulseEvent.status === "blocked" ? "is-terminal-bad" : latestPulseEvent.status === "completed" ? "is-terminal-ok" : ""}>{latestPulseEvent.status || "—"}</em></div>
              <p className="pulse-message">{latestPulseEvent.message || "—"}</p>
            </div>
          ) : (
            <p className="pulse-empty-line">NO EVENT</p>
          )}
          {terminalBlock && (
            <div className="pulse-block-reason" role="status">
              <span>TERMINAL · {terminalBlock.status.toUpperCase()}</span>
              <p>{terminalBlock.message || "No message recorded."}</p>
              <small>{workers[terminalBlock.worker] ?? terminalBlock.worker.toUpperCase()} · {eventTime(terminalBlock.time) || conciseTime(terminalBlock.time)}</small>
            </div>
          )}
        </section>

        <section className="pulse-workers" aria-label="Worker pulse">
          <span className="pulse-section-label">Workers</span>
          <ul className="pulse-worker-list">
            {pulseWorkers.map(({ worker, latest }) => (
              <li className={`pulse-worker ${latest ? "has-event" : "no-event"}`} key={worker}>
                <div className="pulse-worker-head">
                  <b>{workers[worker]}</b>
                  {latest ? (
                    <em className={latest.status === "failed" || latest.status === "blocked" ? "is-terminal-bad" : latest.status === "completed" ? "is-terminal-ok" : ""}>{latest.status || "—"}</em>
                  ) : (
                    <em className="no-event-tag">NO EVENT</em>
                  )}
                </div>
                {latest ? (
                  <div className="pulse-worker-body">
                    <div className="pulse-kv"><span>PHASE</span><em>{latest.phase || "—"}</em></div>
                    <div className="pulse-kv"><span>TIME</span><em>{eventTime(latest.time) || conciseTime(latest.time)}</em></div>
                    <p className="pulse-message">{latest.message || "—"}</p>
                  </div>
                ) : (
                  <p className="pulse-no-event">NO EVENT</p>
                )}
              </li>
            ))}
          </ul>
        </section>

        <section className="pulse-checks" aria-label="Recent checks">
          <span className="pulse-section-label">Recent checks</span>
          {pulseChecks.length ? (
            <ul className="pulse-check-list">
              {pulseChecks.map((entry, index) => (
                <li className="pulse-check" key={`${entry.time}-${entry.type}-${entry.phase}-${index}`}>
                  <div className="pulse-check-meta">
                    <b>{workers[entry.worker] ?? entry.worker.toUpperCase()}</b>
                    <span>{eventTime(entry.time) || conciseTime(entry.time)}</span>
                    <em>{entry.status}</em>
                  </div>
                  <div className="pulse-kv"><span>PHASE</span><em>{entry.phase || "—"}</em></div>
                  <div className="pulse-kv"><span>TYPE</span><em>{entry.type || "—"}</em></div>
                  {entry.score !== undefined && <div className="pulse-kv"><span>SCORE</span><em>{entry.score}{entry.verdict ? ` · ${entry.verdict}` : ""}</em></div>}
                  <p className="pulse-message">{entry.message || "—"}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="pulse-empty-line">No verification event recorded.</p>
          )}
        </section>

        <p className="drawer-note">Structured summary of the command-stream events already loaded for this run. Nothing is simulated.</p>
      </div>
      <div className="pulse-actions">
        <button className="pulse-inspector" type="button" onClick={openInspectorFromPulse}>RUN INSPECTOR <span>→</span></button>
      </div>
    </motion.aside></>}</AnimatePresence>

    <AnimatePresence>{detailsOpen && <><motion.button className="detail-scrim" type="button" aria-label="Close run information" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setDetailsOpen(false)} /><motion.aside className="detail-drawer" initial={reduceMotion ? false : { x: 360 }} animate={{ x: 0 }} exit={reduceMotion ? undefined : { x: 360 }} transition={movement} aria-label="Run information"><div className="drawer-head"><div><p>RUN INSPECTOR</p><h2>Real run state</h2></div><button className="icon-button" onClick={() => setDetailsOpen(false)} aria-label="Close run information">×</button></div><dl><div><dt>RUN ID</dt><dd>{selectedId ?? "—"}</dd></div><div><dt>STATUS</dt><dd>{String(detail?.status ?? selectedRun?.status ?? "—")}</dd></div><div><dt>LEAD</dt><dd>{String(detail?.selected_lead ?? selectedRun?.selected_lead ?? "—")}</dd></div><div><dt>PLAN ID</dt><dd>{String(detail?.plan_id ?? "—")}</dd></div><div><dt>CLOUD LOCK</dt><dd>{settings?.cloud_lock ? "ON" : "OFF"}</dd></div></dl><div className="profile-card"><div><p className="eyebrow">QWEN BUILDER REPORT</p><b>{qwenProfile?.attempts ? `${qwenProfile.verified_completions}/${qwenProfile.attempts} verified` : "No verified outcomes yet"}</b></div>{qwenProfile?.local_completion_rate !== null && qwenProfile?.local_completion_rate !== undefined && <strong>{Math.round(qwenProfile.local_completion_rate * 100)}%</strong>}<small>{qwenProfile?.attempts ? `${qwenProfile.blocked} blocked · ${Object.values(qwenProfile.escalations).reduce((total, count) => total + count, 0)} recorded escalations` : "This updates only after a packet reaches a recorded terminal outcome."}</small></div>{currentGrade && <div className="grade-readout"><span>GROK GRADE</span><b>{currentGrade.score}/100</b><small>{currentGrade.verdict ?? currentGrade.status}</small></div>}<p className="drawer-note">This drawer reads saved run data only. It cannot start, alter, or grade work.</p></motion.aside></>}</AnimatePresence>

    <AnimatePresence>{reviewOpen && <><motion.button className="review-scrim" type="button" aria-label="Close plan review" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={closeReview} /><motion.aside className="review-drawer" initial={reduceMotion ? false : { x: 420 }} animate={{ x: 0 }} exit={reduceMotion ? undefined : { x: 420 }} transition={movement} aria-label="Plan review" role="dialog" aria-modal="true">
      <div className="drawer-head"><div><p>PLAN REVIEW</p><h2>Saved final plan</h2></div><button className="icon-button" type="button" onClick={closeReview} aria-label="Close plan review">×</button></div>
      <div className="review-body">
        {reviewLoading && <p className="review-status">Loading saved plan…</p>}
        {reviewError && <div className="plan-error" role="alert">{reviewError}</div>}
        {reviewPlan && <>
          <dl className="review-meta">
            <div><dt>PLAN ID</dt><dd>{reviewPlan.plan_id}</dd></div>
            <div><dt>LEAD</dt><dd>{reviewPlan.selected_lead || "—"}</dd></div>
            <div><dt>REPOSITORY</dt><dd>{reviewPlan.repo || "—"}</dd></div>
            <div><dt>CREATED</dt><dd>{conciseTime(reviewPlan.created_at)}</dd></div>
            <div><dt>STATE</dt><dd><span className={`review-state ${reviewPlan.status}`}>{reviewPlan.status.replace(/_/g, " ")}</span></dd></div>
          </dl>
          <div className="review-plan-block">
            <span className="plan-label">Final plan</span>
            <pre className="review-plan-text">{reviewPlan.final_plan}</pre>
          </div>
        </>}
        {!reviewLoading && !reviewError && !reviewPlan && <p className="review-status">No plan loaded.</p>}
      </div>
      {reviewPlan?.buildable && <div className="review-actions">
        <button className="review-build" type="button" onClick={() => void approveAndBuild()} disabled={!canApproveBuild}>{buildSubmitting ? "STARTING BUILD…" : "APPROVE & BUILD"}</button>
      </div>}
    </motion.aside></>}</AnimatePresence>

    <AnimatePresence>{planOpen && <><motion.button className="plan-scrim" type="button" aria-label="Close plan intake" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={closePlan} /><motion.aside className="plan-drawer" initial={reduceMotion ? false : { x: 420 }} animate={{ x: 0 }} exit={reduceMotion ? undefined : { x: 420 }} transition={movement} aria-label="Plan intake" role="dialog" aria-modal="true"><div className="drawer-head"><div><p>PLAN INTAKE</p><h2>New plan</h2></div><button className="icon-button" type="button" onClick={closePlan} aria-label="Close plan intake">×</button></div>
      <form className="plan-form" onSubmit={(event) => void submitPlan(event)}>
        <div className="plan-field">
          <label htmlFor="plan-project-select">Saved project</label>
          <select id="plan-project-select" value={savedProjectValue} onChange={(event) => setPlanRepo(event.target.value)} disabled={planSubmitting} aria-label="Saved project">
            <option value="">{projects.length ? "Select a saved project…" : "No saved projects yet"}</option>
            {projects.map((project) => <option key={project.path} value={project.path}>{project.label || project.path}</option>)}
          </select>
        </div>
        <div className="plan-field">
          <label htmlFor="plan-repo">Existing project path</label>
          <input id="plan-repo" type="text" value={planRepo} onChange={(event) => setPlanRepo(event.target.value)} placeholder="C:\path\to\existing\project" disabled={planSubmitting} autoComplete="off" spellCheck={false} aria-label="Existing project path" />
          <small className="plan-hint">Choosing a saved project fills this path. You can also type an existing local directory.</small>
        </div>
        <div className="plan-field">
          <label htmlFor="plan-task">Task</label>
          <textarea id="plan-task" value={planTask} onChange={(event) => setPlanTask(event.target.value.slice(0, TASK_MAX))} placeholder="Describe the work to plan…" disabled={planSubmitting} maxLength={TASK_MAX} rows={6} required aria-label="Task" />
          <small className={`plan-hint ${taskLength > TASK_MAX ? "warn" : ""}`}>{taskValidation}</small>
        </div>
        <div className="plan-field">
          <span className="plan-label" id="plan-lead-label">Lead</span>
          <div className="lead-choices" role="radiogroup" aria-labelledby="plan-lead-label">
            {LEAD_OPTIONS.map((option) => <button key={option.value} type="button" role="radio" aria-checked={planLead === option.value} className={planLead === option.value ? "selected" : ""} onClick={() => setPlanLead(option.value)} disabled={planSubmitting}>{option.label}</button>)}
          </div>
        </div>
        {planError && <div className="plan-error" role="alert">{planError}</div>}
        <div className="plan-actions">
          <button className="plan-submit" type="submit" disabled={!canPlan || taskLength > TASK_MAX}>{planSubmitting ? "PLANNING…" : "PLAN"}</button>
        </div>
      </form>
    </motion.aside></>}</AnimatePresence>
  </main></MotionConfig>;
}
