import { useEffect, useRef } from "react";
import { getAccessToken } from "./client";

/** WebSocket hook for /ws/live with automatic reconnect + exponential backoff. */
export function useLiveSocket(enabled: boolean, onEvent: (msg: { type: string; data: any }) => void) {
  const onEventRef = useRef(onEvent);
  onEventRef.current = onEvent;

  useEffect(() => {
    if (!enabled) return;
    let closed = false;
    let ws: WebSocket | null = null;
    let retryTimer: number | undefined;
    let pingTimer: number | undefined;
    let attempt = 0;

    function connect() {
      if (closed) return;
      const token = getAccessToken();
      if (!token) return;
      const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
      ws = new WebSocket(`${proto}//${window.location.host}/ws/live?token=${encodeURIComponent(token)}`);

      ws.onopen = () => {
        attempt = 0;
        pingTimer = window.setInterval(() => {
          if (ws?.readyState === WebSocket.OPEN) ws.send("ping");
        }, 25000);
      };

      ws.onmessage = (ev) => {
        try {
          const parsed = JSON.parse(ev.data);
          onEventRef.current(parsed);
        } catch {
          // ignore malformed frames
        }
      };

      ws.onclose = () => {
        if (pingTimer) clearInterval(pingTimer);
        if (!closed) {
          attempt += 1;
          const delay = Math.min(15000, 1000 * 2 ** Math.min(attempt, 4));
          retryTimer = window.setTimeout(connect, delay);
        }
      };
    }

    connect();
    return () => {
      closed = true;
      if (retryTimer) clearTimeout(retryTimer);
      if (pingTimer) clearInterval(pingTimer);
      ws?.close();
    };
  }, [enabled]);
}
