import { useState } from "react";
import { Activity, BedDouble, Sparkles } from "lucide-react";
import { api } from "../api.js";
import { AiBlock, Empty, Field, Loading, Meter, PageHead, Panel, Status, stamp, useAction, useApi } from "../ui.jsx";
import { PatientSearch } from "./shared.jsx";

export function Triage() {
  const encs = useApi("/v1/encounters", { params: { status: "open", limit: 40 }, poll: 15000 });
  const [enc, setEnc] = useState(null);
  const [v, setV] = useState({ bp_systolic: "", bp_diastolic: "", pulse: "", temp_c: "", spo2: "", resp_rate: "" });
  const [symptoms, setSymptoms] = useState("");
  const [age, setAge] = useState("");
  const [result, setResult] = useState(null);
  const [run, busy] = useAction();

  async function saveVitals() {
    const body = Object.fromEntries(Object.entries(v).filter(([, x]) => x !== "").map(([k, x]) => [k, Number(x)]));
    await run(() => api(`/v1/encounters/${enc.id}/vitals`, { method: "POST", body }), "Vitals recorded");
  }
  async function triage() {
    const vitals = Object.fromEntries(Object.entries(v).filter(([, x]) => x !== "").map(([k, x]) => [k, Number(x)]));
    const r = await run(() => api("/v1/agents/triage/invoke", { method: "POST", body: { task: "triage", args: {
      symptoms, age: age ? Number(age) : undefined, encounter_id: enc?.id, vitals: Object.keys(vitals).length ? vitals : undefined } } }));
    if (r) setResult(r);
  }
  const vf = (k, label, step = "1") => <Field label={label}><input className="input" type="number" step={step} value={v[k]} onChange={(e) => setV({ ...v, [k]: e.target.value })} /></Field>;

  return (
    <>
      <PageHead title="Triage" sub="Record vitals, describe symptoms and get a suggested urgency and department. You confirm or change it." />
      <div className="split">
        <div className="stack">
          <Panel title="Vitals">
            <div className="form-grid">{vf("bp_systolic", "BP systolic")}{vf("bp_diastolic", "BP diastolic")}{vf("pulse", "Pulse")}{vf("temp_c", "Temp °C", "0.1")}{vf("spo2", "SpO₂ %")}{vf("resp_rate", "Resp. rate")}</div>
            {enc && <div style={{ marginTop: 12 }}><button className="btn ghost" disabled={busy} onClick={saveVitals}><Activity size={16} aria-hidden /> Save vitals to {enc.id}</button></div>}
          </Panel>
          <Panel title="Symptoms">
            <div className="stack">
              <textarea className="input" value={symptoms} onChange={(e) => setSymptoms(e.target.value)} placeholder="What the patient reports, since when, how severe" aria-label="Symptoms" />
              <div className="row"><input className="input" style={{ maxWidth: 120 }} type="number" placeholder="Age" value={age} onChange={(e) => setAge(e.target.value)} aria-label="Age" />
                <button className="btn ai" disabled={busy || !symptoms.trim()} onClick={triage}><Sparkles size={16} aria-hidden /> Suggest triage</button></div>
            </div>
          </Panel>
          {result && (
            result.status === "escalated" ? (
              <div className="callout bad"><b>Emergency red flag: escalate now.</b><p>{result.message}</p>
                <p className="faint">Rules matched: {(result.data?.red_flags || []).join(", ")}</p></div>
            ) : (
              <AiBlock title="Triage suggestion" citations={result.citations} disclaimer={result.disclaimer} mode={result.mode}>
                <div className="row"><Status value={result.data?.urgency} /><b>{result.data?.department}</b></div>
                <ul>{(result.data?.reasons || []).map((r) => <li key={r}>{r}</li>)}</ul>
                {result.data?.follow_up_questions?.length > 0 && <p className="faint">Ask next: {result.data.follow_up_questions.join(" ")}</p>}
                {enc && <p className="faint">Saved as an AI-labelled note on {enc.id}.</p>}
              </AiBlock>
            )
          )}
        </div>
        <Panel title="Open encounters" pad={false}>
          {encs.loading ? <Loading /> : !encs.data?.length ? <Empty title="No open encounters">Patients appear here when reception checks them in.</Empty> : (
            <div style={{ maxHeight: "70vh", overflowY: "auto" }}><table className="table"><tbody>{encs.data.map((e) => (
              <tr key={e.id} className={`clickable ${enc?.id === e.id ? "selected" : ""}`} onClick={() => setEnc(e)}>
                <td><b>{e.patient_id}</b><div className="faint">{e.id} · {e.kind.toUpperCase()}</div></td><td className="faint num">{stamp(e.opened_at)}</td></tr>))}</tbody></table></div>
          )}
        </Panel>
      </div>
    </>
  );
}

export function Beds() {
  const wards = useApi("/v1/wards", { poll: 15000 });
  const [ward, setWard] = useState("W-GEN-A");
  const beds = useApi("/v1/beds", { params: { ward_id: ward } }, [ward]);
  const adms = useApi("/v1/admissions", { params: { status: "active" } });
  const [sel, setSel] = useState(null);
  const [patient, setPatient] = useState(null);
  const [reason, setReason] = useState("");
  const [run, busy] = useAction();
  const refresh = () => { wards.reload(); beds.reload(); adms.reload(); setSel(null); };
  const admission = sel && (adms.data || []).find((a) => a.bed_id === sel.id);

  return (
    <>
      <PageHead title="Beds and admissions" sub="One patient per bed. Discharge releases the bed for cleaning and triggers billing." />
      <div className="grid cols-4" style={{ marginBottom: 18 }}>
        {(wards.data || []).map((w) => (
          <button key={w.id} className="panel" style={{ textAlign: "left", padding: 14, cursor: "pointer", borderColor: ward === w.id ? "var(--teal)" : undefined }} onClick={() => setWard(w.id)}>
            <div className="row spread"><b>{w.name}</b><span className="faint">{w.occupied}/{w.total}</span></div>
            <div style={{ marginTop: 8 }}><Meter ratio={w.occupancy_ratio} /></div>
          </button>))}
      </div>
      <div className="split">
        <Panel title="Beds">
          {beds.loading ? <Loading /> : (
            <div className="ward">{(beds.data || []).map((b) => (
              <button key={b.id} className={`bed ${b.status}`} aria-pressed={sel?.id === b.id} onClick={() => setSel(b)}>
                <b>{b.label}</b>{b.status === "occupied" ? b.patient_id : b.status}</button>))}</div>
          )}
        </Panel>
        <Panel title={sel ? `Bed ${sel.label}` : "Select a bed"}>
          {!sel ? <Empty title="Pick a bed on the left" /> : sel.status === "free" ? (
            <div className="stack">
              {patient ? <div className="row spread"><span><b>{patient.name}</b> <span className="faint">{patient.id}</span></span>
                <button className="btn ghost small" onClick={() => setPatient(null)}>Change</button></div> : <PatientSearch onPick={setPatient} />}
              <input className="input" placeholder="Reason for admission" value={reason} onChange={(e) => setReason(e.target.value)} />
              <button className="btn" disabled={busy || !patient} onClick={async () => {
                if (await run(() => api("/v1/admissions", { method: "POST", body: { patient_id: patient.id, bed_id: sel.id, reason } }), "Patient admitted")) { setPatient(null); setReason(""); refresh(); }
              }}><BedDouble size={16} aria-hidden /> Admit to {sel.label}</button>
            </div>
          ) : sel.status === "occupied" && admission ? (
            <div className="stack">
              <dl className="kv"><dt>Patient</dt><dd>{admission.patient_id}</dd><dt>Admission</dt><dd>{admission.id}</dd>
                <dt>Since</dt><dd>{stamp(admission.admitted_at)} ({admission.days} day{admission.days > 1 ? "s" : ""})</dd><dt>Reason</dt><dd>{admission.reason || "—"}</dd></dl>
              <button className="btn" disabled={busy} onClick={async () => { if (await run(() => api(`/v1/admissions/${admission.id}/discharge`, { method: "POST" }), "Discharged; bed set to cleaning")) refresh(); }}>Discharge</button>
            </div>
          ) : (
            <div className="stack"><p className="muted">This bed is {sel.status}.</p>
              <button className="btn ghost" disabled={busy} onClick={async () => { if (await run(() => api(`/v1/beds/${sel.id}`, { method: "PUT", body: { status: "free" } }), "Bed ready")) refresh(); }}>Mark ready</button></div>
          )}
        </Panel>
      </div>
    </>
  );
}
