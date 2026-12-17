import { useState } from "react";
import { FileText, Sparkles } from "lucide-react";
import { api, getSession, openPdf } from "../api.js";
import { AiBlock, Empty, Loading, PageHead, Panel, Status, day, inr, useAction, useApi, when } from "../ui.jsx";
import { Chat, NotificationList } from "./shared.jsx";

export function PatientAssistant() {
  const name = getSession()?.user?.name?.split(" ")[0];
  return (
    <>
      <PageHead title={`Hello ${name || ""}`.trim()} sub="Book or change appointments, ask about the hospital, or check your bills and released results." />
      <Chat sessionKey="patient" intro="Tell me what you need, for example a doctor, a date and a time of day. I always ask before booking anything."
            suggestions={["I need a skin doctor tomorrow morning", "Show my appointments", "What are the visiting hours?", "Explain my latest bill", "Are my lab results ready?"]} />
    </>
  );
}

export function PatientAppointments() {
  const { data, loading, reload } = useApi("/v1/appointments", { params: { limit: 50 } });
  const [run, busy] = useAction();
  const upcoming = (data || []).filter((a) => ["booked", "checked_in"].includes(a.status));
  const past = (data || []).filter((a) => !["booked", "checked_in"].includes(a.status));
  return (
    <>
      <PageHead title="My appointments" sub="Cancel free of charge up to 2 hours before your visit. Use the assistant to reschedule." />
      <Panel title="Upcoming" pad={false}>
        {loading ? <Loading /> : !upcoming.length ? <Empty title="No upcoming appointments">Ask the assistant to book one.</Empty> : (
          <table className="table"><thead><tr><th>When</th><th>Doctor</th><th>Department</th><th>Status</th><th /></tr></thead>
            <tbody>{upcoming.map((a) => (
              <tr key={a.id}><td><b>{when(a.slot_start)}</b><div className="faint">{a.id}</div></td><td>{a.doctor_name}</td>
                <td>{a.department_id.replace("DEP-", "")}</td><td><Status value={a.status} /></td>
                <td className="num">{a.status === "booked" && <button className="btn ghost small" disabled={busy}
                  onClick={async () => { if (await run(() => api(`/v1/appointments/${a.id}/cancel`, { method: "POST" }), "Appointment cancelled")) reload(); }}>Cancel</button>}</td></tr>
            ))}</tbody></table>
        )}
      </Panel>
      {past.length > 0 && <div style={{ marginTop: 18 }}><Panel title="History" pad={false}>
        <table className="table"><tbody>{past.map((a) => <tr key={a.id}><td>{when(a.slot_start)}</td><td>{a.doctor_name}</td><td><Status value={a.status} /></td></tr>)}</tbody></table>
      </Panel></div>}
    </>
  );
}

export function PatientRecords() {
  const pid = getSession()?.user?.patient_id;
  const results = useApi(`/v1/lab/results`, { params: { patient_id: pid } });
  const summary = useApi(`/v1/emr/patients/${pid}/summary`);
  return (
    <>
      <PageHead title="My results and records" sub="Results appear here after your doctor has reviewed them." />
      <div className="grid cols-2">
        <Panel title="Lab results">
          {results.loading ? <Loading /> : !results.data?.length ? <Empty title="No lab tests yet" /> : (
            <div className="stack">{results.data.map((o) => (
              <div key={o.id} className="stack" style={{ borderBottom: "1px solid var(--line-2)", paddingBottom: 12 }}>
                <div className="row spread"><b>{o.tests.join(", ")}</b><span className="faint">{day(o.ordered_at)}</span></div>
                {o.results ? (
                  <>
                    <table className="table"><tbody>{o.results.map((r) => (
                      <tr key={r.test}><td>{r.name}</td><td className={`num flag-${r.flag}`}>{r.value} {r.unit}</td><td className="faint">{r.range}</td></tr>))}</tbody></table>
                    {o.explanation && <AiBlock title="Explanation reviewed by your doctor"><p style={{ whiteSpace: "pre-wrap" }}>{o.explanation}</p></AiBlock>}
                  </>
                ) : <p className="muted">Awaiting your doctor's review.</p>}
              </div>))}</div>
          )}
        </Panel>
        <Panel title="Visits and prescriptions">
          {summary.loading ? <Loading /> : (
            <div className="stack">
              {(summary.data?.prescriptions || []).map((r) => (
                <div key={r.id}><div className="row spread"><b>Prescription {r.id}</b><Status value={r.status} /></div>
                  <ul style={{ margin: "6px 0 0" }}>{r.items.map((i) => <li key={i.drug_name}>{i.drug_name}: {i.dose_mg} mg, {i.frequency_per_day}× a day for {i.days} days</li>)}</ul></div>))}
              {(summary.data?.visits || []).filter((v) => v.summary).map((v) => (
                <AiBlock key={v.id} title={`Visit summary ${day(v.date)} (approved by your doctor)`}><p style={{ whiteSpace: "pre-wrap" }}>{v.summary}</p></AiBlock>))}
              {(summary.data?.discharge_summaries || []).map((d) => (
                <AiBlock key={d.admission_id} title={`Discharge summary ${d.admission_id} (approved)`}><p style={{ whiteSpace: "pre-wrap" }}>{d.summary}</p></AiBlock>))}
              {!summary.data?.prescriptions?.length && !summary.data?.visits?.some((v) => v.summary) && <Empty title="Nothing here yet" />}
            </div>
          )}
        </Panel>
      </div>
    </>
  );
}

export function PatientBills() {
  const { data, loading } = useApi("/v1/invoices");
  const [explained, setExplained] = useState({});
  const [run, busy] = useAction();
  async function explain(id) {
    const r = await run(() => api("/v1/agents/billing_insurance/invoke", { method: "POST", body: { task: "explain_bill", args: { invoice_id: id } } }));
    if (r) setExplained((x) => ({ ...x, [id]: r }));
  }
  return (
    <>
      <PageHead title="My bills" sub="Download an invoice or get a plain-language explanation that matches it line by line." />
      {loading ? <Loading /> : !data?.length ? <Panel><Empty title="No bills yet" /></Panel> : (
        <div className="stack">{data.map((i) => (
          <Panel key={i.id} title={`${i.id} · ${i.type.toUpperCase()}`} actions={<>
            <button className="btn ghost small" onClick={() => openPdf(`/v1/invoices/${i.id}/pdf`)}><FileText size={15} aria-hidden /> PDF</button>
            <button className="btn ai small" disabled={busy} onClick={() => explain(i.id)}><Sparkles size={15} aria-hidden /> Explain this bill</button></>}>
            <div className="grid cols-3"><div><span className="faint">Total</span><div><b>{inr(i.total)}</b></div></div>
              <div><span className="faint">Paid</span><div>{inr(i.paid)}</div></div><div><span className="faint">Balance</span><div><Status value={i.status} /> {inr(i.balance)}</div></div></div>
            {explained[i.id] && <div style={{ marginTop: 12 }}><AiBlock title="Bill explanation" mode={explained[i.id].mode}><p style={{ whiteSpace: "pre-wrap" }}>{explained[i.id].message}</p></AiBlock></div>}
          </Panel>))}</div>
      )}
    </>
  );
}

export function PatientInbox() {
  return (<><PageHead title="Messages" sub="Confirmations, reminders and updates sent to you." /><Panel pad={false}><NotificationList /></Panel></>);
}
