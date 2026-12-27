import { API_BASE_URL, notifyUnauthorized, TOKEN_STORAGE_KEY } from "./api";

const SENSITIVE_LABEL = String.raw`(?:password(?:[_ -]?hash)?|passwd|passphrase|secret|client[_ -]?secret|app[_ -]?secret|api[_ -]?key|apikey|access[_ -]?key|authorization|auth|bearer|refresh[_ -]?token|access[_ -]?token|token|private[_ -]?key|credentials?|(?:[a-z][a-z0-9]*[_ -])?confirmation[_ -]?id)`;
const LABELED_SECRET = new RegExp(
  String.raw`(["']?\b${SENSITIVE_LABEL}\b["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s,;}\]]+)`,
  "gi",
);
const REDACTED_TOKEN_PATTERNS = [
  /\bBearer\s+[A-Za-z0-9._~+/-]+=*/gi,
  /\beyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\b/g,
  /\bAIza[0-9A-Za-z_-]{30,}\b/g,
];

function redactString(value) {
  let safe = value.replace(LABELED_SECRET, '$1"[REDACTED]"');
  for (const pattern of REDACTED_TOKEN_PATTERNS) {
    safe = safe.replace(pattern, "[REDACTED]");
  }
  return safe;
}

export function sanitizePublicValue(value) {
  const sensitiveKey = /(?:passwordhash|password|passwd|passphrase|secret|clientsecret|appsecret|apikey|accesskey|authorization|auth|bearer|token|refreshtoken|accesstoken|privatekey|credentials?|confirmationid)$/i;
  const normalize = (key) => key.replace(/[_\-\s]+/g, "").toLowerCase();

  if (Array.isArray(value)) {
    return value.map(sanitizePublicValue);
  }
  if (value && typeof value === "object") {
    return Object.fromEntries(
      Object.entries(value).map(([key, item]) => [
        key,
        sensitiveKey.test(normalize(key))
          ? "[REDACTED]"
          : sanitizePublicValue(item),
      ]),
    );
  }
  return typeof value === "string" ? redactString(value) : value;
}

function parseFrame(frame) {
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
  if (!data.length) return null;
  return { event, data: JSON.parse(data.join("\n")) };
}

export async function consumeSseStream(stream, onEvent, signal) {
  if (!stream?.getReader) {
    throw new Error("The browser does not support streaming responses.");
  }
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const cancelRead = () => {
    void reader.cancel().catch(() => {});
  };
  signal?.addEventListener("abort", cancelRead, { once: true });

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
        const parsed = parseFrame(frame);
        if (parsed) onEvent(parsed.event, sanitizePublicValue(parsed.data));
      }

      if (done) break;
    }

    if (buffer.trim()) {
      const parsed = parseFrame(buffer);
      if (parsed) onEvent(parsed.event, sanitizePublicValue(parsed.data));
    }
  } finally {
    signal?.removeEventListener("abort", cancelRead);
    if (signal?.aborted) {
      await reader.cancel().catch(() => {});
    }
    reader.releaseLock();
  }
}

export async function streamChat({ message, conversationId, signal, onEvent }) {
  const url = import.meta.env.DEV
    ? "/api/chat/stream"
    : `${API_BASE_URL}/api/chat/stream`;
  const token = localStorage.getItem(TOKEN_STORAGE_KEY);
  if (!token) throw new Error("Please sign in to chat with Genie.");

  const response = await fetch(url, {
    method: "POST",
    headers: {
      Accept: "text/event-stream",
      Authorization: `Bearer ${token}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify({
      conversation_id: conversationId || null,
      message,
    }),
    signal,
  });

  if (response.status === 401) notifyUnauthorized();
  if (!response.ok) {
    throw new Error(`Genie request failed (${response.status}). Please retry.`);
  }
  if (!response.headers.get("content-type")?.includes("text/event-stream")) {
    throw new Error("Genie returned an unexpected response format.");
  }
  await consumeSseStream(response.body, onEvent, signal);
}
