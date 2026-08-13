import { useEffect, useMemo, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { ActiveJob, Capabilities, ControlAction, JobEvent, Run, Settings, WorkerProfile, deleteJob, getArtifact, getCapabilities, getEvents, getJobCurrent, getJobLog, getRun, getRuns, getSettings, getWorkerProfile, postBuild, postControl, postPlan, postRunMessage, setCloudLock } from "./api";
import { deriveWorkerStatus } from "./workerState";
import "./styles.css";

const workers = ["foreman", "ollama", "codex", "grok", "claude"];
const artifactNames = ["FINAL_PLAN.md", "GROK_GRADE.md", "verification.json", "events.jsonl", "local_execution.md", "escalation_grok.md", "escalation_codex.md", "escalation_claude.md"];
const displayName: Record<string, string> = { ollama: "Qwen Local", codex: "Codex", grok: "Grok", claude: "Claude", foreman: "Foreman" };
const controlActions: ControlAction[] = ["pause", "resume", "stop", "replan", "grade_now"];
const controlLabels: Record<ControlAction, string> = { pause: "Pause", resume: "Resume", stop: "Stop", replan: "Replan", grade_now: "Grade now", ask_worker: "Queue message" };

function App() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<Record<string, unknown> | null>(null);
  const [events, setEvents] = useState<JobEvent[]>([]);
  const [eventOffset, setEventOffset] = useState(0);
  const [artifact, setArtifact] = useState<{ name: string; content: string } | null>(null);
  const [job, setJob] = useState<ActiveJob | null>(null);
  const [capabilities, setCapabilities] = useState<Capabilities | null>(null);
  const [task, setTask] = useState("");
  const [repo, setRepo] = useState("");
  const [lead, setLead] = useState("auto");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [mobileOpen, setMobileOpen] = useState(false);
  const [rawLog, setRawLog] = useState("");
  const [settings, setSettings] = useState<Settings | null>(null);
  const [jumpVisible, setJumpVisible] = useState(false);
  const [messageText, setMessageText] = useState("");
  const [recipient, setRecipient] = useState("foreman");
  const [qwenProfile, setQwenProfile] = useState<WorkerProfile | null>(null);
  const streamRef = useRef<HTMLDivElement>(null);

  const selectedRun = useMemo(() => runs.find((run) => run.run_id === selectedId) ?? null, [runs, selectedId]);
  const projectOptions = useMemo(() => [...new Set(runs.map((run) => (run as Run & { repo?: string }).repo).filter(Boolean))] as string[], [runs]);
  const grade = useMemo(() => [...events].reverse().find((event) => event.type === "grade" && event.score !== undefined), [events]);

  async function refreshRuns() {
    try {
      const items = await getRuns();
      setRuns(items);
      setSelectedId((current) => current ?? items[0]?.run_id ?? null);
      setError("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not load runs"); }
  }
  async function refreshJob() {
    try {
      const active = (await getJobCurrent()).job;
      setJob(active);
      if (active?.status === "running") setSelectedId(active.job_id);
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not read job state"); }
  }
  async function refreshCapabilities() {
    try { setCapabilities(await getCapabilities()); } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not read capabilities"); }
  }
  async function refreshQwenProfile() {
    try { setQwenProfile(await getWorkerProfile("ollama")); } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not read Qwen report card"); }
  }

  useEffect(() => { void refreshRuns(); void refreshJob(); void refreshCapabilities(); void refreshQwenProfile(); void getSettings().then(setSettings).catch((cause) => setError(cause.message)); }, []);
  useEffect(() => {
    const timer = window.setInterval(() => { void refreshRuns(); void refreshJob(); void refreshCapabilities(); void refreshQwenProfile(); }, job?.status === "running" ? 5000 : 30000);
    return () => window.clearInterval(timer);
  }, [job?.status]);
  useEffect(() => {
    if (!selectedId) return;
    setEvents([]); setEventOffset(0); setArtifact(null);
    void getRun(selectedId).then((value) => { setDetail(value); const knownRepo = value.repo; if (typeof knownRepo === "string") setRepo(knownRepo); }).catch((cause) => setError(cause.message));
  }, [selectedId]);
  useEffect(() => {
    if (!selectedId) return;
    let alive = true;
    const poll = async () => {
      try {
        const data = await getEvents(selectedId, eventOffset);
        if (!alive || data.events.length === 0) return;
        setEvents((current) => [...current, ...data.events]); setEventOffset(data.total);
      } catch (cause) { if (alive) setError(cause instanceof Error ? cause.message : "Could not read events"); }
    };
    void poll(); const timer = window.setInterval(poll, job?.status === "running" ? 2000 : 30000);
    return () => { alive = false; window.clearInterval(timer); };
  }, [selectedId, eventOffset, job?.status]);
  useEffect(() => { if (!jumpVisible) streamRef.current?.scrollTo({ top: streamRef.current.scrollHeight, behavior: "smooth" }); }, [events, jumpVisible]);

  async function plan() {
    try { const result = await postPlan({ task, repo, lead }); setNotice(`Planning started: ${result.job_id}`); setTask(""); await refreshJob(); await refreshCapabilities(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Plan request failed"); }
  }
  async function build() {
    const planId = detail?.plan_id;
    if (typeof planId !== "string") return setError("Choose a saved plan before building.");
    try { const result = await postBuild({ plan_id: planId, repo }); setNotice(`Build started: ${result.job_id}`); await refreshJob(); await refreshCapabilities(); }
    catch (cause) { setError(cause instanceof Error ? cause.message : "Build request failed"); }
  }
  async function control(action: ControlAction) {
    if (!capabilities?.actions[action]) {
      setError(capabilities?.reasons[action] ?? `${controlLabels[action]} is unavailable`);
      return;
    }
    try {
      if (action === "stop") {
        const value = await deleteJob();
        setNotice(`Stopped ${value.job_id}`);
      } else {
        await postControl(action);
        setNotice(`${action} sent`);
      }
      await refreshJob();
      await refreshCapabilities();
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Control request failed"); }
  }
  function actionEnabled(action: ControlAction) { return Boolean(capabilities?.actions[action]); }
  function actionTitle(action: ControlAction) { return actionEnabled(action) ? undefined : (capabilities?.reasons[action] ?? `${controlLabels[action]} is unavailable`); }
  async function openArtifact(name: string) { if (!selectedId) return; try { setArtifact({ name, content: await getArtifact(selectedId, name) }); } catch (cause) { setError(cause instanceof Error ? cause.message : "Artifact unavailable"); } }
  async function openRawLog() { try { setRawLog((await getJobLog()).log); } catch (cause) { setError(cause instanceof Error ? cause.message : "No current job log"); } }
  async function toggleCloudLock() { try { setSettings(await setCloudLock(!(settings?.cloud_lock ?? true))); setNotice("Cloud Lock updated."); } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not update Cloud Lock"); } }
  const messageQueueAvailable = Boolean(selectedId && selectedId === capabilities?.job_id && capabilities.actions.ask_worker);
  async function queueMessage() {
    if (!selectedId || !messageQueueAvailable) {
      setError(capabilities?.reasons.ask_worker ?? "Messages can only be queued for the active run.");
      return;
    }
    if (!messageText.trim()) return;
    try {
      const result = await postRunMessage(selectedId, { text: messageText, recipient });
      setNotice(`Message queued (${result.message_id}) for the next safe checkpoint.`);
      setMessageText("");
    } catch (cause) { setError(cause instanceof Error ? cause.message : "Could not queue message"); }
  }

  return <div className="app-shell">
    <aside className={`sidebar ${mobileOpen ? "open" : ""}`} aria-label="Saved runs">
      <div className="brand"><span className="brand-mark">✦</span><div><strong>AI Builder</strong><small>Control panel</small></div><button className="icon mobile-only" onClick={() => setMobileOpen(false)} aria-label="Close projects">×</button></div>
      <button className="refresh" onClick={() => void refreshRuns()}>↻ Refresh runs</button>
      <div className="run-list">{runs.length === 0 ? <p className="empty">No saved runs yet.</p> : runs.map((run) => <button key={run.run_id} className={`run-row ${run.run_id === selectedId ? "selected" : ""}`} onClick={() => { setSelectedId(run.run_id); setMobileOpen(false); }}><span className={`status-dot ${run.status}`}></span><span><b>{run.selected_lead ?? "Foreman"}</b><small>{run.task || run.run_id}</small><em>{run.status}</em></span></button>)}</div>
      <div className="cloud-lock"><span>🔒 Cloud Lock</span><button onClick={() => void toggleCloudLock()} aria-label="Toggle Cloud Lock"><b>{settings?.cloud_lock ? "ON" : "OFF"}</b></button><small>{settings?.cloud_lock ? "Cloud dispatch is physically blocked." : "Cloud dispatch may use the Charter ladder."}</small><div className="providers">{Object.entries(settings?.providers ?? {}).map(([provider, state]) => <span key={provider}>{displayName[provider] ?? provider}: {state}</span>)}</div></div>
    </aside>
    {mobileOpen && <button className="backdrop" onClick={() => setMobileOpen(false)} aria-label="Close navigation" />}
    <main>
      <header className="topbar"><button className="icon mobile-only" onClick={() => setMobileOpen(true)} aria-label="Open projects">☰</button><div><p className="eyebrow">{job?.status === "running" ? "WORKING" : "LOCAL COMMAND CENTER"}</p><h1>{selectedRun?.task || "Build with evidence, not guesses."}</h1></div><div className="job-chip"><span className={job?.status === "running" ? "pulse" : ""}></span>{job?.status ?? "idle"}</div></header>
      {(error || notice) && <div className={`banner ${error ? "error" : "notice"}`} role="status">{error || notice}<button onClick={() => { setError(""); setNotice(""); }}>×</button></div>}
      <section className="command-card" aria-label="Build command">
        <div className="field project-field"><label>Project repository</label><input value={repo} onChange={(event) => setRepo(event.target.value)} placeholder="C:\\path\\to\\project" list="project-options" /><datalist id="project-options">{projectOptions.map((option) => <option key={option} value={option} />)}</datalist></div>
        <div className="field"><label>Lead</label><select value={lead} onChange={(event) => setLead(event.target.value)}><option value="auto">Auto</option><option value="codex">Codex</option><option value="grok">Grok</option><option value="ollama">Qwen Local</option><option value="claude">Claude</option></select></div>
        <div className="field task-field"><label>What are we building?</label><textarea value={task} onChange={(event) => setTask(event.target.value)} placeholder="Describe a specific change…" maxLength={500} /></div>
        <button className="primary" disabled={job?.status === "running" || !task.trim() || !repo.trim()} onClick={() => void plan()}>Plan it</button>
      </section>
      <section className="run-meta"><div><span>Status</span><b>{String(detail?.status ?? selectedRun?.status ?? "No plan selected")}</b></div><div><span>Lead</span><b>{String(detail?.selected_lead ?? selectedRun?.selected_lead ?? "—")}</b></div><div><span>Plan ID</span><b className="mono">{String(detail?.plan_id ?? "—")}</b></div><button className="approve" disabled={job?.status === "running" || !detail?.plan_id} onClick={() => void build()}>Approve &amp; Build →</button></section>
      <section className="workspace-grid">
        <div className="stream-panel panel"><div className="panel-head"><div><p className="eyebrow">Live work</p><h2>Chat / command stream</h2></div><button className="raw" onClick={() => void openRawLog()}>Raw job log</button></div>
          <div className="worker-badges">{workers.map((worker) => <span className={`worker-badge ${deriveWorkerStatus(events, worker)}`} key={worker}><i></i>{displayName[worker]}</span>)}</div>
          <div className="stream" ref={streamRef} onScroll={(event) => { const node = event.currentTarget; setJumpVisible(node.scrollHeight - node.scrollTop - node.clientHeight > 80); }}>{events.length === 0 ? <p className="empty stream-empty">Real persisted worker events will appear here.</p> : events.map((event, index) => <article className={`event ${event.worker}`} key={`${event.time}-${index}`}><div className="event-avatar">{(displayName[event.worker] ?? event.worker).slice(0, 1)}</div><div><header><b>{displayName[event.worker] ?? event.worker}</b><span>{event.phase} · {new Date(event.time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span><em className={event.status}>{event.status}</em></header><p>{event.message}</p>{event.command && <code>{event.command} → {event.exit_code ?? "running"}</code>}{event.artifact && <button className="artifact-link" onClick={() => void openArtifact(event.artifact!)}>Open {event.artifact}</button>}</div></article>)}</div>
          {jumpVisible && <button className="jump" onClick={() => { setJumpVisible(false); streamRef.current?.scrollTo({ top: streamRef.current.scrollHeight, behavior: "smooth" }); }}>↓ Jump to latest</button>}
          <div className="stream-composer">
            <div className="field"><label>Queue message for next safe checkpoint</label><textarea value={messageText} onChange={(event) => setMessageText(event.target.value)} placeholder={messageQueueAvailable ? "Tell the crew what to do next…" : "Start a run to queue a message."} maxLength={1000} disabled={!messageQueueAvailable} /></div>
            <div className="field"><label>Recipient</label><select value={recipient} onChange={(event) => setRecipient(event.target.value)} disabled={!messageQueueAvailable}>{workers.map((worker) => <option key={worker} value={worker}>{displayName[worker]}</option>)}</select></div>
            <div><button className="primary" disabled={!messageQueueAvailable || !messageText.trim()} title={messageQueueAvailable ? "Queues a message for the foreman inbox; it is not live worker delivery." : (capabilities?.reasons.ask_worker ?? "Start a run to queue a message.")} onClick={() => void queueMessage()}>Queue message</button><small>{messageQueueAvailable ? "Saved to the foreman inbox. Delivery is confirmed only by a later worker event." : "Messages are disabled until this is the active run."}</small></div>
          </div>
          <div className="control-row">{controlActions.map((action) => <button key={action} className={action === "stop" ? "danger" : undefined} disabled={!actionEnabled(action)} title={actionTitle(action)} onClick={() => void control(action)}>{controlLabels[action]}</button>)}</div>
        </div>
        <aside className="evidence-panel panel"><div className="panel-head"><div><p className="eyebrow">Evidence</p><h2>Plan, tests &amp; grade</h2></div></div>
          <div className="profile-card"><div><p className="eyebrow">Qwen Builder Report</p><b>{qwenProfile?.attempts ? `${qwenProfile.verified_completions}/${qwenProfile.attempts} verified` : "No verified outcomes yet"}</b></div>{qwenProfile?.local_completion_rate !== null && qwenProfile?.local_completion_rate !== undefined && <strong>{Math.round(qwenProfile.local_completion_rate * 100)}%</strong>}<small>{qwenProfile?.attempts ? `${qwenProfile.blocked} blocked · ${Object.values(qwenProfile.escalations).reduce((total, count) => total + count, 0)} recorded escalations` : "This updates only after a packet reaches a recorded terminal outcome."}</small></div>
          <div className="artifact-tabs">{artifactNames.map((name) => <button key={name} onClick={() => void openArtifact(name)} className={artifact?.name === name ? "active" : ""}>{name.replace(".md", "").replace(".json", "")}</button>)}</div>
          {grade ? <div className={`grade ${grade.verdict?.toLowerCase()}`}><span>Grok final grade</span><b>{grade.score}<small>/100</small></b><em>{grade.verdict}</em><p>{grade.message}</p></div> : <div className="grade pending"><span>Grok final grade</span><b>—</b><p>Awaiting a real grade event.</p></div>}
          <div className="artifact-view"><p className="eyebrow">{artifact?.name ?? "Select an artifact"}</p><pre>{artifact?.content ?? "Artifacts are rendered as plain text from the foreman. No markdown or HTML is executed here."}</pre></div>
          {rawLog && <details open><summary>Current job log</summary><pre className="raw-log">{rawLog}</pre></details>}
        </aside>
      </section>
    </main>
  </div>;
}

export default App;

createRoot(document.getElementById("root")!).render(<App />);
