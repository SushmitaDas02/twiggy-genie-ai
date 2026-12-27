import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Link, MemoryRouter, Route, Routes } from "react-router-dom";

import { GeniePage } from "./GeniePage";
import { GenieProvider } from "../contexts/GenieContext";
import { streamChat } from "../services/chatService";

const { refreshCartMock } = vi.hoisted(() => ({
  refreshCartMock: vi.fn(),
}));

vi.mock("../contexts/AuthContext", () => ({
  useAuth: () => ({
    token: "test-token",
    user: { id: "user-1", name: "Mira Rao" },
  }),
}));

vi.mock("../contexts/CartContext", () => ({
  useCart: () => ({ refreshCart: refreshCartMock }),
}));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast: vi.fn() }),
}));

vi.mock("../services/chatService", async (importOriginal) => {
  const actual = await importOriginal();
  return { ...actual, streamChat: vi.fn() };
});

vi.mock("../services/orderService", () => ({
  streamOrderEvents: vi.fn(() => new Promise(() => {})),
  trackOrder: vi.fn(),
}));

function emit(onEvent, event, data) {
  onEvent(event, data);
}

describe("Genie chat", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    refreshCartMock.mockResolvedValue(undefined);
  });

  it("leaves the recognized transcript in the composer until the user sends it", async () => {
    const instances = [];
    class FakeSpeechRecognition {
      constructor() {
        instances.push(this);
      }
      start() {
        this.onstart?.();
      }
      stop() {
        this.onend?.();
      }
      abort() {}
    }
    vi.stubGlobal("SpeechRecognition", FakeSpeechRecognition);
    streamChat.mockImplementation(async ({ onEvent }) => {
      emit(onEvent, "message_start", { conversation_id: "conversation-voice" });
      emit(onEvent, "message_complete", {
        response: "Voice request received.",
        confirmation_required: false,
        tool_traces: [],
      });
    });

    render(
      <MemoryRouter>
        <GenieProvider>
          <GeniePage />
        </GenieProvider>
      </MemoryRouter>,
    );

    const messageInput = screen.getByRole("textbox", { name: "Message Genie" });
    expect(messageInput).toHaveAttribute("placeholder", "Type a message...");
    const micButton = screen.getByRole("button", { name: "Start voice input" });
    fireEvent.click(micButton);
    expect(screen.getByRole("button", { name: "Stop listening" })).toBeInTheDocument();

    act(() => {
      instances[0].onresult({
        resultIndex: 0,
        results: [{
          0: { transcript: "Find a vegetarian dinner" },
          isFinal: true,
          length: 1,
        }],
      });
    });
    expect(messageInput).toHaveValue("Find a vegetarian dinner");

    fireEvent.click(screen.getByRole("button", { name: "Stop listening" }));
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "Start voice input" })).toBeInTheDocument(),
    );
    expect(streamChat).not.toHaveBeenCalled();
    expect(messageInput).toHaveValue("Find a vegetarian dinner");

    fireEvent.change(messageInput, {
      target: { value: "Find a vegetarian dinner near work" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send message" }));
    await waitFor(() =>
      expect(streamChat).toHaveBeenCalledWith(
        expect.objectContaining({ message: "Find a vegetarian dinner near work" }),
      ),
    );
    expect(messageInput).toHaveValue("");
  });

  it("shows a non-intrusive error when microphone access is denied", async () => {
    const instances = [];
    class FakeSpeechRecognition {
      constructor() {
        instances.push(this);
      }
      start() {
        this.onstart?.();
      }
      stop() {}
      abort() {}
    }
    vi.stubGlobal("SpeechRecognition", FakeSpeechRecognition);

    render(
      <MemoryRouter>
        <GenieProvider>
          <GeniePage />
        </GenieProvider>
      </MemoryRouter>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Start voice input" }));
    const recognition = screen.getByRole("button", { name: "Stop listening" });
    expect(recognition).toBeInTheDocument();
    act(() => instances[0].onerror({ error: "not-allowed" }));
    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent(
        "Microphone access was denied",
      ),
    );
  });

  it("renders streamed tool traces and requires a deliberate order confirmation action", async () => {
    const preview = {
      restaurant: { id: "R001", name: "Mango Leaf" },
      items: [{ dish_id: "D100", dish_name: "Lemon rice", quantity: 1, subtotal: 180 }],
      item_subtotal: 180,
      delivery_fee: 25,
      final_total: 205,
      delivery_address: "12 Example Road",
      requires_high_value_confirmation: false,
    };
    const secretConfirmation = "raw-confirmation-test-secret";

    streamChat.mockImplementation(async ({ message, onEvent }) => {
      if (message !== "Confirm order") {
        emit(onEvent, "tool_call", {
          id: "tool-1",
          name: "stage_order_preview",
          arguments: { dish_id: "D100", quantity: 1 },
        });
        emit(onEvent, "tool_result", {
          id: "tool-1",
          name: "stage_order_preview",
          result: { ...preview, confirmation_id: secretConfirmation },
        });
        emit(onEvent, "text", { text: "A nice option. " });
        emit(onEvent, "text", { text: "Review it below." });
        emit(onEvent, "meta", {
          conversation_id: "conversation-1",
          confirmation_required: true,
          preview,
          cart_action: "add_to_cart",
        });
      } else {
        emit(onEvent, "text", { text: "Your order was placed." });
        emit(onEvent, "meta", {
          conversation_id: "conversation-1",
          confirmation_required: false,
          order: { id: "order-1", status: "PLACED", eta_remaining_minutes: 30 },
        });
      }
    });

    render(
      <MemoryRouter>
        <GenieProvider>
          <GeniePage />
        </GenieProvider>
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Message Genie" }), {
      target: { value: "Find a light dinner" },
    });
    fireEvent.submit(screen.getByRole("form", { name: "Message Genie" }));

    expect(await screen.findByText(/A nice option\. Review it below\./)).toBeInTheDocument();
    expect(screen.getAllByText("Mango Leaf").length).toBeGreaterThan(0);
    await waitFor(() => expect(refreshCartMock).toHaveBeenCalledTimes(1));
    expect(screen.queryByText(secretConfirmation)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(/Tool activity/));
    expect(await screen.findByText(/Added 1 × Lemon rice/)).toBeInTheDocument();
    expect(JSON.stringify(document.body.textContent)).not.toContain(secretConfirmation);

    fireEvent.click(screen.getByRole("button", { name: "Confirm this order" }));
    await waitFor(() => expect(streamChat).toHaveBeenLastCalledWith(expect.objectContaining({
      message: "Confirm order",
    })));
    expect(await screen.findByText("Your order was placed.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm this order" })).not.toBeInTheDocument();
    expect(refreshCartMock).toHaveBeenCalledTimes(2);
  });

  it.each(["add_to_cart", "remove_cart_item", "update_cart_item"])(
    "refreshes the shared cart after a successful %s tool call",
    async (toolName) => {
      streamChat.mockImplementation(async ({ onEvent }) => {
        emit(onEvent, "tool_result", {
          id: `trace-${toolName}`,
          name: toolName,
          result: { items: [] },
        });
        emit(onEvent, "meta", {
          conversation_id: "conversation-1",
          confirmation_required: false,
          cart_action: toolName,
        });
      });

      render(
        <MemoryRouter>
          <GenieProvider>
            <GeniePage />
          </GenieProvider>
        </MemoryRouter>,
      );
      fireEvent.change(screen.getByRole("textbox", { name: "Message Genie" }), {
        target: { value: "Update my cart" },
      });
      fireEvent.submit(screen.getByRole("form", { name: "Message Genie" }));

      await waitFor(() => expect(refreshCartMock).toHaveBeenCalledOnce());
    },
  );

  it("asks Genie for a separate approval above ₹2,000", async () => {
    const preview = {
      restaurant: { id: "R001", name: "Mango Leaf" },
      items: [{ dish_id: "D100", dish_name: "Lemon rice", quantity: 10, subtotal: 2400 }],
      item_subtotal: 2400,
      delivery_fee: 0,
      final_total: 2400,
      delivery_address: "12 Example Road",
      requires_high_value_confirmation: true,
      high_value_warning: "Order total exceeds ₹2,000.",
    };

    streamChat.mockImplementation(async ({ message, onEvent }) => {
      if (message === "I acknowledge the high-value warning") {
        emit(onEvent, "text", { text: "High-value warning acknowledged." });
        emit(onEvent, "meta", {
          conversation_id: "conversation-high",
          confirmation_required: true,
          preview: { ...preview, high_value_acknowledged: true },
        });
      } else if (message === "Confirm order") {
        emit(onEvent, "text", { text: "Your order was placed." });
        emit(onEvent, "meta", {
          conversation_id: "conversation-high",
          confirmation_required: false,
          order: { id: "order-high", status: "PLACED" },
        });
      } else {
        emit(onEvent, "text", { text: "Review this high-value order." });
        emit(onEvent, "meta", {
          conversation_id: "conversation-high",
          confirmation_required: true,
          preview,
        });
      }
    });

    render(
      <MemoryRouter>
        <GenieProvider>
          <GeniePage />
        </GenieProvider>
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Message Genie" }), {
      target: { value: "Order ten meals" },
    });
    fireEvent.submit(screen.getByRole("form", { name: "Message Genie" }));
    expect(await screen.findByText("Review this high-value order.")).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: "Acknowledge high-value warning" }),
    );
    await waitFor(() =>
      expect(streamChat).toHaveBeenLastCalledWith(
        expect.objectContaining({ message: "I acknowledge the high-value warning" }),
      ),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Confirm high-value order" }),
    );
    await waitFor(() =>
      expect(streamChat).toHaveBeenLastCalledWith(
        expect.objectContaining({ message: "Confirm order" }),
      ),
    );
    expect(await screen.findByText("Your order was placed.")).toBeInTheDocument();
  });

  it("keeps the conversation when navigating away from Genie and back", async () => {
    streamChat.mockImplementation(async ({ onEvent }) => {
      emit(onEvent, "message_start", { conversation_id: "conversation-1" });
      emit(onEvent, "assistant_delta", { text: "A saved reply." });
      emit(onEvent, "message_complete", {
        response: "A saved reply.",
        confirmation_required: false,
        tool_traces: [],
      });
    });

    function TestRoutes() {
      return (
        <>
          <Link to="/cart">Open cart</Link>
          <Link to="/genie">Back to Genie</Link>
          <Routes>
            <Route path="/genie" element={<GeniePage />} />
            <Route path="/cart" element={<p>Cart section</p>} />
          </Routes>
        </>
      );
    }

    render(
      <MemoryRouter initialEntries={["/genie"]}>
        <GenieProvider>
          <TestRoutes />
        </GenieProvider>
      </MemoryRouter>,
    );
    fireEvent.change(screen.getByRole("textbox", { name: "Message Genie" }), {
      target: { value: "Recommend dinner" },
    });
    fireEvent.submit(screen.getByRole("form", { name: "Message Genie" }));
    expect(await screen.findByText("A saved reply.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("link", { name: "Open cart" }));
    expect(await screen.findByText("Cart section")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("link", { name: "Back to Genie" }));

    expect(await screen.findByText("Recommend dinner")).toBeInTheDocument();
    expect(screen.getByText("A saved reply.")).toBeInTheDocument();
  });
});
