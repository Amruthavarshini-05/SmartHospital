import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Sparkles } from "lucide-react";
import { api } from "./api.js";

// ---------------------------------------------------------------- toasts
const ToastCtx = createContext(() => {});
export function ToastProvider({ children }) {
  const [items, setItems] = useState([]);
  const push = useCallback((text, kind = "info", detail) => {
    const id = Math.random().toString(36).slice(2);
    setItems((x) => [...x, { id, text, kind, detail }]);
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), kind === "error" ? 7000 : 4000);
  }, []);
  return (
    <ToastCtx.Provider value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.kind}`}>{t.text}{t.detail && <small>{t.detail}</small>}</div>
        ))}
      </div>
    </ToastCtx.Provider>
  );
}
export const useToast = () => useContext(ToastCtx);

// Run an API action with a toast on success and an explained error on failure.
export function useAction() {
  const toast = useToast();
  const [busy, setBusy] = useState(false);
  const run = useCallback(async (fn, success) => {
    setBusy(true);
    try {
      const r = await fn();
      if (success) toast(typeof success === "function" ? success(r) : success);
      return r;
    } catch (e) {
      toast(e.message, "error", e.correlationId ? `Reference ${e.correlationId}` : undefined);
      return undefined;
    } finally {
      setBusy(false);
    }
  }, [toast]);
  return [run, busy];
}

// ---------------------------------------------------------------- data loading
export function useApi(path, opts = {}, deps = []) {
  const [data, setData] = useState(opts.initial ?? null);
  const [error, setError] = useState(null);
  const [loading, setLoading] = useState(true);
  const alive = useRef(true);
  const load = useCallback(async () => {
    if (!path) { setLoading(false); return; }
    try {
      const d = await api(path, { params: opts.params });
      if (alive.current) { setData(d); setError(null); }
    } catch (e) {
      if (alive.current) setError(e);
    } finally {
      if (alive.current) setLoading(false);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, JSON.stringify(opts.params || {})]);
  useEffect(() => {
    alive.current = true;
    load();
    const t = opts.poll ? setInterval(load, opts.poll) : null;
    return () => { alive.current = false; if (t) clearInterval(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, ...deps]);
  return { data, error, loading, reload: load, setData };
}

// ---------------------------------------------------------------- building blocks
export function PageHead({ title, sub, children }) {
  return (
    <header className="page-head">
      <div><h1>{title}</h1>{sub && <p className="muted">{sub}</p>}</div>
      {children && <div className="row">{children}</div>}
    </header>
  );
}

export function Panel({ title, actions, children, pad = true, className = "" }) {
  return (
    <section className={`panel ${className}`}>
      {(title || actions) && <div className="panel-head"><h2>{title}</h2>{actions && <div className="row">{actions}</div>}</div>}
      {pad ? <div className="panel-body">{children}</div> : children}
    </section>
  );
}

export function Empty({ title, children }) {
  return <div className="empty"><strong>{title}</strong>{children}</div>;
}

export function Loading({ what = "Loading" }) {
  return <div className="empty"><span className="faint">{what}…</span></div>;
}

export function ErrorNote({ error }) {
  if (!error) return null;
  return <div className="callout bad">{error.message}{error.correlationId && <span className="faint"> · ref {error.correlationId}</span>}</div>;
}

const STATUS = {
  ok: ["booked", "sent", "acknowledged", "approved", "verified", "dispensed", "paid", "resulted", "released", "free", "ready", "up", "submitted", "completed", "normal", "redriven"],
  warn: ["pending", "scheduled", "checked_in", "in_consultation", "draft", "collected", "ordered", "cleaning", "issued", "prechecked", "degraded", "open", "awaiting_approval", "needs_input", "urgent", "standard"],
  bad: ["cancelled", "failed", "rejected", "late", "expired", "no_show", "down", "blocked", "critical", "emergency", "escalated", "critical_high", "critical_low", "contraindicated", "major"],
};
export function Status({ value }) {
  if (!value) return null;
  const v = String(value).toLowerCase();
  const kind = STATUS.ok.includes(v) ? "ok" : STATUS.warn.includes(v) ? "warn" : STATUS.bad.includes(v) ? "bad" : "info";
  return <span className={`pill ${kind}`}>{v.replace(/_/g, " ")}</span>;
}

export function AiBlock({ title = "AI-generated", children, citations, disclaimer, mode }) {
  return (
    <div className="ai-block">
      <div className="row spread">
        <span className="ai-tag"><Sparkles size={14} aria-hidden /> {title}</span>
        {mode && <span className="faint">{mode === "rules" ? "rule-based fallback" : mode === "foundry" ? "Foundry Agent Service" : "Azure OpenAI"}</span>}
      </div>
      <div style={{ marginTop: 6 }}>{children}</div>
      {citations?.length > 0 && <p className="faint" style={{ marginTop: 8 }}>Sources: {citations.join("; ")}</p>}
      {disclaimer && <p className="ai-disclaimer">{disclaimer}</p>}
    </div>
  );
}

export function Field({ label, children }) {
  return <div className="field"><label>{label}</label>{children}</div>;
}

export function Reading({ value, label, tone }) {
  return <div className={`reading ${tone || ""}`}><div className="v">{value ?? "—"}</div><div className="l">{label}</div></div>;
}

export function Meter({ ratio }) {
  const pct = Math.round((ratio || 0) * 100);
  return <div className={`meter ${pct >= 90 ? "bad" : pct >= 80 ? "warn" : ""}`} role="meter" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
    <span style={{ width: `${pct}%` }} /></div>;
}

// ---------------------------------------------------------------- formatting
export const inr = (n) => (n === null || n === undefined ? "—" : `₹${Number(n).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
export const when = (iso) => {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString("en-IN", { weekday: "short", day: "numeric", month: "short", hour: "numeric", minute: "2-digit" });
};
// Server audit timestamps are UTC without a suffix; slot times are hospital wall-clock times.
export const stamp = (iso) => (iso ? when(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z") : "—");
export const day = (iso) => (iso ? new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—");
export const time = (iso) => (iso ? new Date(iso).toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit" }) : "—");
export const ago = (iso) => {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso + (iso.endsWith("Z") || iso.includes("+") ? "" : "Z")).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
};
export const todayIso = () => new Date().toLocaleDateString("en-CA");
export const addDays = (n) => { const d = new Date(); d.setDate(d.getDate() + n); return d.toLocaleDateString("en-CA"); };
