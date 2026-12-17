import { useState } from "react";
import { UserPlus } from "lucide-react";
import { api } from "../api.js";
import { Empty, Field, Loading, PageHead, Panel, Status, addDays, todayIso, useAction, useApi, when, time } from "../ui.jsx";
import { PatientSearch } from "./shared.jsx";

const blank = { first_name: "", last_name: "", dob: "", gender: "female", phone: "", email: "", address: "", insurance_id: "", consent_given: false, reminder_channel: "sms" };

export function Register({ go }) {
  const [f, setF] = useState(blank);
  const [created, setCreated] = useState(null);
  const [dup, setDup] = useState(null);
  const [run, busy] = useAction();
  const set = (k) => (e) => setF({ ...f, [k]: e.target.type === "checkbox" ? e.target.checked : e.target.value });
  async function submit(e) {
    e.preventDefault();
    setDup(null);
    try {
      const body = Object.fromEntries(Object.entries(f).map(([k, v]) => [k, v === "" ? null : v]));
      const p = await api("/v1/patients", { method: "POST", body });
      setCreated(p);
      setF(blank);
    } catch (err) {
      if (err.code === "DB_CONFLICT") setDup(err.message);
      else run(() => Promise.reject(err));
    }
  }
  return (
    <>
      <PageHead title="Register a patient" sub="We check name, date of birth and phone to avoid duplicate records." />
      <div className="split">
        <Panel title="Patient details">
          <form className="stack" onSubmit={submit}>
            <div className="form-grid">
              <Field label="First name"><input className="input" required value={f.first_name} onChange={set("first_name")} /></Field>
              <Field label="Last name"><input className="input" required value={f.last_name} onChange={set("last_name")} /></Field>
              <Field label="Date of birth"><input className="input" type="date" required value={f.dob} onChange={set("dob")} /></Field>
              <Field label="Gender"><select className="input" value={f.gender} onChange={set("gender")}><option>female</option><option>male</option><option>other</option></select></Field>
              <Field label="Mobile"><input className="input" required minLength={8} value={f.phone} onChange={set("phone")} placeholder="+91 9…" /></Field>
              <Field label="Email (optional)"><input className="input" type="email" value={f.email} onChange={set("email")} /></Field>
              <Field label="Insurance policy (optional)"><input className="input" value={f.insurance_id} onChange={set("insurance_id")} /></Field>
              <Field label="Reminders by"><select className="input" value={f.reminder_channel} onChange={set("reminder_channel")}><option value="sms">SMS</option><option value="email">Email</option></select></Field>
            </div>
            <Field label="Address (optional)"><input className="input" value={f.address} onChange={set("address")} /></Field>
            <label className="check"><input type="checkbox" checked={f.consent_given} onChange={set("consent_given")} /> Patient consents to data processing for care and reminders</label>
            {dup && <div className="callout warn">{dup}</div>}
            <div><button className="btn" disabled={busy || !f.consent_given}><UserPlus size={16} aria-hidden /> Register patient</button></div>
          </form>
        </Panel>
        <Panel title="Last registered">
          {created ? (
            <div className="stack">
              <div className="callout ok"><b>{created.name}</b> is registered as <b>{created.id}</b>.</div>
              <button className="btn ghost" onClick={() => go("book", { patient: created })}>Book an appointment for {created.first_name}</button>
            </div>
          ) : <Empty title="No patient registered yet in this session" />}
        </Panel>
      </div>
    </>
  );
}

export function Book({ params }) {
  const [patient, setPatient] = useState(params?.patient || null);
  const [dept, setDept] = useState("General Medicine");
  const [date, setDate] = useState(todayIso());
  const deps = useApi("/v1/departments");
  const slots = useApi(patient ? "/v1/appointments/search" : null, { params: { date, department: dept, limit: 40 } }, [patient?.id]);
  const [run, busy] = useAction();
  async function book(s) {
    const r = await run(() => api("/v1/appointments", { method: "POST", body: { slot_id: s.id, patient_id: patient.id, channel: "reception" } }),
      (a) => `Booked ${a.id} with ${a.doctor_name}`);
    if (r) slots.reload();
  }
  return (
    <>
      <PageHead title="Book or walk-in" sub="Pick the patient, then a free slot. Taken slots are refused even if two desks click at once." />
      <div className="split">
        <Panel title="Free slots" pad={false}>
          <div className="panel-body row">
            <select className="input" style={{ maxWidth: 240 }} value={dept} onChange={(e) => setDept(e.target.value)} aria-label="Department">
              {(deps.data || []).map((d) => <option key={d.id}>{d.name}</option>)}
            </select>
            <input type="date" className="input" style={{ maxWidth: 180 }} min={todayIso()} max={addDays(14)} value={date} onChange={(e) => setDate(e.target.value)} aria-label="Date" />
          </div>
          {!patient ? <Empty title="Choose a patient first" /> : slots.loading ? <Loading /> : !slots.data?.free_slots?.length ? <Empty title="No free slots">Try another date or department.</Empty> : (
            <table className="table"><thead><tr><th>Time</th><th>Doctor</th><th>Fee</th><th /></tr></thead>
              <tbody>{slots.data.free_slots.map((s) => (
                <tr key={s.id}><td><b>{time(s.start)}</b></td><td>{s.doctor_name}</td><td className="faint">₹{s.consult_fee}</td>
                  <td className="num"><button className="btn small" disabled={busy} onClick={() => book(s)}>Book</button></td></tr>))}</tbody></table>
          )}
        </Panel>
        <Panel title="Patient">
          {patient ? (
            <div className="stack"><div><b>{patient.name}</b><div className="faint">{patient.id} · born {patient.dob}</div></div>
              <button className="btn ghost small" onClick={() => setPatient(null)}>Change patient</button></div>
          ) : <PatientSearch onPick={setPatient} />}
        </Panel>
      </div>
    </>
  );
}

export function Queue() {
  const [date, setDate] = useState(todayIso());
  const { data, loading, reload } = useApi("/v1/appointments", { params: { date, limit: 200 }, poll: 10000 });
  const [run, busy] = useAction();
  const act = (a, path, msg) => run(() => api(`/v1/appointments/${a.id}/${path}`, { method: "POST" }), msg).then((r) => r && reload());
  const rows = (data || []).filter((a) => a.status !== "cancelled");
  return (
    <>
      <PageHead title="Front desk queue" sub="Check patients in when they arrive. Check-in opens their encounter for the doctor.">
        <input type="date" className="input" value={date} onChange={(e) => setDate(e.target.value)} aria-label="Date" />
      </PageHead>
      <Panel pad={false}>
        {loading ? <Loading /> : !rows.length ? <Empty title="No appointments for this day" /> : (
          <div className="table-wrap"><table className="table"><thead><tr><th>Time</th><th>Patient</th><th>Doctor</th><th>Channel</th><th>Status</th><th /></tr></thead>
            <tbody>{rows.map((a) => (
              <tr key={a.id}><td><b>{time(a.slot_start)}</b></td><td>{a.patient_id}<div className="faint">{a.id}</div></td><td>{a.doctor_name}</td>
                <td className="faint">{a.channel}</td><td><Status value={a.status} /></td>
                <td className="num"><div className="row" style={{ justifyContent: "flex-end" }}>
                  {a.status === "booked" && <><button className="btn small" disabled={busy} onClick={() => act(a, "checkin", "Checked in")}>Check in</button>
                    <button className="btn ghost small" disabled={busy} onClick={() => act(a, "noshow", "Marked as no-show")}>No-show</button></>}
                </div></td></tr>))}</tbody></table></div>
        )}
      </Panel>
    </>
  );
}
