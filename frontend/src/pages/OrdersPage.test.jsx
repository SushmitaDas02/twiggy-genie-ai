import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import { OrderDetailPage, OrdersPage } from "./OrdersPage";
import { cancelOrder, getOrder, listOrders, trackOrder } from "../services/orderService";
import { formatDate } from "../utils/format";

const { showToastMock } = vi.hoisted(() => ({ showToastMock: vi.fn() }));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast: showToastMock }),
}));

vi.mock("../services/orderService", () => ({
  cancelOrder: vi.fn(),
  getOrder: vi.fn(),
  listOrders: vi.fn(),
  trackOrder: vi.fn(),
}));

const lifecycleStages = [
  { status: "PLACED", title: "Order placed", description: "We received your order." },
  { status: "ACCEPTED", title: "Restaurant accepted", description: "The restaurant accepted your order." },
  { status: "PREPARING", title: "Preparing", description: "The restaurant is preparing your food." },
  { status: "OUT_FOR_DELIVERY", title: "Out for delivery", description: "Your order is on its way." },
  { status: "DELIVERED", title: "Delivered", description: "Your order has been delivered." },
];
const placedAt = "2026-01-02T10:00:00Z";

function createLifecycle(status, timestamps = {}) {
  const currentIndex = lifecycleStages.findIndex((stage) => stage.status === status);
  const completedIndex = status === "CANCELLED" ? 0 : currentIndex;
  return {
    current_status_description: status === "CANCELLED"
      ? "This order was cancelled."
      : lifecycleStages[currentIndex].description,
    stages: lifecycleStages.map((stage, index) => ({
      ...stage,
      occurred_at: timestamps[stage.status] || (
        stage.status === "PLACED" ? placedAt : null
      ),
      is_completed: status === "DELIVERED" || index < completedIndex,
      is_current: stage.status === status,
    })),
    next_expected_stage: status === "CANCELLED" || status === "DELIVERED"
      ? null
      : lifecycleStages[currentIndex + 1].status,
    is_delivered: status === "DELIVERED",
    is_cancelled: status === "CANCELLED",
  };
}

const order = {
  id: "order-1",
  restaurant_id: "R001",
  restaurant_name: "Mango Leaf",
  status: "PLACED",
  created_at: placedAt,
  updated_at: "2026-01-02T10:00:00Z",
  items: [
    { dish_id: "D100", restaurant_id: "R001", restaurant_name: "Mango Leaf", name: "Lemon rice", quantity: 1, subtotal: 180 },
    { dish_id: "D200", restaurant_id: "R002", restaurant_name: "Chettinad Kitchen", name: "Chicken curry", quantity: 1, subtotal: 220 },
  ],
  restaurant_groups: [
    {
      restaurant_id: "R001",
      restaurant_name: "Mango Leaf",
      status: "PLACED",
      items: [{ dish_id: "D100", restaurant_id: "R001", restaurant_name: "Mango Leaf", name: "Lemon rice", quantity: 1, subtotal: 180 }],
      subtotal: 180,
    },
    {
      restaurant_id: "R002",
      restaurant_name: "Chettinad Kitchen",
      status: "PLACED",
      items: [{ dish_id: "D200", restaurant_id: "R002", restaurant_name: "Chettinad Kitchen", name: "Chicken curry", quantity: 1, subtotal: 220 }],
      subtotal: 220,
    },
  ],
  item_subtotal: 400,
  delivery_fee: 25,
  final_total: 205,
  delivery_address: "12 Example Road",
  lifecycle: createLifecycle("PLACED"),
};

describe("order status and cancellation", () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    vi.spyOn(window, "confirm").mockReturnValue(true);
    getOrder.mockResolvedValue(order);
    trackOrder.mockResolvedValue({
      order_id: "order-1",
      status: "PLACED",
      updated_at: order.updated_at,
      lifecycle: order.lifecycle,
    });
  });

  it("loads the owned order and refreshes it after a successful cancellation", async () => {
    cancelOrder.mockResolvedValue({
      ...order,
      status: "CANCELLED",
      lifecycle: createLifecycle("CANCELLED"),
    });

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Mango Leaf")).toBeInTheDocument();
    expect(screen.getByText("Chettinad Kitchen")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Combined order" })).toBeInTheDocument();
    expect(
      screen.getByText(`Order placed ${formatDate(order.created_at)} · #order-1`),
    ).toBeInTheDocument();
    expect(
      screen.getByText((content) =>
        content.includes(`Last updated ${formatDate(order.updated_at)}.`),
      ),
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Cancel order" }));
    await waitFor(() => expect(cancelOrder).toHaveBeenCalledWith("order-1"));
    expect(await screen.findByText("This order was cancelled.")).toBeInTheDocument();
    expect(trackOrder).toHaveBeenCalledWith("order-1");
  });

  it("keeps the placement time based on created_at when updated_at changes", async () => {
    const firstUpdatedAt = "2026-12-26T11:00:00Z";
    const laterUpdatedAt = "2026-12-27T06:00:00Z";
    const acceptedLifecycle = createLifecycle("ACCEPTED", {
      ACCEPTED: "2026-12-26T11:30:00Z",
    });
    getOrder
      .mockResolvedValueOnce({ ...order, updated_at: firstUpdatedAt })
      .mockResolvedValueOnce({
        ...order,
        status: "ACCEPTED",
        updated_at: laterUpdatedAt,
        lifecycle: acceptedLifecycle,
      });
    trackOrder
      .mockResolvedValueOnce({
        order_id: order.id,
        status: order.status,
        updated_at: firstUpdatedAt,
        lifecycle: order.lifecycle,
      })
      .mockResolvedValueOnce({
        order_id: order.id,
        status: "ACCEPTED",
        updated_at: laterUpdatedAt,
        lifecycle: acceptedLifecycle,
      });

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    const placedLabel = `Order placed ${formatDate(order.created_at)} · #order-1`;
    expect(await screen.findByText(placedLabel)).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
    await waitFor(() => {
      expect(screen.getByText(placedLabel)).toBeInTheDocument();
      expect(
        screen.getByText((content) =>
          content.includes(`Last updated ${formatDate(laterUpdatedAt)}.`),
        ),
      ).toBeInTheDocument();
      expect(screen.getByText("Accepted")).toBeInTheDocument();
      expect(
        screen.getByText("Restaurant accepted", { selector: "strong" })
          .closest(".timeline-step"),
      ).toHaveAttribute("aria-current", "step");
    });
    expect(trackOrder).toHaveBeenCalledTimes(2);
  });

  it("prevents a second manual refresh while the first is in flight", async () => {
    const acceptedAt = "2026-12-26T11:30:00Z";
    const acceptedLifecycle = createLifecycle("ACCEPTED", {
      ACCEPTED: acceptedAt,
    });
    let resolveOrder;
    let resolveTracking;
    getOrder
      .mockResolvedValueOnce(order)
      .mockImplementationOnce(() => new Promise((resolve) => {
        resolveOrder = resolve;
      }));
    trackOrder
      .mockResolvedValueOnce({
        order_id: order.id,
        status: order.status,
        updated_at: order.updated_at,
        lifecycle: order.lifecycle,
      })
      .mockImplementationOnce(() => new Promise((resolve) => {
        resolveTracking = resolve;
      }));

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await screen.findByRole("heading", { name: "Mango Leaf" });
    const refreshButton = screen.getByRole("button", { name: "Refresh status" });
    fireEvent.click(refreshButton);
    expect(refreshButton).toBeDisabled();
    fireEvent.click(refreshButton);
    expect(getOrder).toHaveBeenCalledTimes(2);
    expect(trackOrder).toHaveBeenCalledTimes(2);

    await act(async () => {
      resolveOrder({
        ...order,
        status: "ACCEPTED",
        updated_at: acceptedAt,
        lifecycle: acceptedLifecycle,
      });
      resolveTracking({
        order_id: order.id,
        status: "ACCEPTED",
        updated_at: acceptedAt,
        lifecycle: acceptedLifecycle,
      });
    });
    expect(
      screen.getByText("Restaurant accepted", { selector: "strong" })
        .closest(".timeline-step"),
    ).toHaveAttribute("aria-current", "step");
  });

  it("shows a readable error when a manual refresh fails", async () => {
    getOrder
      .mockResolvedValueOnce(order)
      .mockRejectedValueOnce(new Error("network unavailable"));

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    await screen.findByRole("heading", { name: "Mango Leaf" });
    fireEvent.click(screen.getByRole("button", { name: "Refresh status" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "This order couldn’t be loaded.",
    );
  });

  it("shows created_at as the placement time in the orders list", async () => {
    const laterUpdatedAt = "2026-12-27T06:00:00Z";
    const acceptedOrder = { ...order, status: "ACCEPTED", updated_at: laterUpdatedAt };
    listOrders
      .mockResolvedValueOnce({ items: [{ ...order, updated_at: laterUpdatedAt }] })
      .mockResolvedValueOnce({ items: [acceptedOrder] });

    render(
      <MemoryRouter initialEntries={["/orders"]}>
        <Routes>
          <Route path="/orders" element={<OrdersPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(
      await screen.findByText(`Placed ${formatDate(order.created_at)} · 2 items`),
    ).toBeInTheDocument();
    expect(
      screen.queryByText(`Placed ${formatDate(laterUpdatedAt)} · 2 items`),
    ).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText("Accepted")).toBeInTheDocument();
    expect(listOrders).toHaveBeenCalledTimes(2);
  });

  it("shows a safe fallback for missing or invalid timestamps", async () => {
    getOrder.mockResolvedValue({
      ...order,
      created_at: "not-a-timestamp",
      updated_at: undefined,
    });
    trackOrder.mockResolvedValue({
      order_id: order.id,
      status: order.status,
      updated_at: undefined,
    });

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(
      await screen.findByText("Order placed Date unavailable · #order-1"),
    ).toBeInTheDocument();
  });

  it("does not automatically refresh order detail or tracking", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("heading", { name: "Mango Leaf" })).toBeInTheDocument();
    expect(getOrder).toHaveBeenCalledTimes(1);
    expect(trackOrder).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(getOrder).toHaveBeenCalledTimes(1);
    expect(trackOrder).toHaveBeenCalledTimes(1);
  });

  it("shows the latest saved lifecycle when the order page is reopened", async () => {
    const acceptedAt = "2026-01-02T10:30:00Z";
    const acceptedLifecycle = createLifecycle("ACCEPTED", {
      ACCEPTED: acceptedAt,
    });
    getOrder.mockResolvedValue({
      ...order,
      status: "ACCEPTED",
      lifecycle: acceptedLifecycle,
    });
    trackOrder.mockResolvedValue({
      order_id: order.id,
      status: "ACCEPTED",
      updated_at: acceptedAt,
      lifecycle: acceptedLifecycle,
    });

    render(
      <MemoryRouter initialEntries={["/orders/order-1"]}>
        <Routes>
          <Route path="/orders/:orderId" element={<OrderDetailPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByText("Accepted")).toBeInTheDocument();
    expect(
      screen.getByText("Order placed", { selector: "strong" }).closest(".timeline-step"),
    ).toHaveClass("timeline-step-done");
    expect(
      screen.getByText("Restaurant accepted", { selector: "strong" })
        .closest(".timeline-step"),
    ).toHaveAttribute("aria-current", "step");
    expect(
      screen.getByText("Preparing", { selector: "strong" }).closest(".timeline-step"),
    ).toHaveClass("timeline-step-pending");
    expect(screen.getByLabelText("Completed")).toBeInTheDocument();
    expect(screen.getByText(formatDate(acceptedAt))).toBeInTheDocument();
    expect(trackOrder).toHaveBeenCalledTimes(1);
  });

  it("does not automatically reload the Orders list", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    listOrders.mockResolvedValue({ items: [order] });

    render(
      <MemoryRouter initialEntries={["/orders"]}>
        <Routes>
          <Route path="/orders" element={<OrdersPage />} />
        </Routes>
      </MemoryRouter>,
    );

    expect(await screen.findByRole("heading", { name: "Combined order" })).toBeInTheDocument();
    expect(listOrders).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15000);
    });
    expect(listOrders).toHaveBeenCalledTimes(1);
  });
});
