import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { CartPage } from "./CartPage";

const mocks = vi.hoisted(() => ({
  refreshCart: vi.fn(),
  changeQuantity: vi.fn(),
  removeItem: vi.fn(),
  emptyCart: vi.fn(),
  showToast: vi.fn(),
  previewOrder: vi.fn(),
  acknowledgeHighValue: vi.fn(),
  placeOrder: vi.fn(),
  cart: null,
}));

vi.mock("../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { address: "12 Example Road" } }),
}));

vi.mock("../contexts/CartContext", () => ({
  useCart: () => ({
    cart: mocks.cart || {
      id: "cart-1",
      restaurant_id: "R001",
      subtotal: 180,
      items: [{
        id: "cart-line-1",
        dish_id: "D100",
        dish_name: "Lemon rice",
        restaurant_id: "R001",
        quantity: 1,
        unit_price: 180,
        subtotal: 180,
      }],
    },
    loading: false,
    error: "",
    refreshCart: mocks.refreshCart,
    changeQuantity: mocks.changeQuantity,
    removeItem: mocks.removeItem,
    emptyCart: mocks.emptyCart,
  }),
}));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast: mocks.showToast }),
}));

vi.mock("../services/orderService", () => ({
  previewOrder: mocks.previewOrder,
  acknowledgeHighValue: mocks.acknowledgeHighValue,
  placeOrder: mocks.placeOrder,
}));

describe("backend cart and checkout schemas", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.cart = null;
    mocks.refreshCart.mockResolvedValue(undefined);
  });

  it("uses CartRead line IDs and places only after the backend preview", async () => {
    mocks.previewOrder.mockResolvedValue({
      confirmation_id: "confirmation-1",
      restaurant_id: "R001",
      restaurant_name: "Mango Leaf",
      items: [{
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
      requires_high_value_confirmation: false,
      high_value_warning: null,
    });
    mocks.placeOrder.mockResolvedValue({ id: "order-1", status: "PLACED" });

    render(<MemoryRouter><CartPage /></MemoryRouter>);
    expect(screen.getByText("Lemon rice")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /review order/i }));

    expect(await screen.findByText("Your checkout preview")).toBeInTheDocument();
    expect(mocks.previewOrder).toHaveBeenCalledWith({
      delivery_address: "12 Example Road",
    });
    expect(mocks.placeOrder).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Confirm this order" }));
    await waitFor(() => expect(mocks.placeOrder).toHaveBeenCalledWith({
      confirmation_id: "confirmation-1",
      confirmed: true,
    }));
    expect(mocks.acknowledgeHighValue).not.toHaveBeenCalled();
    await waitFor(() => expect(mocks.refreshCart).toHaveBeenCalled());
  });

  it("requires a separate high-value acknowledgment before placement", async () => {
    mocks.previewOrder.mockResolvedValue({
      confirmation_id: "high-value-confirmation",
      restaurant_id: "R001",
      restaurant_name: "Mango Leaf",
      items: [{
        dish_id: "D100",
        dish_name: "Lemon rice",
        quantity: 10,
        unit_price: 240,
        subtotal: 2400,
      }],
      item_subtotal: 2400,
      delivery_fee: 0,
      final_total: 2400,
      delivery_address: "12 Example Road",
      requires_high_value_confirmation: true,
      high_value_warning: "Order total exceeds the high-value threshold.",
    });
    mocks.acknowledgeHighValue.mockResolvedValue({ acknowledged: true });
    mocks.placeOrder.mockResolvedValue({ id: "order-high", status: "PLACED" });

    render(<MemoryRouter><CartPage /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: /review order/i }));
    expect(await screen.findByText("Order total exceeds the high-value threshold.")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Acknowledge high-value warning" }));
    await waitFor(() => expect(mocks.acknowledgeHighValue).toHaveBeenCalledWith({
      confirmation_id: "high-value-confirmation",
      acknowledged: true,
    }));
    expect(mocks.placeOrder).not.toHaveBeenCalled();

    fireEvent.click(await screen.findByRole("button", { name: "Confirm high-value order" }));
    await waitFor(() => expect(mocks.placeOrder).toHaveBeenCalledWith({
      confirmation_id: "high-value-confirmation",
      confirmed: true,
    }));
  });

  it("updates cart items using their backend CartItemRead IDs", async () => {
    render(<MemoryRouter><CartPage /></MemoryRouter>);
    fireEvent.click(screen.getByRole("button", { name: "Increase Lemon rice quantity" }));

    await waitFor(() => expect(mocks.changeQuantity).toHaveBeenCalledWith(
      "cart-line-1",
      2,
    ));
  });
});
