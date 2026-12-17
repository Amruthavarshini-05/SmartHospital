import { useEffect, useState } from "react";
import {
  Activity, BedDouble, Bell, CalendarDays, ClipboardList, FileHeart, FlaskConical, Gauge, LayoutDashboard, LogOut,
  MessageCircle, Package, Pill, Receipt, ShieldCheck, Siren, Stethoscope, UserPlus, Users, Inbox,
} from "lucide-react";
import { api, getSession, login, setSession } from "./api.js";
import { useApi } from "./ui.jsx";
import { Approvals, NotificationList } from "./pages/shared.jsx";
import { PatientAppointments, PatientAssistant, PatientBills, PatientInbox, PatientRecords } from "./pages/patient.jsx";
import { Book, Queue, Register } from "./pages/reception.jsx";
import { Beds, Triage } from "./pages/nurse.jsx";
import { CriticalAlerts, DoctorAdmissions, DoctorToday, Encounter } from "./pages/doctor.jsx";
import { AuditView, BillingDesk, LabWorklist, Operations, PharmacyQueue, PlatformHealth, Stock } from "./pages/staff.jsx";
import { PageHead, Panel } from "./ui.jsx";

const ApprovalsPage = ({ title, sub }) => () => (<><PageHead title={title} sub={sub} /><Approvals /></>);
const InboxPage = () => (<><PageHead title="Alerts and messages" sub="In-app alerts sent to you." /><Panel pad={false}><NotificationList /></Panel></>);

// One wristband colour per persona: the left edge of the app tells everyone whose view this is.
export const ROLES = {
  patient: { label: "Patient", color: "#0e6e68", home: "assistant", nav: [
    ["assistant", "Assistant", MessageCircle, PatientAssistant], ["appointments", "Appointments", CalendarDays, PatientAppointments],
    ["records", "Results and records", FileHeart, PatientRecords], ["bills", "Bills", Receipt, PatientBills], ["inbox", "Messages", Bell, PatientInbox]] },
  receptionist: { label: "Reception", color: "#3767a6", home: "queue", nav: [
    ["queue", "Front desk queue", ClipboardList, Queue], ["book", "Book or walk-in", CalendarDays, Book], ["register", "Register patient", UserPlus, Register]] },
  nurse: { label: "Nurse", color: "#2b8a6e", home: "triage", nav: [
    ["triage", "Triage", Activity, Triage], ["beds", "Beds and admissions", BedDouble, Beds],
    ["escalations", "Escalations", Siren, ApprovalsPage({ title: "Escalations", sub: "Emergency red flags reported by patients or detected in triage." })]] },
  doctor: { label: "Doctor", color: "#1f3a4d", home: "today", nav: [
    ["today", "Today", Stethoscope, DoctorToday], ["encounter", "Encounter", ClipboardList, Encounter],
    ["approvals", "Approvals", ShieldCheck, ApprovalsPage({ title: "Approvals", sub: "AI drafts wait here until you edit and approve them. Nothing reaches a patient before that." })],
    ["alerts", "Critical values", Siren, CriticalAlerts], ["admissions", "Inpatients", BedDouble, DoctorAdmissions], ["inbox", "Alerts", Inbox, InboxPage]] },
  lab_technician: { label: "Lab technician", color: "#8a6d1f", home: "worklist", nav: [["worklist", "Worklist", FlaskConical, LabWorklist]] },
  pharmacist: { label: "Pharmacist", color: "#3f7d3a", home: "queue", nav: [
    ["queue", "Prescription queue", Pill, PharmacyQueue], ["stock", "Stock", Package, Stock], ["inbox", "Alerts", Inbox, InboxPage]] },
  billing_officer: { label: "Billing officer", color: "#6b5b3e", home: "desk", nav: [
    ["desk", "Billing desk", Receipt, BillingDesk],
    ["approvals", "Claim approvals", ShieldCheck, ApprovalsPage({ title: "Claim approvals", sub: "Claims that passed pre-check wait for your approval before submission." })]] },
  administrator: { label: "Administrator", color: "#2b2f6b", home: "ops", nav: [
    ["ops", "Operations", LayoutDashboard, Operations], ["audit", "Access and audit", Users, AuditView]] },
  sre: { label: "Site reliability", color: "#4a5560", home: "health", nav: [["health", "Platform health", Gauge, PlatformHealth]] },
};

export const PERSONAS = [
  ["patient1", "Aarav", "patient", "Has a penicillin allergy"], ["patient2", "Diya", "patient", "Books by chat"],
  ["reception1", "Lakshmi", "receptionist", "Front desk"], ["nurse1", "Priya", "nurse", "OPD and wards"],
  ["doctor1", "Dr. Ananya Rao", "doctor", "General Medicine"], ["doctor2", "Dr. Meera Iyer", "doctor", "Dermatology"],
  ["labtech1", "Suresh", "lab_technician", "Laboratory"], ["pharma1", "Nikhil", "pharmacist", "Pharmacy"],
  ["billing1", "Rekha", "billing_officer", "Billing and insurance"], ["admin1", "Hospital admin", "administrator", "Operations"],
  ["sre1", "On-call SRE", "sre", "Platform"],
];

function Login({ onLogin }) {
  const [u, setU] = useState("");
  const [p, setP] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  async function go(user, pass) {
    setBusy(true); setErr("");
    try { onLogin(await login(user, pass)); } catch (e) { setErr(e.message); } finally { setBusy(false); }
  }
  return (
    <div className="login">
      <aside className="login-aside">
        <div className="brand"><div className="brand-mark"><Cross /></div><div><div className="brand-name" style={{ color: "white" }}>CityCare</div><div className="brand-sub">Multi-Specialty Hospital</div></div></div>
        <h1>One platform for every ward, desk and lab bench</h1>
        <p>Appointments, records, lab, pharmacy, beds and billing, with AI assistants that draft and suggest while clinicians decide.</p>
        <div className="facts">
          <div><b>300</b>bed hospital, five wards</div><div><b>10</b>independent services</div>
          <div><b>7</b>AI agents with approvals</div><div><b>24×7</b>monitored</div>
        </div>
        <p className="faint" style={{ color: "#8fa5aa" }}>Training system. Fictional hospital, synthetic data only. Never use for real clinical decisions.</p>
      </aside>
      <main className="login-main">
        <div><h2 style={{ fontSize: "1.5rem" }}>Sign in</h2><p className="muted">Choose a demo person to see their view. All demo accounts use the password Passw0rd!</p></div>
        <div className="personas">
          {PERSONAS.map(([user, name, role, note]) => (
            <button key={user} className="persona" style={{ "--c": ROLES[role].color }} disabled={busy} onClick={() => go(user, "Passw0rd!")}>
              <b>{name}</b><span>{ROLES[role].label} · {note}</span>
            </button>))}
        </div>
        <form className="stack" style={{ maxWidth: 380 }} onSubmit={(e) => { e.preventDefault(); go(u, p); }}>
          <div className="row"><input className="input" placeholder="Username" value={u} onChange={(e) => setU(e.target.value)} aria-label="Username" autoComplete="username" />
            <input className="input" type="password" placeholder="Password" value={p} onChange={(e) => setP(e.target.value)} aria-label="Password" autoComplete="current-password" /></div>
          <div><button className="btn" disabled={busy || !u || !p}>Sign in</button></div>
          {err && <div className="callout bad">{err}</div>}
        </form>
      </main>
    </div>
  );
}

function Cross() {
  return <svg width="18" height="18" viewBox="0 0 32 32" aria-hidden><path d="M12 4h8v8h8v8h-8v8h-8v-8H4v-8h8z" fill="white" /></svg>;
}

function Badge({ role }) {
  const path = role === "doctor" ? "/v1/lab/critical-alerts" : null;
  const { data } = useApi(path, { params: { status: "open,sent" }, poll: 10000 });
  return data?.length ? <span className="count">{data.length}</span> : null;
}

export default function App() {
  const [session, setS] = useState(getSession());
  const [page, setPage] = useState(null);
  const [params, setParams] = useState({});
  useEffect(() => {
    const out = () => setS(null);
    window.addEventListener("citycare:logout", out);
    return () => window.removeEventListener("citycare:logout", out);
  }, []);
  if (!session) return <Login onLogin={(s) => { setS(s); setPage(null); }} />;
  const role = ROLES[session.user.role] || ROLES.patient;
  const current = page || role.home;
  const entry = role.nav.find(([k]) => k === current) || role.nav[0];
  const Page = entry[3];
  const go = (k, p = {}) => { setParams(p); setPage(k); window.scrollTo(0, 0); };
  document.documentElement.style.setProperty("--band", role.color);
  return (
    <div className="shell">
      <div className="band" aria-hidden />
      <aside className="side">
        <div className="brand"><div className="brand-mark"><Cross /></div><div><div className="brand-name">CityCare</div><div className="brand-sub">Smart Hospital</div></div></div>
        <div className="wristband"><div className="who">{session.user.name}</div><div className="role">{role.label}{session.user.patient_id ? ` · ${session.user.patient_id}` : ""}{session.user.doctor_id ? ` · ${session.user.doctor_id}` : ""}</div></div>
        <nav className="nav" aria-label="Main">
          {role.nav.map(([k, label, Icon]) => (
            <button key={k} aria-current={current === k ? "page" : undefined} onClick={() => go(k)}>
              <Icon size={17} aria-hidden /> {label} {k === "alerts" && <Badge role={session.user.role} />}
            </button>))}
        </nav>
        <div className="side-foot">
          <button className="btn ghost small" onClick={() => { api("/v1/auth/me").catch(() => {}); setSession(null); setS(null); }}><LogOut size={15} aria-hidden /> Sign out</button>
          <span className="faint">Synthetic data · training only</span>
        </div>
      </aside>
      <main className="main" id="main"><Page go={go} params={params} key={current + JSON.stringify(params)} /></main>
    </div>
  );
}
