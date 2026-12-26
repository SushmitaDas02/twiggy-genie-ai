import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { CartPage } from "./CartPage";
import { placeOrder, previewOrder } from "../services/orderService";

const { refreshCart, changeQuantity, removeItem, emptyCart, cartOverride } = vi.hoisted(() => ({
  refreshCart: vi.fn(),
  changeQuantity: vi.fn(),
  removeItem: vi.fn(),
  emptyCart: vi.fn(),
  cartOverride: { value: null },
}));

vi.mock("../contexts/AuthContext", () => ({
  useAuth: () => ({ user: { address: "12 Example Road" } }),
}));

vi.mock("../contexts/CartContext", () => ({
  useCart: () => ({
    cart: cartOverride.value || {
      restaurant_id: "R001",
      restaurant_name: "Mango Leaf",
      items: [{
        dish_id: "D100",
        restaurant_id: "R001",
        restaurant_name: "Mango Leaf",
        name: "Lemon rice",
        quantity: 1,
        unit_price: 180,
        subtotal: 180,
        available: true,
      }, {
        dish_id: "D200",
        restaurant_id: "R002",
        restaurant_name: "Chettinad Kitchen",
        name: "Chicken curry",
        quantity: 1,
        unit_price: 220,
        subtotal: 220,
        available: true,
      }],
      restaurant_groups: [{
        restaurant_id: "R001",
        restaurant_name: "Mango Leaf",
        items: [{
          dish_id: "D100",
          restaurant_id: "R001",
          restaurant_name: "Mango Leaf",
          name: "Lemon rice",
          quantity: 1,
          unit_price: 180,
          subtotal: 180,
          available: true,
        }],
        subtotal: 180,
      }, {
        restaurant_id: "R002",
        restaurant_name: "Chettinad Kitchen",
        items: [{
          dish_id: "D200",
          restaurant_id: "R002",
          restaurant_name: "Chettinad Kitchen",
          name: "Chicken curry",
          quantity: 1,
          unit_price: 220,
          subtotal: 220,
          available: true,
        }],
        subtotal: 220,
      }],
      subtotal: 400,
    },
    loading: false,
    error: "",
    refreshCart,
    changeQuantity,
    removeItem,
    emptyCart,
  }),
}));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast: vi.fn() }),
}));

vi.mock("../services/orderService", () => ({
  previewOrder: vi.fn(),
  placeOrder: vi.fn(),
}));

describe("cart checkout", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cartOverride.value = null;
  });

  it("uses the backend preview and waits for a separate explicit place action", async () => {
    previewOrder.mockResolvedValue({
      restaurant_name: "Mango Leaf",
      restaurant_groups: [{
        restaurant_id: "R001",
        restaurant_name: "Mango Leaf",
        items: [{ dish_id: "D100", name: "Lemon rice", quantity: 1, subtotal: 180 }],
        subtotal: 180,
      }, {
        restaurant_id: "R002",
        restaurant_name: "Chettinad Kitchen",
        items: [{ dish_id: "D200", name: "Chicken curry", quantity: 1, subtotal: 220 }],
        subtotal: 220,
      }],
      items: [
        { dish_id: "D100", name: "Lemon rice", quantity: 1, subtotal: 180 },
        { dish_id: "D200", name: "Chicken curry", quantity: 1, subtotal: 220 },
      ],
      item_subtotal: 400,
      delivery_fee: 0,
      final_total: 400,
      delivery_address: "12 Example Road",
    });
    placeOrder.mockResolvedValue({ id: "order-1" });

    render(<MemoryRouter><CartPage /></MemoryRouter>);
    expect(screen.getByLabelText("Mango Leaf items")).toBeInTheDocument();
    expect(screen.getByLabelText("Chettinad Kitchen items")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /review order/i }));

    expect(await screen.findByText("Your checkout preview")).toBeInTheDocument();
    expect(screen.getByText("Combined order")).toBeInTheDocument();
    expect(screen.getAllByText("Chettinad Kitchen").length).toBeGreaterThan(0);
    expect(previewOrder).toHaveBeenCalledWith("12 Example Road");
    expect(placeOrder).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole("button", { name: "Confirm this order" }));
    await waitFor(() => expect(placeOrder).toHaveBeenCalledWith("12 Example Road"));
    await waitFor(() => expect(refreshCart).toHaveBeenCalled());
  });

  it("keeps a newly restricted cart item visible and blocks checkout", () => {
    const dietaryIssue = "This dish cannot be added because your profile diet preference is Vegetarian.";
    const restrictedItem = {
      dish_id: "D200",
      restaurant_id: "R002",
      restaurant_name: "Chettinad Kitchen",
      name: "Chicken curry",
      quantity: 1,
      unit_price: 220,
      subtotal: 220,
      available: true,
      dietary_allowed: false,
      dietary_issue: dietaryIssue,
    };
    cartOverride.value = {
      restaurant_id: "R002",
      restaurant_name: "Chettinad Kitchen",
      items: [restrictedItem],
      restaurant_groups: [{
        restaurant_id: "R002",
        restaurant_name: "Chettinad Kitchen",
        items: [restrictedItem],
        subtotal: 220,
      }],
      subtotal: 220,
    };

    render(<MemoryRouter><CartPage /></MemoryRouter>);

    expect(screen.getByRole("alert")).toHaveTextContent(
      "Some cart items no longer match your profile preferences",
    );
    expect(screen.getByText(dietaryIssue)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /increase chicken curry quantity/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /review order/i })).toBeDisabled();
    expect(screen.getByRole("button", { name: /remove/i })).toBeEnabled();
  });
});
