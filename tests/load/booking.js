// k6 load test: search + book against the SLO (p95 < 800 ms for the booking path).
//   k6 run -e BASE=http://localhost:8800 tests/load/booking.js
import http from "k6/http";
import { check, sleep } from "k6";

export const options = {
  scenarios: { booking: { executor: "ramping-vus", stages: [{ duration: "1m", target: 50 }, { duration: "8m", target: 200 }, { duration: "1m", target: 0 }] } },
  thresholds: { "http_req_duration{name:book}": ["p(95)<800"], "http_req_duration{name:search}": ["p(95)<800"], http_req_failed: ["rate<0.01"] },
};
const BASE = (__ENV.BASE || "http://localhost:8800") + "/api";
const DEPTS = ["General Medicine", "Dermatology", "ENT", "Orthopaedics", "Cardiology", "Neurology", "Paediatrics"];

export function setup() {
  const r = http.post(`${BASE}/v1/auth/login`, JSON.stringify({ username: "reception1", password: "Passw0rd!" }), { headers: { "Content-Type": "application/json" } });
  return { token: r.json("access_token") };
}

export default function (data) {
  const h = { headers: { Authorization: `Bearer ${data.token}`, "Content-Type": "application/json" } };
  const d = new Date(Date.now() + (1 + Math.floor(Math.random() * 10)) * 86400000);
  if (d.getDay() === 0) d.setDate(d.getDate() + 1);
  const day = d.toISOString().slice(0, 10);
  const s = http.get(`${BASE}/v1/appointments/search?date=${day}&department=${DEPTS[__VU % DEPTS.length]}&limit=5`, { ...h, tags: { name: "search" } });
  check(s, { "search 200": (r) => r.status === 200 });
  const slots = s.json("free_slots") || [];
  if (slots.length) {
    const slot = slots[Math.floor(Math.random() * slots.length)];
    const b = http.post(`${BASE}/v1/appointments`, JSON.stringify({ slot_id: slot.id, patient_id: `P-${1001 + (__VU % 40)}`, channel: "reception" }), { ...h, tags: { name: "book" } });
    check(b, { "booked or conflict": (r) => r.status === 201 || r.status === 409 });
  }
  sleep(1);
}
