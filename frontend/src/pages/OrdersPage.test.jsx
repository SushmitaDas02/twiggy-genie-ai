import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import { OrderDetailPage, OrdersPage } from "./OrdersPage";
import {
  cancelOrder,
  getOrder,
  listOrders,
  streamOrderEvents,
  trackOrder,
} from "../services/orderService";
import { formatDate } from "../utils/format";

const mocks = vi.hoisted(() => ({ showToast: vi.fn() }));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast: mocks.showToast }),
}));

vi.mock("../services/orderService", () => ({
  cancelOrder: vi.fn(),
  getOrder: vi.fn(),
  listOrders: vi.fn(),
  streamOrderEvents: vi.fn(() => new Promise(() => {})),
  trackOrder: vi.fn(),
}));

const order = {
  id: "order-1",
  restaurant_id: "R001",
  status: "PLACED",
  created_at: "2026-01-02T10:00:00Z",
  updated_at: "2026-01-02T10:00:00Z",
  items: [{
    id: "line-1",
    dish_id: "D100",
    dish_name: "Lemon rice",
    quantity: 1,
    unit_price: 180,
    subtotal: 180,
  }],
  item_subtotal: 180,
  delivery_fee: 25,
  final_total: 205,
  delivery_address: "12 Example Road",
  eta_minutes: 35,
  eta_remaining_minutes: 35,
  status_history: [{
    id: "status-1",
    status: "PLACED",
    changed_at: "2026-01-02T10:00:00Z",
  }],
};

describe("backend order schemas and live tracking", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    getOrder.mockResolvedValue(order);
    listOrders.mockResolvedValue([order]);
    streamOrderEvents.mockImplementation(() => new Promise(() => {}));
    trackOrder.mockResolvedValue(order);
  });

  it("renders order-list arrays and backend dish_name fields", async () => {
    render(
      <MemoryRouter initialEntries={["/orders"]}>
        <Routes><Route path="/orders" element={<OrdersPage />} /></Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Restaurant R001")).length).toBeGreaterThan(0);
    expect(screen.getByText("1 × Lemon rice")).toBeInTheDocument();
    expect(listOrders).toHaveBeenCalledOnce();
  });

  it("shows stage-synced ETA and formats status timestamps in IST", async () => {
    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes><Route path="/orders/:orderId" element={<OrderDetailPage />} /></Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Restaurant R001")).length).toBeGreaterThan(0);
    expect(screen.getByText("35 min remaining")).toBeInTheDocument();
    expect(screen.getAllByText(formatDate(order.created_at)).length).toBeGreaterThan(0);
    expect(formatDate(order.created_at)).toMatch(/IST$/);
    await waitFor(() => expect(streamOrderEvents).toHaveBeenCalledWith(
      "order-1",
      expect.objectContaining({ onUpdate: expect.any(Function) }),
    ));
  });

  it("uses polling when the authenticated SSE connection fails", async () => {
    const accepted = {
      ...order,
      status: "ACCEPTED",
      eta_remaining_minutes: 26,
      status_history: [
        ...order.status_history,
        { id: "status-2", status: "ACCEPTED", changed_at: "2026-01-02T10:05:00Z" },
      ],
    };
    streamOrderEvents.mockRejectedValueOnce(new Error("stream unavailable"));
    trackOrder.mockResolvedValueOnce(accepted);

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes><Route path="/orders/:orderId" element={<OrderDetailPage />} /></Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("26 min remaining")).toBeInTheDocument();
    expect(trackOrder).toHaveBeenCalledWith("order-1");
    expect((await screen.findAllByText("Accepted")).length).toBeGreaterThan(0);
  });

  it("updates live status from SSE and displays Delivered at completion", async () => {
    streamOrderEvents.mockImplementation(async (_id, { onUpdate }) => {
      onUpdate({
        status: "DELIVERED",
        eta_minutes: order.eta_minutes,
        stage_history: [
          ...order.status_history,
          { id: "status-done", status: "DELIVERED", changed_at: "2026-01-02T11:00:00Z" },
        ],
        order: {
          ...order,
          status: "DELIVERED",
          eta_remaining_minutes: 0,
          status_history: [
            ...order.status_history,
            { id: "status-done", status: "DELIVERED", changed_at: "2026-01-02T11:00:00Z" },
          ],
        },
      });
    });

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes><Route path="/orders/:orderId" element={<OrderDetailPage />} /></Routes>
      </MemoryRouter>,
    );

    expect((await screen.findAllByText("Delivered")).length).toBeGreaterThan(0);
    expect(screen.getByText("Order tracking")).toBeInTheDocument();
    expect(trackOrder).not.toHaveBeenCalled();
  });

  it("cancels an order through the owned order endpoint", async () => {
    cancelOrder.mockResolvedValue({
      ...order,
      status: "CANCELLED",
      eta_remaining_minutes: 0,
    });

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes><Route path="/orders/:orderId" element={<OrderDetailPage />} /></Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("button", { name: "Cancel order" })).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel order" }));
    await waitFor(() => expect(cancelOrder).toHaveBeenCalledWith("order-1"));
    expect(await screen.findByText("This order was cancelled.")).toBeInTheDocument();
  });
});
