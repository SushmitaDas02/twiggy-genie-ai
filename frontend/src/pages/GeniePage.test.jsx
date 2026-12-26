import { fireEvent, render, screen, waitFor } from "@testing-library/react";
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

  it.each(["add_to_cart", "remove_from_cart"])(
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
