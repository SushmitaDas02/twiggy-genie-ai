import {
  api,
  API_BASE_URL,
  notifyUnauthorized,
  TOKEN_STORAGE_KEY,
} from "./api";

export async function previewOrder(payload = {}) {
  const { data } = await api.post("/api/orders/preview", payload);
  return data;
}

export async function acknowledgeHighValue(payload) {
  const { data } = await api.post("/api/orders/acknowledge-high-value", payload);
  return data;
}

export async function placeOrder(payload = {}) {
  const { data } = await api.post("/api/orders", payload);
  return data;
}

export async function listOrders() {
  const { data } = await api.get("/api/orders");
  return data;
}

export async function getOrder(orderId) {
  const { data } = await api.get(
    `/api/orders/${encodeURIComponent(orderId)}`,
  );
  return data;
}

export async function trackOrder(orderId) {
  const { data } = await api.get(
    `/api/orders/${encodeURIComponent(orderId)}/status`,
  );
  return data;
}

export async function getUsualOrder() {
  const { data } = await api.get("/api/orders/usual");
  return data;
}

export async function cancelOrder(orderId) {
  const { data } = await api.post(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
  );
  return data;
}

function parseSseFrame(frame) {
  let event = "message";
  const data = [];
  for (const line of frame.split(/\r?\n/)) {
    if (!line || line.startsWith(":")) continue;
    const separator = line.indexOf(":");
    const field = separator < 0 ? line : line.slice(0, separator);
    const value = separator < 0 ? "" : line.slice(separator + 1).replace(/^ /, "");
    if (field === "event") event = value || event;
    if (field === "data") data.push(value);
  }
  return data.length ? { event, data: JSON.parse(data.join("\n")) } : null;
}

export async function streamOrderEvents(orderId, { onUpdate, signal }) {
  const path = `/api/orders/${encodeURIComponent(orderId)}/events`;
  const url = import.meta.env.DEV ? path : `${API_BASE_URL}${path}`;
  const token = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (!token) throw new Error("Please sign in to track this order.");

  const response = await fetch(url, {
    headers: {
      Accept: "text/event-stream",
      Authorization: `Bearer ${token}`,
    },
    signal,
  });
  if (response.status === 401) notifyUnauthorized();
  if (!response.ok) {
    throw new Error(`Live order tracking failed (${response.status}).`);
  }
  if (!response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("Order tracking returned an unexpected response format.");
  }
  if (!response.body?.getReader) {
    throw new Error("Live order tracking is not supported by this browser.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      const { value, done } = await reader.read();
      if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
      buffer += decoder.decode(value, { stream: !done });

      let boundary;
      while ((boundary = /\r?\n\r?\n/.exec(buffer))) {
        const frame = buffer.slice(0, boundary.index);
        buffer = buffer.slice(boundary.index + boundary[0].length);
        const parsed = parseSseFrame(frame);
        if (parsed?.event === "order_status") onUpdate?.(parsed.data);
      }
      if (done) break;
    }

    if (buffer.trim()) {
      const parsed = parseSseFrame(buffer);
      if (parsed?.event === "order_status") onUpdate?.(parsed.data);
    }
  } finally {
    if (signal?.aborted) await reader.cancel().catch(() => {});
    reader.releaseLock();
  }
}
