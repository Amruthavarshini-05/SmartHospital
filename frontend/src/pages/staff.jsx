import { useEffect, useMemo, useState } from "react";
import { CheckCircle2, ClipboardCheck, FlaskConical, PackagePlus, Receipt, RefreshCw, Sparkles } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, openPdf } from "../api.js";
import { AiBlock, Empty, Field, Loading, PageHead, Panel, Reading, Status, inr, stamp, useAction, useApi } from "../ui.jsx";
import { PatientSearch } from "./shared.jsx";

// ================================================================ LAB
export function LabWorklist() {
  const orders = useApi("/v1/lab/orders", { params: { status: "ordered,collected" }, poll: 8000 });
  const ranges = useApi("/v1/lab/reference-ranges");
  const [sel, setSel] = useState(null);
  const [vals, setVals] = useState({});
  const [run, busy] = useAction();
  const rmap = useMemo(() => Object.fromEntries((ranges.data || []).map((r) => [r.code, r])), [ranges.data]);
  const flag = (code, v) => {
    const r = rmap[code]; if (!r || v === "" || v === undefined) return null; const x = Number(v);
    if (x <= r.critical_low || x >= r.critical_high) return "critical"; if (x < r.low) return "low"; if (x > r.high) return "high"; return "normal";
  };
  const order = (orders.data || []).find((o) => o.id === sel);
  useEffect(() => { setVals({}); }, [sel]);
  return (
    <>
      <PageHead title="Lab worklist" sub="Enter results with live range checks. Critical values alert the ordering doctor immediately." />
      <div className="split">
        <Panel title="Pending orders" pad={false}>
          {orders.loading ? <Loading /> : !orders.data?.length ? <Empty title="No pending orders">New orders arrive automatically from doctors.</Empty> : (
            <table className="table"><tbody>{orders.data.map((o) => (
              <tr key={o.id} className={`clickable ${sel === o.id ? "selected" : ""}`} onClick={() => setSel(o.id)}>
                <td><b>{o.id}</b><div className="faint">{o.patient_id} · {o.tests.join(", ")}</div></td><td><Status value={o.status} /></td><td className="num faint">{stamp(o.ordered_at)}</td></tr>))}</tbody></table>
          )}
        </Panel>
        <Panel title={order ? `Results for ${order.id}` : "Select an order"}>
          {!order ? <Empty title="Choose an order from the list" /> : (
            <div className="stack">
              {order.status === "ordered" && <button className="btn ghost" disabled={busy} onClick={async () => { if (await run(() => api(`/v1/lab/orders/${order.id}/collect`, { method: "POST" }), "Sample collected")) orders.reload(); }}>Mark sample collected</button>}
              {order.tests.map((t) => {
                const r = rmap[t]; const f = flag(t, vals[t]);
                return (
                  <div key={t} className="row" style={{ alignItems: "flex-end" }}>
                    <Field label={`${r?.name || t} (${r?.unit || ""})`}><input className="input" type="number" step="any" value={vals[t] ?? ""} onChange={(e) => setVals({ ...vals, [t]: e.target.value })} /></Field>
                    <span className="faint">range {r?.low}–{r?.high}</span>{f && <Status value={f} />}
                  </div>);
              })}
              <div><button className="btn" disabled={busy || order.tests.some((t) => vals[t] === undefined || vals[t] === "")} onClick={async () => {
                const r = await run(() => api(`/v1/lab/orders/${order.id}/results`, { method: "POST", body: { results: order.tests.map((t) => ({ test: t, value: Number(vals[t]) })) } }),
                  (x) => x.critical_alerts ? `Saved. ${x.critical_alerts} critical value(s): doctor is being alerted.` : "Results saved and sent to the doctor");
                if (r) { setSel(null); orders.reload(); } }}><FlaskConical size={16} aria-hidden /> Save results</button></div>
            </div>
          )}
        </Panel>
      </div>
    </>
  );
}

// ================================================================ PHARMACY
export function PharmacyQueue() {
  const q = useApi("/v1/pharmacy/queue", { poll: 8000 });
  const [sel, setSel] = useState(null);
  const [reason, setReason] = useState("");
  const [removed, setRemoved] = useState([]);
  const [run, busy] = useAction();
  const rx = (q.data || []).find((r) => r.rx_id === sel) || (q.data || [])[0];
  useEffect(() => { setReason(""); setRemoved([]); }, [rx?.rx_id]);
  const review = rx?.safety_review;
  const serious = (review?.warnings || []).filter((w) => ["major", "contraindicated"].includes(w.severity));
  async function verify(decision) {
    const body = { decision, reason: reason || undefined };
    if (decision === "adjust") body.items = rx.items.filter((i) => !removed.includes(i.drug_id));
    if (await run(() => api(`/v1/pharmacy/prescriptions/${rx.rx_id}/verify`, { method: "POST", body }), `Prescription ${decision === "reject" ? "rejected" : "verified"}`)) q.reload();
  }
  return (
    <>
      <PageHead title="Prescription queue" sub="Each prescription is checked by the Pharmacy Safety Agent. You approve, adjust or override with a reason." />
      <div className="split">
        <Panel title={rx ? `Prescription ${rx.rx_id}` : "Queue"}>
          {!rx ? <Empty title="Queue is empty">New prescriptions arrive here as soon as a doctor issues them.</Empty> : (
            <div className="stack">
              <p className="faint">Patient {rx.patient_id} · received {stamp(rx.received_at)} · <Status value={rx.status} /></p>
              <table className="table"><tbody>{rx.items.map((i) => (
                <tr key={i.drug_id} style={{ opacity: removed.includes(i.drug_id) ? 0.45 : 1 }}><td><b>{i.drug_name}</b></td><td>{i.dose_mg} mg × {i.frequency_per_day}/day</td><td>{i.days} days</td><td className="num">qty {i.quantity}</td>
                  <td className="num">{rx.status === "pending" && <label className="check faint"><input type="checkbox" checked={removed.includes(i.drug_id)} onChange={(e) => setRemoved(e.target.checked ? [...removed, i.drug_id] : removed.filter((d) => d !== i.drug_id))} /> remove</label>}</td></tr>))}</tbody></table>
              {review ? (
                <AiBlock title="Safety review" citations={[...new Set(review.warnings.map((w) => w.source).filter(Boolean))]} disclaimer="Decision support only. The pharmacist decides.">
                  <p>{review.summary}</p>
                  {review.warnings.length > 0 && <ul>{review.warnings.map((w, k) => <li key={k}><Status value={w.severity} /> {w.message} <span className="faint">({w.drugs.join(" + ")})</span></li>)}</ul>}
                </AiBlock>
              ) : <p className="typing">Safety review in progress…</p>}
              {rx.status === "pending" && (
                <>
                  <input className="input" placeholder="Reason (required to adjust, override or reject)" value={reason} onChange={(e) => setReason(e.target.value)} />
                  <div className="row">
                    <button className="btn" disabled={busy || serious.length > 0} title={serious.length ? "Resolve serious warnings first" : ""} onClick={() => verify("approve")}><CheckCircle2 size={16} aria-hidden /> Approve</button>
                    <button className="btn ghost" disabled={busy || !reason || !removed.length} onClick={() => verify("adjust")}>Adjust (remove selected)</button>
                    <button className="btn ghost" disabled={busy || !reason} onClick={() => verify("override")}>Override with reason</button>
                    <button className="btn ghost" disabled={busy || !reason} onClick={() => verify("reject")}>Reject</button>
                  </div>
                </>
              )}
              {rx.status === "verified" && <div><button className="btn" disabled={busy} onClick={async () => { if (await run(() => api("/v1/pharmacy/dispense", { method: "POST", body: { prescription_id: rx.rx_id } }), "Dispensed; stock updated and charges sent to billing")) q.reload(); }}>Dispense</button>
                {rx.decision_reason && <p className="faint">Decision: {rx.decision} – {rx.decision_reason}</p>}</div>}
            </div>
          )}
        </Panel>
        <Panel title="Waiting" pad={false}>
          {!q.data?.length ? <Empty title="Nothing waiting" /> : (
            <table className="table"><tbody>{q.data.map((r) => {
              const s = (r.safety_review?.warnings || []).filter((w) => ["major", "contraindicated"].includes(w.severity)).length;
              return <tr key={r.rx_id} className={`clickable ${rx?.rx_id === r.rx_id ? "selected" : ""}`} onClick={() => setSel(r.rx_id)}>
                <td><b>{r.rx_id}</b><div className="faint">{r.patient_id} · {r.items.length} item(s)</div></td>
                <td>{s ? <span className="pill bad">{s} serious</span> : r.safety_review ? <span className="pill ok">checked</span> : <span className="pill warn">checking</span>}</td>
                <td><Status value={r.status} /></td></tr>;
            })}</tbody></table>
          )}
        </Panel>
      </div>
    </>
  );
}

export function Stock() {
  const { data, loading, reload } = useApi("/v1/pharmacy/stock");
  const [run, busy] = useAction();
  return (
    <>
      <PageHead title="Stock" sub="Drugs at or below the reorder level raise a low-stock event and appear in the operations brief." />
      <Panel pad={false}>
        {loading ? <Loading /> : (
          <table className="table"><thead><tr><th>Drug</th><th>Category</th><th className="num">Stock</th><th className="num">Reorder at</th><th /></tr></thead>
            <tbody>{data.map((d) => (
              <tr key={d.id}><td><b>{d.name}</b></td><td className="faint">{d.category}</td><td className={`num ${d.low_stock ? "flag-critical_high" : ""}`}>{d.stock}</td><td className="num faint">{d.reorder_level}</td>
                <td className="num"><button className="btn ghost small" disabled={busy} onClick={async () => { if (await run(() => api(`/v1/pharmacy/stock/${d.id}`, { method: "PUT", body: { add: 500 } }), `Added 500 ${d.name}`)) reload(); }}><PackagePlus size={14} aria-hidden /> +500</button></td></tr>))}</tbody></table>
        )}
      </Panel>
    </>
  );
}

// ================================================================ BILLING
const DOCS = ["itemised_bill", "prescription", "id_proof", "insurance_card", "discharge_summary", "admission_note", "investigation_reports"];

export function BillingDesk() {
  const [patient, setPatient] = useState(null);
  const charges = useApi(patient ? "/v1/charges" : null, { params: { patient_id: patient?.id } }, [patient?.id]);
  const invoices = useApi(patient ? "/v1/invoices" : null, { params: { patient_id: patient?.id } }, [patient?.id]);
  const adms = useApi("/v1/admissions", { params: { status: "active,discharged" } });
  const [inv, setInv] = useState(null);
  const [docs, setDocs] = useState(["itemised_bill", "id_proof"]);
  const [policy, setPolicy] = useState("");
  const [pre, setPre] = useState(null);
  const [exp, setExp] = useState(null);
  const [run, busy] = useAction();
  const unbilled = charges.data || [];
  const admIds = [...new Set(unbilled.map((c) => c.admission_id).filter(Boolean))];

  async function generate(type, admission_id) {
    const r = await run(() => api("/v1/invoices", { method: "POST", body: { patient_id: patient.id, type, admission_id } }), (x) => `Invoice ${x.id} generated: ${inr(x.total)}`);
    if (r) { setInv(r); charges.reload(); invoices.reload(); setPre(null); setExp(null); }
  }
  return (
    <>
      <PageHead title="Billing desk" sub="Charges arrive automatically from consultations, lab, pharmacy and bed events." />
      <div className="split">
        <div className="stack">
          <Panel title="Patient">{patient ? <div className="row spread"><span><b>{patient.name}</b> <span className="faint">{patient.id}</span></span><button className="btn ghost small" onClick={() => { setPatient(null); setInv(null); }}>Change</button></div>
            : <PatientSearch onPick={setPatient} />}
            {!patient && adms.data?.length > 0 && <p className="faint" style={{ marginTop: 10 }}>Recent inpatients: {adms.data.slice(0, 6).map((a) => a.patient_id).join(", ")}</p>}</Panel>
          {patient && (
            <Panel title="Unbilled charges" actions={<>
              {unbilled.some((c) => !c.admission_id) && <button className="btn small" disabled={busy} onClick={() => generate("opd")}><Receipt size={14} aria-hidden /> OPD invoice</button>}
              {admIds.map((a) => <button key={a} className="btn small" disabled={busy} onClick={() => generate("ipd", a)}>IPD invoice {a}</button>)}</>} pad={false}>
              {!unbilled.length ? <Empty title="No unbilled charges" /> : (
                <table className="table"><tbody>{unbilled.map((c) => <tr key={c.id}><td><b>{c.code}</b><div className="faint">{c.description}</div></td><td className="num">{c.qty} × {inr(c.unit_price)}</td><td className="num"><b>{inr(c.amount)}</b></td></tr>)}</tbody></table>
              )}
            </Panel>
          )}
          {inv && (
            <Panel title={`Invoice ${inv.id}`} actions={<button className="btn ghost small" onClick={() => openPdf(`/v1/invoices/${inv.id}/pdf`)}>PDF</button>}>
              <div className="stack">
                <div className="row"><b>{inr(inv.total)}</b><Status value={inv.status} /><span className="faint">paid {inr(inv.paid)}</span></div>
                <div className="row">
                  <button className="btn ai small" disabled={busy} onClick={async () => { const r = await run(() => api("/v1/agents/billing_insurance/invoke", { method: "POST", body: { task: "explain_bill", args: { invoice_id: inv.id } } })); if (r) setExp(r); }}><Sparkles size={14} aria-hidden /> Explain bill</button>
                  {inv.balance > 0 && <button className="btn ghost small" disabled={busy} onClick={async () => { const r = await run(() => api("/v1/payments", { method: "POST", body: { invoice_id: inv.id, amount: inv.balance, method: "upi" } }), "Payment recorded"); if (r) { setInv(r); invoices.reload(); } }}>Record full payment (UPI)</button>}
                </div>
                {exp && <AiBlock title="Bill explanation" mode={exp.mode}><p style={{ whiteSpace: "pre-wrap" }}>{exp.message}</p></AiBlock>}
              </div>
            </Panel>
          )}
        </div>
        <Panel title="Insurance claim pre-check">
          {!inv ? <Empty title="Generate or pick an invoice first" /> : (
            <div className="stack">
              <Field label="Policy number"><input className="input" value={policy} onChange={(e) => setPolicy(e.target.value)} placeholder="INS-…" /></Field>
              <div><label className="faint">Documents attached</label>
                {DOCS.map((d) => <label key={d} className="check"><input type="checkbox" checked={docs.includes(d)} onChange={(e) => setDocs(e.target.checked ? [...docs, d] : docs.filter((x) => x !== d))} /> {d.replace(/_/g, " ")}</label>)}</div>
              <button className="btn ai" disabled={busy} onClick={async () => { const r = await run(() => api("/v1/agents/billing_insurance/invoke", { method: "POST", body: { task: "precheck", args: { invoice_id: inv.id, documents: docs, insurance_id: policy || undefined } } })); if (r) setPre(r); }}><ClipboardCheck size={16} aria-hidden /> Run pre-check</button>
              {pre && <AiBlock title="Pre-check result" disclaimer={pre.status === "awaiting_approval" ? "Ready: approve the submission under Approvals." : undefined}><p style={{ whiteSpace: "pre-wrap" }}>{pre.message}</p></AiBlock>}
            </div>
          )}
          {patient && invoices.data?.length > 0 && <div style={{ marginTop: 16 }}><h3>Previous invoices</h3>
            <table className="table"><tbody>{invoices.data.map((i) => <tr key={i.id} className="clickable" onClick={() => { setInv(i); setPre(null); setExp(null); }}><td>{i.id}</td><td>{i.type}</td><td className="num">{inr(i.total)}</td><td><Status value={i.status} /></td></tr>)}</tbody></table></div>}
        </Panel>
      </div>
    </>
  );
}

// ================================================================ ADMIN
export function Operations() {
  const occ = useApi("/v1/occupancy", { poll: 20000 });
  const opd = useApi("/v1/appointments/stats", { poll: 20000 });
  const lab = useApi("/v1/lab/stats", { poll: 20000 });
  const ph = useApi("/v1/pharmacy/stats", { poll: 20000 });
  const bill = useApi("/v1/billing/stats", { poll: 20000 });
  const [brief, setBrief] = useState(null);
  const [run, busy] = useAction();
  const channels = Object.entries(opd.data?.by_channel || {}).map(([k, v]) => ({ name: k, bookings: v }));
  const wards = Object.entries(occ.data?.wards || {}).map(([k, v]) => ({ name: k.replace("W-", ""), occupied: v.occupied, free: v.total - v.occupied }));
  const o = occ.data?.overall_ratio ?? 0;
  return (
    <>
      <PageHead title="Hospital operations" sub="Live figures from each service. The brief cites the query behind every number.">
        <button className="btn ai" disabled={busy} onClick={async () => { const r = await run(() => api("/v1/ops/brief")); if (r) setBrief(r); }}><Sparkles size={16} aria-hidden /> Generate operations brief</button>
      </PageHead>
      <div className="grid cols-4" style={{ marginBottom: 18 }}>
        <Panel pad={false}><Reading value={`${Math.round(o * 100)}%`} label={`Bed occupancy (${occ.data?.occupied ?? "–"} of ${occ.data?.total_beds ?? "–"})`} tone={o >= 0.85 ? "bad" : o >= 0.7 ? "warn" : "good"} /></Panel>
        <Panel pad={false}><Reading value={opd.data?.booked_total} label={`OPD visits today · ${opd.data?.waiting_now ?? 0} waiting`} /></Panel>
        <Panel pad={false}><Reading value={lab.data?.avg_turnaround_min != null ? `${lab.data.avg_turnaround_min} min` : "—"} label={`Lab turnaround · ${lab.data?.pending_orders ?? 0} pending`} tone={(lab.data?.critical_alerts_24h?.late ?? 0) > 0 ? "bad" : undefined} /></Panel>
        <Panel pad={false}><Reading value={inr(bill.data?.billed_today)} label={`Billed today · collected ${inr(bill.data?.collected_today)}`} /></Panel>
      </div>
      {brief && (
        <div style={{ marginBottom: 18 }}>
          <AiBlock title="Operations brief" mode={brief.mode} disclaimer="Advisory only. Figures link to their source query.">
            <h3 style={{ color: brief.data?.surge_warnings?.length ? "var(--critical)" : undefined }}>{brief.data?.brief?.headline}</h3>
            <ul>{(brief.data?.brief?.bullets || []).map((b, i) => <li key={i}>{b.text} <span className="faint">[{b.source}]</span></li>)}</ul>
            <b>Recommendations</b><ul>{(brief.data?.brief?.recommendations || []).map((r) => <li key={r}>{r}</li>)}</ul>
          </AiBlock>
        </div>
      )}
      <div className="grid cols-2">
        <Panel title="Beds by ward">
          <div style={{ height: 240 }}><ResponsiveContainer><BarChart data={wards} margin={{ left: -20 }}>
            <CartesianGrid stroke="#e9efee" vertical={false} /><XAxis dataKey="name" tick={{ fontSize: 12 }} /><YAxis allowDecimals={false} tick={{ fontSize: 12 }} /><Tooltip />
            <Bar dataKey="occupied" stackId="a" fill="#0e6e68" radius={[0, 0, 0, 0]} /><Bar dataKey="free" stackId="a" fill="#cfe4e1" radius={[4, 4, 0, 0]} /></BarChart></ResponsiveContainer></div>
        </Panel>
        <Panel title="Bookings by channel today">
          {!channels.length ? <Empty title="No bookings yet today" /> : (
            <div style={{ height: 240 }}><ResponsiveContainer><BarChart data={channels} layout="vertical" margin={{ left: 10 }}>
              <CartesianGrid stroke="#e9efee" horizontal={false} /><XAxis type="number" allowDecimals={false} tick={{ fontSize: 12 }} /><YAxis type="category" dataKey="name" tick={{ fontSize: 12 }} width={80} /><Tooltip />
              <Bar dataKey="bookings" fill="#0e6e68" radius={[0, 4, 4, 0]} /></BarChart></ResponsiveContainer></div>
          )}
        </Panel>
        <Panel title="OPD by department" pad={false}>
          <table className="table"><thead><tr><th>Department</th><th className="num">Booked</th><th className="num">Checked in</th><th className="num">No-show</th><th className="num">Avg wait</th></tr></thead>
            <tbody>{Object.entries(opd.data?.departments || {}).map(([d, v]) => <tr key={d}><td>{d.replace("DEP-", "")}</td><td className="num">{v.booked}</td><td className="num">{v.checked_in}</td><td className="num">{v.no_show}</td><td className="num">{v.avg_wait_min != null ? `${v.avg_wait_min} min` : "—"}</td></tr>)}</tbody></table>
        </Panel>
        <Panel title="Stock alerts" pad={false}>
          {!ph.data?.low_stock?.length ? <Empty title="All drugs above reorder level" /> : (
            <table className="table"><tbody>{ph.data.low_stock.map((s) => <tr key={s.drug_id}><td>{s.name}</td><td className="num flag-critical_high">{s.stock}</td><td className="num faint">reorder at {s.reorder_level}</td></tr>)}</tbody></table>
          )}
        </Panel>
      </div>
    </>
  );
}

export function AuditView() {
  const { data, loading } = useApi("/v1/audit");
  const users = useApi("/v1/users");
  return (
    <>
      <PageHead title="Access and audit" sub="Sign-in audit from the identity service. Per-record access audit lives in each service's audit table and the Security dashboard." />
      <div className="split">
        <Panel title="Recent sign-ins" pad={false}>
          {loading ? <Loading /> : (
            <div className="table-wrap"><table className="table"><thead><tr><th>When</th><th>User</th><th>Role</th><th>Outcome</th><th>Source</th></tr></thead>
              <tbody>{(data || []).slice(0, 80).map((r, i) => <tr key={i}><td className="faint">{stamp(r.ts)}</td><td>{r.actor}</td><td>{r.role}</td><td><Status value={r.outcome === "success" ? "ok" : "failed"} /></td><td className="faint">{r.source_ip}</td></tr>)}</tbody></table></div>
          )}
        </Panel>
        <Panel title="Users and roles" pad={false}>
          <table className="table"><tbody>{(users.data || []).map((u) => <tr key={u.id}><td><b>{u.username}</b><div className="faint">{u.name}</div></td><td>{u.role}</td></tr>)}</tbody></table>
        </Panel>
      </div>
    </>
  );
}

// ================================================================ SRE
const SERVICES = ["identity", "patient", "doctor", "appointment", "emr", "lab", "pharmacy", "billing", "bed", "notification"];

export function PlatformHealth() {
  const [health, setHealth] = useState(null);
  const [failed, setFailed] = useState({});
  const [run, busy] = useAction();
  async function load() {
    try { setHealth(await fetch("/api/platform/health").then((r) => r.json())); } catch { setHealth(null); }
    const out = {};
    await Promise.all(SERVICES.map(async (s) => { try { out[s] = await api(`/x/${s}/v1/admin/failed-work`); } catch { out[s] = null; } }));
    setFailed(out);
  }
  useEffect(() => { load(); const t = setInterval(load, 15000); return () => clearInterval(t); }, []);
  const items = Object.entries(failed).flatMap(([s, rows]) => (rows || []).map((r) => ({ ...r, service: s })));
  const links = { Grafana: "http://localhost:3000", Jaeger: "http://localhost:16686", Prometheus: "http://localhost:9090", RabbitMQ: "http://localhost:15672" };
  return (
    <>
      <PageHead title="Platform health" sub="Readiness of every service and the failed-work queue. No patient content is shown here.">
        <button className="btn ghost" onClick={load}><RefreshCw size={16} aria-hidden /> Refresh</button>
      </PageHead>
      <div className="grid cols-4" style={{ marginBottom: 18 }}>
        {Object.entries(health?.services || {}).map(([name, s]) => (
          <div key={name} className="panel" style={{ padding: 14, borderLeft: `4px solid ${s.status === "up" ? "var(--ok)" : s.status === "degraded" ? "var(--amber)" : "var(--critical)"}` }}>
            <div className="row spread"><b>{name}</b><Status value={s.status} /></div>
            <p className="faint">{s.ms != null ? `${s.ms} ms` : "no response"}{s.checks ? ` · db ${s.checks.database}, bus ${s.checks.bus}` : ""}</p>
          </div>))}
      </div>
      <div className="split">
        <Panel title={`Failed work (${items.filter((i) => i.status === "open").length} open)`} pad={false}>
          {!items.length ? <Empty title="No failed work">Dead-lettered events, failed notifications and expired approvals appear here.</Empty> : (
            <table className="table"><thead><tr><th>Service</th><th>Kind</th><th>Event</th><th>Error</th><th /></tr></thead>
              <tbody>{items.map((i) => <tr key={i.service + i.id}><td>{i.service}</td><td>{i.kind.replace(/_/g, " ")}</td><td>{i.event_type || "—"}</td><td className="faint">{i.error}</td>
                <td className="num">{i.status === "open" && i.kind === "dead_lettered_event" ? <button className="btn ghost small" disabled={busy} onClick={async () => { if (await run(() => api(`/x/${i.service}/v1/admin/failed-work/${i.id}/redrive`, { method: "POST" }), "Re-driven")) load(); }}>Re-drive</button> : <Status value={i.status} />}</td></tr>)}</tbody></table>
          )}
        </Panel>
        <Panel title="Observability tools">
          <div className="stack">
            <p className="muted">Local stack (docker compose). On Azure use Application Insights, the six Workbooks and Azure Monitor alerts.</p>
            {Object.entries(links).map(([k, v]) => <a key={k} href={v} target="_blank" rel="noreferrer">{k} <span className="faint">{v}</span></a>)}
            <p className="faint">Runbook: docs/RUNBOOK.md · Drill: docs/INCIDENT_DRILL.md</p>
          </div>
        </Panel>
      </div>
    </>
  );
}

