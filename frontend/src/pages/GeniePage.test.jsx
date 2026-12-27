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

  it("streams speech to the input and auto-sends the final transcript", async () => {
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
    expect(screen.getByRole("textbox", { name: "Message Genie" })).toHaveValue(
      "Find a vegetarian dinner",
    );

    fireEvent.click(screen.getByRole("button", { name: "Stop listening" }));
    await waitFor(() =>
      expect(streamChat).toHaveBeenCalledWith(
        expect.objectContaining({ message: "Find a vegetarian dinner" }),
      ),
    );
    expect(screen.getByRole("textbox", { name: "Message Genie" })).toHaveValue("");
    expect(screen.getByRole("button", { name: "Start voice input" })).toBeInTheDocument();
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
      restaurant_name: "Mango Leaf",
      items: [{ dish_id: "D100", name: "Lemon rice", quantity: 1, subtotal: 180 }],
      item_subtotal: 180,
      delivery_fee: 25,
      final_total: 205,
      delivery_address: "12 Example Road",
    };
    const secretConfirmation = "raw-confirmation-test-secret";
    const trace = {
      sequence: 1,
      tool_name: "preview_order",
      arguments: { confirmation_id: secretConfirmation },
      status: "success",
      result_summary: { total: 205 },
      duration_ms: 3,
    };

    streamChat.mockImplementation(async ({ message, onEvent }) => {
      emit(onEvent, "message_start", { conversation_id: "conversation-1" });
      if (message !== "Confirm order") {
        emit(onEvent, "tool_call", {
          sequence: 1,
          tool_name: "preview_order",
          arguments: { address: "12 Example Road" },
        });
        emit(onEvent, "tool_result", {
          trace,
        });
        emit(onEvent, "assistant_delta", { text: "A nice option. " });
        emit(onEvent, "assistant_delta", { text: "Review it below." });
        emit(onEvent, "checkout_preview", { preview });
        emit(onEvent, "message_complete", {
          response: "Your order is ready to review.",
          confirmation_required: true,
          order: preview,
          tool_traces: [trace],
        });
      } else {
        emit(onEvent, "tool_result", {
          trace: {
            sequence: 1,
            tool_name: "place_order",
            status: "success",
          },
        });
        emit(onEvent, "message_complete", {
          response: "Your order was placed.",
          confirmation_required: false,
          order: { id: "order-1", status: "PLACED" },
          tool_traces: [],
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

    expect(await screen.findByText("Your order is ready to review.")).toBeInTheDocument();
    expect(screen.getAllByText("Mango Leaf").length).toBeGreaterThan(0);
    expect(refreshCartMock).not.toHaveBeenCalled();
    expect(screen.queryByText(secretConfirmation)).not.toBeInTheDocument();
    fireEvent.click(screen.getByText(/Activity/));
    expect(await screen.findByText("preview_order")).toBeInTheDocument();
    expect(JSON.stringify(document.body.textContent)).not.toContain(secretConfirmation);

    fireEvent.click(screen.getByRole("button", { name: "Confirm this order" }));
    await waitFor(() => expect(streamChat).toHaveBeenLastCalledWith(expect.objectContaining({
      message: "Confirm order",
    })));
    expect(await screen.findByText("Your order was placed.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Confirm this order" })).not.toBeInTheDocument();
    await waitFor(() => expect(refreshCartMock).toHaveBeenCalledOnce());
  });

  it.each(["add_to_cart", "remove_from_cart", "set_cart_quantity"])(
    "refreshes the shared cart after a successful %s tool call",
    async (toolName) => {
      streamChat.mockImplementation(async ({ onEvent }) => {
        emit(onEvent, "message_start", { conversation_id: "conversation-1" });
        emit(onEvent, "tool_result", {
          trace: {
            sequence: 1,
            tool_name: toolName,
            status: "success",
          },
        });
        emit(onEvent, "message_complete", {
          response: "Your cart is updated.",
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
      fireEvent.change(screen.getByRole("textbox", { name: "Message Genie" }), {
        target: { value: "Update my cart" },
      });
      fireEvent.submit(screen.getByRole("form", { name: "Message Genie" }));

      await waitFor(() => expect(refreshCartMock).toHaveBeenCalledOnce());
    },
  );

  it("asks Genie for a separate approval above ₹2,000", async () => {
    const preview = {
      restaurant_name: "Mango Leaf",
      items: [{ dish_id: "D100", name: "Lemon rice", quantity: 10, subtotal: 2400 }],
      item_subtotal: 2400,
      delivery_fee: 0,
      final_total: 2400,
      delivery_address: "12 Example Road",
      requires_high_value_approval: true,
      standard_confirmed: false,
      high_value_confirmed: false,
    };

    streamChat.mockImplementation(async ({ message, onEvent }) => {
      emit(onEvent, "message_start", { conversation_id: "conversation-high" });
      if (message === "Confirm order") {
        emit(onEvent, "message_complete", {
          response: "Your standard approval is recorded. Confirm the high-value order separately.",
          confirmation_required: true,
          requires_high_value_approval: true,
          standard_confirmed: true,
          high_value_confirmed: false,
          order: { ...preview, standard_confirmed: true },
          tool_traces: [],
        });
      } else if (message === "Confirm high-value order") {
        emit(onEvent, "message_complete", {
          response: "Your order was placed.",
          confirmation_required: false,
          order: { id: "order-high", status: "PLACED" },
          tool_traces: [],
        });
      } else {
        emit(onEvent, "checkout_preview", { preview });
        emit(onEvent, "message_complete", {
          response: "Review this high-value order.",
          confirmation_required: true,
          requires_high_value_approval: true,
          order: preview,
          tool_traces: [],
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
      screen.getByRole("button", { name: "Continue to high-value approval" }),
    );
    await waitFor(() =>
      expect(streamChat).toHaveBeenLastCalledWith(
        expect.objectContaining({ message: "Confirm order" }),
      ),
    );
    fireEvent.click(
      await screen.findByRole("button", { name: "Confirm high-value order" }),
    );
    await waitFor(() =>
      expect(streamChat).toHaveBeenLastCalledWith(
        expect.objectContaining({ message: "Confirm high-value order" }),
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
