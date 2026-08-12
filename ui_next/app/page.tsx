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

const workers: Record<string, string> = {
  foreman: "FOREMAN",
  ollama: "QWEN LOCAL",
  codex: "CODEX",
  grok: "GROK",
  claude: "CLAUDE",
  user: "YOU",
};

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
  const [composer, setComposer] = useState("");
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [commandOpen, setCommandOpen] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const streamRef = useRef<HTMLDivElement>(null);

  const selectedRun = useMemo(() => runs.find((run) => run.run_id === selectedId) ?? null, [runs, selectedId]);
  const canMessage = Boolean(selectedId && selectedId === capabilities?.job_id && capabilities.actions.ask_worker);
  const canStop = Boolean(capabilities?.actions.stop);
  const currentGrade = useMemo(() => [...events].reverse().find((event) => event.type === "grade" && event.score !== undefined), [events]);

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
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not refresh command center state"); }
  }

  useEffect(() => { void refreshRuns(); void refreshState(); }, []);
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
      setComposer(""); setCommandOpen(false); setNotice(`QUEUED ${result.message_id.slice(0, 8)} · delivery waits for a safe checkpoint`);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not queue instruction"); }
  }

  async function stopRun() {
    if (!canStop) { setError(capabilities?.reasons.stop ?? "No active run to stop."); return; }
    try {
      const value = await api<{ job_id: string }>("/api/jobs/current", { method: "DELETE" });
      setNotice(`STOPPED ${value.job_id}`); setCommandOpen(false); await refreshState();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not stop the active run"); }
  }

  function chooseRun(runId: string) { setSelectedId(runId); setSidebarOpen(false); }
  function dismiss() { setError(""); setNotice(""); }

  return <MotionConfig reducedMotion="user"><main className="shell">
    <AnimatePresence>{sidebarOpen && <motion.button className="scrim" type="button" aria-label="Close conversations" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setSidebarOpen(false)} />}</AnimatePresence>

    <motion.aside className={`conversation-rail ${sidebarOpen ? "is-open" : ""}`} initial={false} animate={{ x: sidebarOpen ? 0 : 0 }} transition={movement} aria-label="Conversations">
      <div className="rail-top"><div className="wordmark"><span aria-hidden>◼</span><div><b>AI BUILDER</b><small>COMMAND CENTER</small></div></div><button className="icon-button close-rail" onClick={() => setSidebarOpen(false)} aria-label="Close conversations">×</button></div>
      <div className="rail-label"><span>CONVERSATIONS</span><button type="button" onClick={() => void refreshRuns()} aria-label="Refresh conversations">↻</button></div>
      <nav className="conversation-list">{runs.length ? runs.map((run) => <motion.button type="button" layout="position" transition={movement} className={`conversation ${run.run_id === selectedId ? "selected" : ""}`} key={run.run_id} onClick={() => chooseRun(run.run_id)} whileHover={reduceMotion ? undefined : { x: 2 }}>
        <span className={`run-sigil ${run.status}`}>{run.run_id === selectedId ? "◆" : "◇"}</span><span className="conversation-copy"><b>{run.task || "Untitled command"}</b><small>{run.selected_lead ? `${run.selected_lead} · ` : ""}{conciseTime(run.created_at)}</small></span><em>{run.status.replace(/_/g, " ")}</em>
      </motion.button>) : <div className="rail-empty">NO SAVED CONVERSATIONS<br /><span>Your real runs will appear here.</span></div>}</nav>
      <div className="rail-status"><div><span className={settings?.cloud_lock ? "status-dot locked" : "status-dot"}></span><b>{settings?.cloud_lock ? "LOCAL ONLY" : "CLOUD READY"}</b></div><small>{settings?.cloud_lock ? "Cloud dispatch physically blocked" : "Cloud dispatch may follow the charter"}</small></div>
    </motion.aside>

    <section className="workspace">
      <header className="command-header"><div className="header-left"><button className="icon-button mobile-menu" onClick={() => setSidebarOpen(true)} aria-label="Open conversations">☰</button><div><p>SESSION / {job?.status === "running" ? "ACTIVE" : "STANDBY"}</p><h1>{selectedRun?.task || "Select a conversation"}</h1></div></div><div className="header-actions"><div className="live-indicator"><span className={job?.status === "running" ? "active" : ""}></span>{job?.status === "running" ? "LIVE" : "IDLE"}</div><button className="details-trigger" type="button" onClick={() => setDetailsOpen(true)} disabled={!selectedId}>RUN INFO <span>→</span></button></div></header>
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
        <p className="composer-note">{canMessage ? "MESSAGES ARE DURABLY QUEUED. DELIVERY IS CONFIRMED BY A LATER WORKER EVENT." : (capabilities?.reasons.ask_worker ?? "NO ACTIVE RUN — COMPOSER LOCKED")}</p>
      </div>
    </section>

    <AnimatePresence>{detailsOpen && <><motion.button className="detail-scrim" type="button" aria-label="Close run information" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} onClick={() => setDetailsOpen(false)} /><motion.aside className="detail-drawer" initial={reduceMotion ? false : { x: 360 }} animate={{ x: 0 }} exit={reduceMotion ? undefined : { x: 360 }} transition={movement} aria-label="Run information"><div className="drawer-head"><div><p>RUN INSPECTOR</p><h2>Real run state</h2></div><button className="icon-button" onClick={() => setDetailsOpen(false)} aria-label="Close run information">×</button></div><dl><div><dt>RUN ID</dt><dd>{selectedId ?? "—"}</dd></div><div><dt>STATUS</dt><dd>{String(detail?.status ?? selectedRun?.status ?? "—")}</dd></div><div><dt>LEAD</dt><dd>{String(detail?.selected_lead ?? selectedRun?.selected_lead ?? "—")}</dd></div><div><dt>PLAN ID</dt><dd>{String(detail?.plan_id ?? "—")}</dd></div><div><dt>CLOUD LOCK</dt><dd>{settings?.cloud_lock ? "ON" : "OFF"}</dd></div></dl>{currentGrade && <div className="grade-readout"><span>GROK GRADE</span><b>{currentGrade.score}/100</b><small>{currentGrade.verdict ?? currentGrade.status}</small></div>}<p className="drawer-note">This drawer reads saved run data only. It cannot start, alter, or grade work.</p></motion.aside></>}</AnimatePresence>
  </main></MotionConfig>;
}
