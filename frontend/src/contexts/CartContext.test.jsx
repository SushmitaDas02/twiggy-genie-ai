import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { CartProvider, useCart } from "./CartContext";
import { getCart } from "../services/cartService";

const { authState } = vi.hoisted(() => ({
  authState: {
    token: "profile-token",
    user: { diet: "nonveg", allergens: [] },
  },
}));

vi.mock("./AuthContext", () => ({
  useAuth: () => authState,
}));

vi.mock("../services/cartService", () => ({
  addCartItem: vi.fn(),
  clearCart: vi.fn(),
  getCart: vi.fn(),
  removeCartItem: vi.fn(),
  updateCartItem: vi.fn(),
}));

function CartStatus() {
  const { cart } = useCart();
  return (
    <p>
      {cart.items[0]?.dish_name || "Cart is empty"}
    </p>
  );
}

const cartRead = {
  restaurant_id: "R001",
  items: [{
    id: "CI001",
    dish_id: "D0002",
    dish_name: "Chicken dish",
    quantity: 1,
    unit_price: 100,
    subtotal: 100,
  }],
  subtotal: 100,
};

describe("cart profile revalidation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.token = "profile-token";
    authState.user = { diet: "nonveg", allergens: [] };
    getCart.mockResolvedValue(cartRead);
  });

  it("reloads the backend CartRead when the profile diet changes", async () => {
    const view = render(
      <CartProvider>
        <CartStatus />
      </CartProvider>,
    );
    expect(await screen.findByText("Chicken dish")).toBeInTheDocument();

    authState.user = { diet: "veg", allergens: [] };
    view.rerender(
      <CartProvider>
        <CartStatus />
      </CartProvider>,
    );

    expect(await screen.findByText("Chicken dish")).toBeInTheDocument();
    await waitFor(() => expect(getCart).toHaveBeenCalledTimes(2));
  });
});
