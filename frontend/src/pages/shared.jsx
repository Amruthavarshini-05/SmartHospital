import { useEffect, useRef, useState } from "react";
import { Check, Send, X } from "lucide-react";
import { api } from "../api.js";
import { AiBlock, Empty, Loading, Panel, Status, stamp, useAction, useApi, ago } from "../ui.jsx";

// ---------------------------------------------------------------- assistant chat (patients, reception)
export function Chat({ suggestions = [], intro, sessionKey = "main" }) {
  const [log, setLog] = useState([{ role: "bot", text: intro, kind: "intro" }]);
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [session] = useState(() => `${sessionKey}-${Date.now().toString(36)}`);
  const end = useRef(null);
  useEffect(() => { end.current?.scrollIntoView({ behavior: "smooth", block: "end" }); }, [log, busy]);

  async function send(message) {
    const m = (message ?? text).trim();
    if (!m || busy) return;
    setText("");
    setLog((l) => [...l, { role: "user", text: m }]);
    setBusy(true);
    try {
      const r = await api("/v1/chat", { method: "POST", body: { message: m, session_id: session } });
      setLog((l) => [...l, { role: "bot", ...r, text: r.message }]);
    } catch (e) {
      setLog((l) => [...l, { role: "bot", text: e.message, status: "failed" }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel chat">
      <div className="chat-log" aria-live="polite">
        {log.map((m, i) =>
          m.role === "user" ? <div key={i} className="msg user">{m.text}</div> : (
            <div key={i} className={`msg bot ${m.status === "escalated" ? "escalated" : ""}`}>
              {m.kind === "intro" ? <p className="muted">{m.text}</p> : (
                <AiBlock title={m.status === "escalated" ? "Emergency guidance" : `CityCare assistant${m.agent ? ` · ${m.agent.replace("_", " ")}` : ""}`}
                         citations={m.citations} disclaimer={m.disclaimer} mode={m.mode}>
                  <p>{m.text}</p>
                  {m.data?.proposals?.length > 0 && i === log.length - 1 && (
                    <div className="slot-choices">
                      {m.data.proposals.map((p, j) => (
                        <button key={p.id} onClick={() => send(String(j + 1))}>
                          <b>Option {j + 1}</b> · {new Date(p.start).toLocaleString("en-IN", { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" })} · {p.doctor_name}
                        </button>
                      ))}
                    </div>
                  )}
                </AiBlock>
              )}
            </div>
          ))}
        {busy && <div className="typing">Assistant is working…</div>}
        <div ref={end} />
      </div>
      {log.length < 3 && suggestions.length > 0 && (
        <div className="suggestions">{suggestions.map((s) => <button key={s} onClick={() => send(s)}>{s}</button>)}</div>
      )}
      <form className="chat-input" onSubmit={(e) => { e.preventDefault(); send(); }}>
        <input className="input" value={text} onChange={(e) => setText(e.target.value)} placeholder="Type a message" aria-label="Message" maxLength={2000} />
        <button className="btn" disabled={busy || !text.trim()}><Send size={16} aria-hidden /> Send</button>
      </form>
    </section>
  );
}

// ---------------------------------------------------------------- approval queue (doctor, nurse, billing)
const KIND_LABEL = {
  encounter_summary: "Encounter summary", discharge_summary: "Discharge summary", lab_explanation: "Lab result explanation",
  claim_submission: "Insurance claim submission", escalation: "Emergency escalation",
};

export function Approvals({ onChange, editable = true }) {
  const { data, loading, reload } = useApi("/v1/approvals", { poll: 8000 });
  const [open, setOpen] = useState(null);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [run, busy] = useAction();
  const items = data || [];
  const current = items.find((a) => a.id === open) || items[0];
  useEffect(() => { if (current) { setDraft(current.draft || ""); setNote(""); } }, [current?.id]);

  async function decide(decision) {
    const r = await run(() => api(`/v1/approvals/${current.id}/decision`, { method: "POST", body: { decision, final_text: draft, note: note || undefined } }),
      decision === "approve" ? "Approved and saved" : "Rejected");
    if (r) { setOpen(null); reload(); onChange?.(); }
  }

  if (loading) return <Loading />;
  if (!items.length) return <Panel><Empty title="Nothing waiting for you">AI drafts that need your decision appear here.</Empty></Panel>;
  return (
    <div className="split" style={{ gridTemplateColumns: "minmax(280px, 0.8fr) minmax(0, 1.4fr)" }}>
      <Panel title={`Waiting for your decision (${items.length})`} pad={false}>
        <table className="table">
          <tbody>
            {items.map((a) => (
              <tr key={a.id} className={`clickable ${current?.id === a.id ? "selected" : ""}`} onClick={() => setOpen(a.id)}>
                <td><b>{KIND_LABEL[a.kind] || a.kind}</b><div className="faint">{a.title}</div></td>
                <td className="num faint">{ago(a.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
      {current && (
        <Panel title={KIND_LABEL[current.kind] || current.kind}>
          <div className="stack">
            <p className="muted">{current.summary}</p>
            {current.patient_id && <p className="faint">Patient {current.patient_id} · created {stamp(current.created_at)} · expires {stamp(current.expires_at)}</p>}
            {current.kind === "escalation" ? (
              <div className="callout bad">{current.summary}. Contact the patient now, then acknowledge.</div>
            ) : (
              <AiBlock title={`Drafted by ${current.agent.replace("_", " ")} agent`} disclaimer="Review every statement against the record before approving. Your approval is recorded.">
                {editable && current.kind !== "claim_submission" ? (
                  <textarea className="input" rows={14} value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Edit draft" />
                ) : <p style={{ whiteSpace: "pre-wrap" }}>{current.draft}</p>}
                {current.payload?.sections && (
                  <details style={{ marginTop: 8 }}><summary className="faint">Sources for each section</summary>
                    <ul>{current.payload.sections.map((s) => <li key={s.heading}><b>{s.heading}:</b> <span className="faint">{s.sources.join(", ")}</span></li>)}</ul>
                  </details>
                )}
              </AiBlock>
            )}
            <input className="input" placeholder="Note (required to reject)" value={note} onChange={(e) => setNote(e.target.value)} aria-label="Decision note" />
            <div className="row">
              <button className="btn" disabled={busy} onClick={() => decide("approve")}><Check size={16} aria-hidden />
                {current.kind === "escalation" ? "Acknowledge" : current.kind === "claim_submission" ? "Approve and submit" : current.kind === "lab_explanation" ? "Release to patient" : "Approve and save"}
              </button>
              {current.kind !== "escalation" && <button className="btn ghost" disabled={busy || !note} onClick={() => decide("reject")}><X size={16} aria-hidden /> Reject</button>}
            </div>
          </div>
        </Panel>
      )}
    </div>
  );
}

// ---------------------------------------------------------------- patient search
export function PatientSearch({ onPick, placeholder = "Search by name, ID or phone" }) {
  const [q, setQ] = useState("");
  const { data } = useApi(q.length >= 2 ? "/v1/patients" : null, { params: { q, limit: 8 } }, [q]);
  return (
    <div className="stack">
      <input className="input" value={q} onChange={(e) => setQ(e.target.value)} placeholder={placeholder} aria-label="Search patients" />
      {q.length >= 2 && (
        <div className="panel" style={{ maxHeight: 260, overflowY: "auto" }}>
          {(data?.items || []).map((p) => (
            <button key={p.id} className="nav-item" style={{ display: "block", width: "100%", textAlign: "left", border: 0, background: "none", padding: "8px 12px", cursor: "pointer" }}
                    onClick={() => { onPick(p); setQ(""); }}>
              <b>{p.name}</b> <span className="faint">{p.id} · {p.dob} · {p.gender}</span>
            </button>
          ))}
          {data && !data.items?.length && <p className="faint" style={{ padding: 12 }}>No patients match “{q}”.</p>}
        </div>
      )}
    </div>
  );
}

export function NotificationList({ path = "/v1/notifications" }) {
  const { data, loading } = useApi(path, { poll: 10000 });
  if (loading) return <Loading />;
  if (!data?.length) return <Empty title="No messages yet">Confirmations, reminders and alerts appear here.</Empty>;
  return (
    <table className="table">
      <tbody>
        {data.map((n) => (
          <tr key={n.id}>
            <td style={{ width: 28 }}>{n.priority === "urgent" ? <span className="pill bad">urgent</span> : null}</td>
            <td><b>{n.subject}</b><div className="muted">{n.body}</div></td>
            <td className="faint">{n.channel}</td>
            <td><Status value={n.status} /></td>
            <td className="num faint">{stamp(n.sent_at || n.scheduled_for)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
