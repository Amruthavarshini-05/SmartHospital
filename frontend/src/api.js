// Thin client for the gateway. The token is kept in memory and sessionStorage (cleared when the tab closes).
const KEY = "citycare.session";
let session = null;
try { session = JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch { session = null; }

export const getSession = () => session;
export function setSession(s) {
  session = s;
  try { s ? sessionStorage.setItem(KEY, JSON.stringify(s)) : sessionStorage.removeItem(KEY); } catch { /* private mode */ }
}

export class ApiError extends Error {
  constructor(status, body) {
    super(body?.error?.message || `Request failed (${status})`);
    this.status = status;
    this.code = body?.error?.code;
    this.correlationId = body?.error?.correlation_id;
  }
}

export async function api(path, { method = "GET", body, params } = {}) {
  const url = new URL("/api" + path, window.location.origin);
  if (params) Object.entries(params).forEach(([k, v]) => v !== undefined && v !== null && v !== "" && url.searchParams.set(k, v));
  const headers = { "Content-Type": "application/json" };
  if (session?.token) headers.Authorization = `Bearer ${session.token}`;
  const res = await fetch(url, { method, headers, body: body ? JSON.stringify(body) : undefined });
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (res.status === 401 && session && path !== "/v1/auth/login") {
    setSession(null);
    window.dispatchEvent(new Event("citycare:logout"));
  }
  if (!res.ok) throw new ApiError(res.status, data);
  return data;
}

export async function openPdf(path) {
  const res = await fetch("/api" + path, { headers: { Authorization: `Bearer ${session?.token}` } });
  if (!res.ok) throw new ApiError(res.status, null);
  const blob = await res.blob();
  window.open(URL.createObjectURL(blob), "_blank");
}

export async function login(username, password) {
  const data = await api("/v1/auth/login", { method: "POST", body: { username, password } });
  const s = { token: data.access_token, user: data.user, expires: Date.now() + data.expires_in * 1000 };
  setSession(s);
  return s;
}
