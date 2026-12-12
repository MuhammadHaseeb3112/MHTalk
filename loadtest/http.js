// k6 HTTP load test: login, the main list pages, and one write (send a message).
//
//   k6 run -e BASE_URL=http://127.0.0.1:8001 -e VUS=100 loadtest/http.js
//
// Users +92300770NNNN / Load#12345 come from loadtest/seed.py. Every virtual
// user signs in once (its first iteration), then loops: chat list, contacts,
// one chat's messages, call history, send a message, ~1 s think time.
// NOTE: all virtual users share one IP, so run it against a copy whose login
// rate limit is raised (THROTTLE_LOGIN etc., see loadtest/README.md).
import http from "k6/http";
import { check, sleep } from "k6";
import { Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8001";
const VUS = Number(__ENV.VUS || 50);
const USERS = Number(__ENV.USERS || 220);

export const options = {
  scenarios: {
    chat: {
      executor: "ramping-vus",
      startVUs: 0,
      stages: [
        { duration: "15s", target: VUS },
        { duration: __ENV.HOLD || "45s", target: VUS },
        { duration: "5s", target: 0 },
      ],
      gracefulRampDown: "5s",
    },
  },
  // Per-endpoint p95 lines in the summary (and pass/fail targets).
  thresholds: {
    http_req_failed: ["rate<0.01"],
    "http_req_duration{name:login}": ["p(95)<3000"],
    "http_req_duration{name:rooms}": ["p(95)<1500"],
    "http_req_duration{name:contacts}": ["p(95)<1000"],
    "http_req_duration{name:messages}": ["p(95)<1000"],
    "http_req_duration{name:send}": ["p(95)<1500"],
    "http_req_duration{name:calls}": ["p(95)<1000"],
  },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "max"],
};

const sendTrend = new Trend("send_message_ms", true);
let session = null;

function login() {
  const index = (__VU - 1) % USERS;
  const phone = `+92300770${String(index).padStart(4, "0")}`;
  const res = http.post(`${BASE}/api/accounts/login/`, JSON.stringify({ phone_number: phone, password: "Load#12345" }), {
    headers: { "Content-Type": "application/json" },
    tags: { name: "login" },
  });
  check(res, { "login 200": (r) => r.status === 200 });
  if (res.status !== 200) return null;
  return { headers: { Authorization: `Bearer ${res.json("access")}`, "Content-Type": "application/json" }, rooms: [] };
}

export default function () {
  if (!session) session = login();
  if (!session) {
    sleep(1);
    return;
  }
  const params = (name) => ({ headers: session.headers, tags: { name } });

  const rooms = http.get(`${BASE}/api/chat/rooms/`, params("rooms"));
  check(rooms, { "rooms 200": (r) => r.status === 200 });
  if (rooms.status === 200) session.rooms = rooms.json().map((room) => room.id);

  check(http.get(`${BASE}/api/accounts/contacts/`, params("contacts")), { "contacts 200": (r) => r.status === 200 });

  if (session.rooms.length) {
    const roomId = session.rooms[Math.floor(Math.random() * session.rooms.length)];
    const messages = http.get(`${BASE}/api/chat/rooms/${roomId}/messages/?limit=50`, params("messages"));
    check(messages, { "messages 200": (r) => r.status === 200 });

    const send = http.post(
      `${BASE}/api/chat/messages/`,
      JSON.stringify({ room: roomId, content: `load ${__VU}-${__ITER}`, client_message_id: `k6-${__VU}-${__ITER}` }),
      params("send"),
    );
    check(send, { "send 201": (r) => r.status === 201 });
    sendTrend.add(send.timings.duration);
  }

  check(http.get(`${BASE}/api/calls/history/`, params("calls")), { "calls 200": (r) => r.status === 200 });
  sleep(0.5 + Math.random());
}
