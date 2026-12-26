import { describe, expect, it, vi } from "vitest";

import {
  consumeSseStream,
  sanitizePublicValue,
  streamChat,
} from "./chatService";
import { TOKEN_STORAGE_KEY } from "./api";

function streamFrom(chunks) {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      chunks.forEach((chunk) => controller.enqueue(encoder.encode(chunk)));
      controller.close();
    },
  });
}

describe("chat streaming service", () => {
  it("parses incremental SSE frames split across network chunks", async () => {
    const events = [];
    const chunks = [
      'event: assistant_delta\ndata: {"text":"Hello',
      ' "} \n\n',
      'event: tool_call\ndata: {"sequence":1,"tool_name":"get_menu","arguments":{"restaurant_id":"R001"}}\n\n',
      'event: tool_result\ndata: {"trace":{"sequence":1,"status":"success"}}\n\n',
    ];

    await consumeSseStream(streamFrom(chunks), (event, data) => events.push([event, data]));

    expect(events).toEqual([
      ["assistant_delta", { text: "Hello " }],
      ["tool_call", { sequence: 1, tool_name: "get_menu", arguments: { restaurant_id: "R001" } }],
      ["tool_result", { trace: { sequence: 1, status: "success" } }],
    ]);
  });

  it("redacts sensitive nested fields and credential strings without hiding harmless values", () => {
    const safe = sanitizePublicValue({
      display: "Dinner from Bengaluru",
      Password: "case-secret",
      nested: {
        "Refresh-Token": "refresh-secret",
        mcp_confirmation_id: "confirmation-secret",
        message: 'request failed: password = "embedded-secret"',
        authorization: "Bearer bearer-secret",
        jwt: "eyJhbGciOi.test.signature",
      },
    });

    const serialized = JSON.stringify(safe);
    for (const secret of ["case-secret", "refresh-secret", "confirmation-secret", "embedded-secret", "bearer-secret", "eyJhbGciOi.test.signature"]) {
      expect(serialized).not.toContain(secret);
    }
    expect(safe.display).toBe("Dinner from Bengaluru");
    expect(safe.Password).toBe("[REDACTED]");
    expect(safe.nested.message).toContain("[REDACTED]");
  });

  it("sends authenticated chat requests and consumes the SSE response", async () => {
    sessionStorage.setItem(TOKEN_STORAGE_KEY, "test-session-token");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      headers: new Headers({ "content-type": "text/event-stream" }),
      body: streamFrom(['event: assistant_delta\ndata: {"text":"Hi"}\n\n']),
    });
    vi.stubGlobal("fetch", fetchMock);
    const events = [];

    await streamChat({
      message: "Find dinner",
      conversationId: "conversation-1",
      onEvent: (event, data) => events.push([event, data]),
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "/api/chat/stream",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          Authorization: "Bearer test-session-token",
          Accept: "text/event-stream",
        }),
        body: JSON.stringify({ conversation_id: "conversation-1", message: "Find dinner" }),
      }),
    );
    expect(events).toEqual([["assistant_delta", { text: "Hi" }]]);
    vi.unstubAllGlobals();
  });

  it("turns cancellation into an abort rather than leaving a pending reader", async () => {
    const controller = new AbortController();
    let streamController;
    const stream = new ReadableStream({
      start(reader) {
        streamController = reader;
      },
    });
    const pending = consumeSseStream(stream, vi.fn(), controller.signal);
    await Promise.resolve();
    controller.abort();

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(streamController).toBeDefined();
  });
});
