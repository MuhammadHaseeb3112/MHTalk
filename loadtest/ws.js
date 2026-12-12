// k6 WebSocket load test: concurrent users chatting in pairs.
//
//   k6 run -e BASE_URL=http://127.0.0.1:8001 -e VUS=200 loadtest/ws.js
//
// Virtual users 2k and 2k+1 share a private chat (loadtest/seed.py). Each
// opens the chat socket and sends a message every ~2 s carrying its send
// time; the partner measures delivery latency (send -> received through the
// Redis channel layer, possibly from another uvicorn worker).
import http from "k6/http";
import ws from "k6/ws";
import { check } from "k6";
import { Counter, Trend } from "k6/metrics";

const BASE = __ENV.BASE_URL || "http://127.0.0.1:8001";
const WS_BASE = BASE.replace(/^http/, "ws");
const VUS = Number(__ENV.VUS || 200);
const HOLD = Number(__ENV.HOLD_SECONDS || 45);

export const options = {
  scenarios: {
    chat: { executor: "per-vu-iterations", vus: VUS, iterations: 1, maxDuration: `${HOLD + 60}s` },
  },
  thresholds: { ws_delivery_ms: ["p(95)<1000"], ws_errors: ["count<1"] },
  summaryTrendStats: ["avg", "med", "p(90)", "p(95)", "p(99)", "max"],
};

const delivery = new Trend("ws_delivery_ms", true);
const delivered = new Counter("ws_messages_delivered");
const sent = new Counter("ws_messages_sent");
const errors = new Counter("ws_errors");

function phone(index) {
  return `+92300770${String(index).padStart(4, "0")}`;
}

export function setup() {
  // Log everyone in once (the login rate limit of the test copy is raised).
  const sessions = [];
  for (let i = 0; i < VUS; i += 1) {
    const res = http.post(`${BASE}/api/accounts/login/`, JSON.stringify({ phone_number: phone(i), password: "Load#12345" }), {
      headers: { "Content-Type": "application/json" },
    });
    sessions.push(res.status === 200 ? res.json("access") : null);
  }
  // The private chat of each pair (2k, 2k+1).
  const rooms = {};
  for (let i = 0; i < VUS; i += 2) {
    const res = http.get(`${BASE}/api/chat/rooms/`, { headers: { Authorization: `Bearer ${sessions[i]}` } });
    const partner = phone(i + 1);
    const room = (res.json() || []).find(
      (r) => r.room_type === "PRIVATE" && (r.participants || []).some((p) => (p.user?.phone_number || p.phone_number) === partner),
    );
    rooms[i] = room ? room.id : null;
  }
  return { sessions, rooms };
}

export default function (data) {
  const index = __VU - 1;
  const token = data.sessions[index];
  const roomId = data.rooms[index - (index % 2)];
  if (!token || !roomId) {
    errors.add(1);
    return;
  }
  const url = `${WS_BASE}/ws/chat/${roomId}/?token=${token}`;
  const res = ws.connect(url, {}, (socket) => {
    socket.on("open", () => {
      socket.setInterval(() => {
        sent.add(1);
        socket.send(JSON.stringify({
          content: `t=${Date.now()} from=${index}`,
          message_type: "TEXT",
          client_message_id: `ws-${index}-${Date.now()}`,
        }));
      }, 1500 + Math.random() * 1000);
      socket.setInterval(() => socket.send(JSON.stringify({ type: "ping" })), 25000);
      socket.setTimeout(() => socket.close(), HOLD * 1000);
    });
    socket.on("message", (raw) => {
      let frame;
      try {
        frame = JSON.parse(raw);
      } catch {
        return;
      }
      if (frame.type === "error") errors.add(1);
      if (frame.type !== "message") return;
      const match = /^t=(\d+) from=(\d+)$/.exec(frame.message?.content || "");
      if (match && Number(match[2]) !== index) {
        delivery.add(Date.now() - Number(match[1]));
        delivered.add(1);
      }
    });
    socket.on("error", () => errors.add(1));
  });
  check(res, { "ws upgraded (101)": (r) => r && r.status === 101 });
}
