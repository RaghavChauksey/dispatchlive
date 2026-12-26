import http from "k6/http";
import { check, sleep } from "k6";

// Acceptance target: 500 simulated riders pinging every 5 s with p95 API latency < 300 ms
export const options = {
  scenarios: {
    riders_pinging: {
      executor: "constant-vus",
      vus: Number(__ENV.VUS || 500),
      duration: __ENV.DURATION || "2m",
    },
  },
  thresholds: {
    http_req_duration: ["p(95)<300"],
    http_req_failed: ["rate<0.01"],
  },
};

const BASE_URL = __ENV.BASE_URL || "http://localhost:8000";
const PASSWORD = __ENV.RIDER_PASSWORD;
if (!PASSWORD) {
  throw new Error("Pass -e RIDER_PASSWORD=<password> when running k6.");
}

export function setup() {
  const tokens = [];
  for (let i = 1; i <= 10; i++) {
    const res = http.post(
      `${BASE_URL}/api/v1/auth/login`,
      JSON.stringify({ email: `rider${i}@dispatchlive.local`, password: PASSWORD, device_uid: `k6-r${i}` }),
      { headers: { "Content-Type": "application/json" } }
    );
    if (res.status === 200) {
      const tok = res.json("access_token");
      http.post(`${BASE_URL}/api/v1/riders/shift`, JSON.stringify({ on_shift: true }), {
        headers: { "Content-Type": "application/json", Authorization: `Bearer ${tok}` },
      });
      tokens.push(tok);
    }
  }
  return { tokens };
}

export default function (data) {
  const tok = data.tokens[__VU % data.tokens.length];
  const seq = Date.now() * 1000 + __ITER;
  const payload = JSON.stringify({
    pings: [
      {
        seq,
        lat: 12.9716 + (Math.random() - 0.5) * 0.05,
        lng: 77.5946 + (Math.random() - 0.5) * 0.05,
        speed_mps: 6.5,
        battery_pct: 82,
        recorded_at: new Date().toISOString(),
      },
    ],
  });
  const res = http.post(`${BASE_URL}/api/v1/locations/batch`, payload, {
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${tok}` },
  });
  check(res, { "ping accepted": (r) => r.status === 201 });
  sleep(5);
}
