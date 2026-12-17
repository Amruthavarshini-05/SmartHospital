import { useEffect, useState } from "react";
import { AlertTriangle, Beaker, FileSignature, Pill, Play, Sparkles, X } from "lucide-react";
import { api, getSession } from "../api.js";
import { AiBlock, Empty, Field, Loading, PageHead, Panel, Status, stamp, time, todayIso, useAction, useApi } from "../ui.jsx";

export function DoctorToday({ go }) {
  const me = getSession()?.user;
  const appts = useApi("/v1/appointments", { params: { doctor_id: me?.doctor_id, date: todayIso(), limit: 100 }, poll: 15000 });
  const encs = useApi("/v1/encounters", { params: { doctor_id: me?.doctor_id, status: "open" }, poll: 15000 });
  const alerts = useApi("/v1/lab/critical-alerts", { params: { status: "open,sent" }, poll: 10000 });
  const [run, busy] = useAction();
  async function start(a) {
    const enc = (encs.data || []).find((e) => e.appointment_id === a.id);
    if (a.status === "checked_in") await run(() => api(`/v1/appointments/${a.id}/start`, { method: "POST" }));
    if (enc) go("encounter", { id: enc.id });
  }
  return (
    <>
      <PageHead title={`Good day, ${me?.name}`} sub="Your clinic list, open encounters and anything that needs your attention now." />
      {alerts.data?.length > 0 && (
        <div className="callout bad" style={{ marginBottom: 18 }}>
          <div className="row spread"><b><AlertTriangle size={16} aria-hidden /> {alerts.data.length} critical lab value{alerts.data.length > 1 ? "s" : ""} waiting for acknowledgement</b>
            <button className="btn danger small" onClick={() => go("alerts")}>Review now</button></div>
        </div>
      )}
      <div className="split">
        <Panel title="Today's clinic" pad={false}>
          {appts.loading ? <Loading /> : !appts.data?.length ? <Empty title="No appointments today" /> : (
            <table className="table"><tbody>{appts.data.filter((a) => a.status !== "cancelled").map((a) => (
              <tr key={a.id}><td><b>{time(a.slot_start)}</b></td><td>{a.patient_id}<div className="faint">{a.reason || a.channel}</div></td><td><Status value={a.status} /></td>
                <td className="num">{["checked_in", "in_consultation"].includes(a.status) && <button className="btn small" disabled={busy} onClick={() => start(a)}><Play size={14} aria-hidden /> {a.status === "checked_in" ? "Start" : "Open"}</button>}</td></tr>))}</tbody></table>
          )}
        </Panel>
        <Panel title="Open encounters" pad={false}>
          {!encs.data?.length ? <Empty title="None open" /> : (
            <div style={{ maxHeight: "70vh", overflowY: "auto" }}><table className="table"><tbody>{encs.data.map((e) => (
              <tr key={e.id} className="clickable" onClick={() => go("encounter", { id: e.id })}><td><b>{e.patient_id}</b><div className="faint">{e.id} · {e.chief_complaint || e.kind.toUpperCase()}</div></td>
                <td className="num faint">{stamp(e.opened_at)}</td></tr>))}</tbody></table></div>
          )}
        </Panel>
      </div>
    </>
  );
}

export function Encounter({ params, go }) {
  const id = params?.id;
  const rec = useApi(id ? `/v1/encounters/${id}` : null, {}, [id]);
  const drugs = useApi("/v1/pharmacy/drugs");
  const ranges = useApi("/v1/lab/reference-ranges");
  const labs = useApi(rec.data ? "/v1/lab/results" : null, { params: { patient_id: rec.data?.patient_id } }, [rec.data?.patient_id]);
  const [tab, setTab] = useState("record");
  const [form, setForm] = useState({ chief_complaint: "", diagnosis: "", plan: "" });
  const [note, setNote] = useState("");
  const [tests, setTests] = useState([]);
  const [rx, setRx] = useState([]);
  const [run, busy] = useAction();
  useEffect(() => { if (rec.data) setForm({ chief_complaint: rec.data.chief_complaint || "", diagnosis: rec.data.diagnosis || "", plan: rec.data.plan || "" }); }, [rec.data?.id]);
  if (!id) return <Panel><Empty title="Open an encounter from your clinic list" /></Panel>;
  if (rec.loading) return <Loading />;
  const e = rec.data;
  if (!e) return <Panel><Empty title="Encounter not found" /></Panel>;
  const closed = e.status === "closed";
  const addRx = (d) => setRx([...rx, { drug_id: d.id, drug_name: d.name, dose_mg: parseFloat(d.name.match(/(\d+)\s*mg/)?.[1] || "1"), frequency_per_day: 2, days: 5 }]);
  const save = () => run(() => api(`/v1/encounters/${id}`, { method: "PUT", body: form }), "Saved").then(rec.reload);

  return (
    <>
      <PageHead title={`Encounter ${e.id}`} sub={`Patient ${e.patient_id} · ${e.kind.toUpperCase()} · opened ${stamp(e.opened_at)}`}>
        <Status value={e.status} />
        {!closed && <button className="btn" disabled={busy} onClick={async () => { await save(); if (await run(() => api(`/v1/encounters/${id}/close`, { method: "POST" }), "Encounter closed; summary draft will appear in Approvals")) go("today"); }}>Close encounter</button>}
      </PageHead>
      {e.allergies?.length > 0 && <div className="allergy-strip" style={{ marginBottom: 16 }}><AlertTriangle size={16} aria-hidden /> Allergies: {e.allergies.map((a) => `${a.substance} (${a.reaction}, ${a.severity})`).join(" · ")}</div>}
      <div className="tabs" role="tablist">
        {[["record", "Record"], ["orders", "Orders and results"], ["rx", "Prescribe"], ["summary", "AI summary"]].map(([k, l]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>))}
      </div>

      {tab === "record" && (
        <div className="split">
          <Panel title="Assessment">
            <div className="stack">
              <Field label="Chief complaint"><input className="input" disabled={closed} value={form.chief_complaint} onChange={(x) => setForm({ ...form, chief_complaint: x.target.value })} /></Field>
              <Field label="Assessment / diagnosis"><input className="input" disabled={closed} value={form.diagnosis} onChange={(x) => setForm({ ...form, diagnosis: x.target.value })} /></Field>
              <Field label="Plan"><textarea className="input" disabled={closed} value={form.plan} onChange={(x) => setForm({ ...form, plan: x.target.value })} /></Field>
              {!closed && <div><button className="btn ghost" disabled={busy} onClick={save}>Save assessment</button></div>}
              <Field label="Add a note"><textarea className="input" value={note} onChange={(x) => setNote(x.target.value)} placeholder="Findings, examination, discussion" /></Field>
              <div><button className="btn ghost" disabled={busy || !note.trim()} onClick={async () => { if (await run(() => api(`/v1/encounters/${id}/notes`, { method: "POST", body: { text: note } }), "Note added")) { setNote(""); rec.reload(); } }}>Add note</button></div>
            </div>
          </Panel>
          <div className="stack">
            <Panel title="Vitals" pad={false}>
              {!e.vitals.length ? <Empty title="No vitals recorded" /> : (
                <table className="table"><thead><tr><th>Time</th><th>BP</th><th>Pulse</th><th>Temp</th><th>SpO₂</th></tr></thead>
                  <tbody>{e.vitals.map((v) => <tr key={v.id}><td className="faint">{time(v.ts + "Z")}</td><td>{v.bp || "—"}</td><td>{v.pulse ?? "—"}</td><td>{v.temp_c ?? "—"}</td><td>{v.spo2 ?? "—"}</td></tr>)}</tbody></table>
              )}
            </Panel>
            <Panel title="Notes">
              {!e.notes.length ? <p className="faint">No notes yet.</p> : (
                <div className="timeline">{e.notes.map((n) => n.ai_generated ? (
                  <AiBlock key={n.id} title={`AI triage note · ${stamp(n.ts)}`}><p style={{ whiteSpace: "pre-wrap" }}>{n.text}</p></AiBlock>
                ) : (
                  <div key={n.id}><div className="faint">{n.author} ({n.author_role}) · {stamp(n.ts)}{n.version > 1 ? ` · amended v${n.version}` : ""}</div><p style={{ whiteSpace: "pre-wrap" }}>{n.text}</p></div>
                ))}</div>
              )}
            </Panel>
          </div>
        </div>
      )}

      {tab === "orders" && (
        <div className="split">
          <Panel title="Results" pad={false}>
            {(labs.data || []).filter((o) => e.lab_orders.some((x) => x.id === o.id)).length === 0 ? <Empty title="No results yet" /> :
              (labs.data || []).filter((o) => e.lab_orders.some((x) => x.id === o.id)).map((o) => (
                <div key={o.id} className="panel-body" style={{ borderBottom: "1px solid var(--line-2)" }}>
                  <div className="row spread"><b>{o.id}</b><Status value={o.status} /></div>
                  {o.results ? <table className="table"><tbody>{o.results.map((r) => (
                    <tr key={r.test}><td>{r.name}</td><td className={`num flag-${r.flag}`}>{r.value} {r.unit}</td><td className="faint">{r.range}</td><td><Status value={r.flag} /></td></tr>))}</tbody></table>
                    : <p className="faint">Tests: {o.tests.join(", ")}</p>}
                </div>))}
          </Panel>
          <Panel title="Order lab tests">
            <div className="stack">
              <div className="form-grid">{(ranges.data || []).map((t) => (
                <label key={t.code} className="check"><input type="checkbox" disabled={closed} checked={tests.includes(t.code)}
                  onChange={(x) => setTests(x.target.checked ? [...tests, t.code] : tests.filter((c) => c !== t.code))} /> {t.name}</label>))}</div>
              <div><button className="btn" disabled={busy || !tests.length || closed} onClick={async () => { if (await run(() => api(`/v1/encounters/${id}/orders`, { method: "POST", body: { tests } }), "Tests ordered; sent to the lab")) { setTests([]); rec.reload(); } }}><Beaker size={16} aria-hidden /> Order {tests.length || ""} test{tests.length === 1 ? "" : "s"}</button></div>
            </div>
          </Panel>
        </div>
      )}

      {tab === "rx" && (
        <div className="split">
          <Panel title="New prescription">
            <div className="stack">
              {!rx.length && <p className="faint">Add medicines from the formulary on the right.</p>}
              {rx.map((it, i) => (
                <div key={i} className="row" style={{ alignItems: "flex-end" }}>
                  <div style={{ flex: "1 1 180px" }}><b>{it.drug_name}</b></div>
                  {[["dose_mg", "mg"], ["frequency_per_day", "times/day"], ["days", "days"]].map(([k, l]) => (
                    <Field key={k} label={l}><input className="input" style={{ width: 90 }} type="number" value={it[k]} onChange={(x) => setRx(rx.map((r, j) => j === i ? { ...r, [k]: Number(x.target.value) } : r))} /></Field>))}
                  <button className="btn ghost small" aria-label="Remove" onClick={() => setRx(rx.filter((_, j) => j !== i))}><X size={14} /></button>
                </div>))}
              <div><button className="btn" disabled={busy || !rx.length || closed} onClick={async () => { if (await run(() => api("/v1/prescriptions", { method: "POST", body: { encounter_id: id, items: rx } }), "Prescription issued; pharmacy safety check started")) { setRx([]); rec.reload(); } }}><Pill size={16} aria-hidden /> Issue prescription</button></div>
              {e.prescriptions.map((p) => (
                <div key={p.id} className="callout"><div className="row spread"><b>{p.id}</b><Status value={p.status} /></div>
                  <ul style={{ margin: "6px 0 0" }}>{p.items.map((i) => <li key={i.drug_id}>{i.drug_name} {i.dose_mg} mg × {i.frequency_per_day}/day, {i.days} days</li>)}</ul></div>))}
            </div>
          </Panel>
          <Panel title="Formulary" pad={false}>
            <table className="table"><tbody>{(drugs.data || []).map((d) => (
              <tr key={d.id}><td>{d.name}<div className="faint">{d.category} · stock {d.stock}</div></td>
                <td className="num"><button className="btn ghost small" disabled={closed} onClick={() => addRx(d)}>Add</button></td></tr>))}</tbody></table>
          </Panel>
        </div>
      )}

      {tab === "summary" && <SummaryTab e={e} reload={rec.reload} />}
    </>
  );
}

function SummaryTab({ e, reload }) {
  const [run, busy] = useAction();
  const [r, setR] = useState(null);
  return (
    <Panel title="Encounter summary" actions={<button className="btn ai" disabled={busy} onClick={async () => {
      const x = await run(() => api("/v1/agents/clinical_docs/invoke", { method: "POST", body: { task: "encounter_summary", args: { encounter_id: e.id } } }), "Draft created; approve it in Approvals");
      if (x) { setR(x); reload(); } }}><Sparkles size={16} aria-hidden /> Draft summary</button>}>
      {e.summary_status === "approved" ? <div className="stack"><Status value="approved" /><p style={{ whiteSpace: "pre-wrap" }}>{e.summary_final}</p></div>
        : e.summary_draft ? (
          <AiBlock title="Draft waiting for your approval" disclaimer="Approve or edit it from the Approvals page." mode={r?.mode}>
            {e.summary_draft.map((s) => <div key={s.heading} style={{ marginBottom: 8 }}><b>{s.heading}</b><p>{s.text}</p><p className="faint">Sources: {s.sources.join(", ")}</p></div>)}
          </AiBlock>
        ) : <Empty title="No summary yet">Drafts are created automatically when you close the encounter, or now with the button above.</Empty>}
    </Panel>
  );
}

export function CriticalAlerts() {
  const { data, loading, reload } = useApi("/v1/lab/critical-alerts", { poll: 8000 });
  const [run, busy] = useAction();
  return (
    <>
      <PageHead title="Critical lab values" sub="Acknowledge each alert after you have acted on it. Unacknowledged alerts page the clinical lead." />
      <Panel pad={false}>
        {loading ? <Loading /> : !data?.length ? <Empty title="No critical values" /> : (
          <table className="table"><thead><tr><th>Test</th><th>Value</th><th>Patient</th><th>Raised</th><th>Status</th><th /></tr></thead>
            <tbody>{data.map((a) => (
              <tr key={a.id}><td><b>{a.test_name}</b><div className="faint">{a.order_id}</div></td><td className="flag-critical_high">{a.value} {a.unit}</td><td>{a.patient_id}</td>
                <td className="faint">{stamp(a.created_at)}</td><td><Status value={a.status} /></td>
                <td className="num">{a.status !== "acknowledged" && <button className="btn danger small" disabled={busy} onClick={async () => { if (await run(() => api(`/v1/lab/critical-alerts/${a.id}/ack`, { method: "POST" }), (r) => `Acknowledged in ${r.seconds_to_ack}s`)) reload(); }}>Acknowledge</button>}</td></tr>))}</tbody></table>
        )}
      </Panel>
    </>
  );
}

export function DoctorAdmissions() {
  const active = useApi("/v1/admissions", { params: { status: "active,discharged" } });
  const [run, busy] = useAction();
  const [chain, setChain] = useState(null);
  return (
    <>
      <PageHead title="Inpatients and discharge" sub="Start the discharge chain: AI drafts the discharge summary, billing prepares the invoice and claim check, the patient is notified." />
      <div className="split">
        <Panel pad={false}>
          {active.loading ? <Loading /> : !active.data?.length ? <Empty title="No inpatients" /> : (
            <table className="table"><thead><tr><th>Admission</th><th>Patient</th><th>Bed</th><th>Status</th><th /></tr></thead>
              <tbody>{active.data.map((a) => (
                <tr key={a.id}><td><b>{a.id}</b><div className="faint">{a.reason}</div></td><td>{a.patient_id}</td><td>{a.bed_id}</td><td><Status value={a.status} /></td>
                  <td className="num"><button className="btn ai small" disabled={busy} onClick={async () => {
                    const r = await run(() => api("/v1/chains/discharge", { method: "POST", body: { admission_id: a.id, patient_id: a.patient_id } }), "Discharge chain finished");
                    if (r) setChain(r); }}><FileSignature size={14} aria-hidden /> Discharge chain</button></td></tr>))}</tbody></table>
          )}
        </Panel>
        <Panel title="Chain progress">
          {!chain ? <Empty title="Run a discharge chain to see each step" /> : (
            <ol className="stack" style={{ paddingLeft: 18, margin: 0 }}>{chain.steps.map((s) => (
              <li key={s.step}><div className="row"><b>{s.step.replace("_", " ")}</b><Status value={s.status} /></div>
                {s.message && <p className="faint" style={{ whiteSpace: "pre-wrap" }}>{s.message}</p>}
                {s.approval_id && <p className="faint">Waiting for your approval ({s.approval_id})</p>}</li>))}</ol>
          )}
        </Panel>
      </div>
    </>
  );
}
