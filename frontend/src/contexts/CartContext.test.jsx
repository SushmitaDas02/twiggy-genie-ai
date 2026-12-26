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
      {cart.items[0]?.dietary_issue || "No restricted cart items"}
    </p>
  );
}

const unrestrictedCart = {
  restaurant_id: "R001",
  restaurant_name: "Test Restaurant",
  items: [{
    dish_id: "D0002",
    name: "Chicken dish",
    quantity: 1,
    dietary_allowed: true,
    dietary_issue: null,
  }],
  restaurant_groups: [],
  subtotal: 100,
};

const restrictedCart = {
  ...unrestrictedCart,
  items: [{
    ...unrestrictedCart.items[0],
    dietary_allowed: false,
    dietary_issue: "This dish cannot be added because your profile diet preference is Vegetarian.",
  }],
};

describe("cart profile revalidation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    authState.token = "profile-token";
    authState.user = { diet: "nonveg", allergens: [] };
    getCart.mockResolvedValueOnce(unrestrictedCart).mockResolvedValueOnce(restrictedCart);
  });

  it("reloads the existing cart when the profile diet changes and shows backend restrictions", async () => {
    const view = render(
      <CartProvider>
        <CartStatus />
      </CartProvider>,
    );
    expect(await screen.findByText("No restricted cart items")).toBeInTheDocument();

    authState.user = { diet: "veg", allergens: [] };
    view.rerender(
      <CartProvider>
        <CartStatus />
      </CartProvider>,
    );

    expect(await screen.findByText(restrictedCart.items[0].dietary_issue)).toBeInTheDocument();
    await waitFor(() => expect(getCart).toHaveBeenCalledTimes(2));
  });
});
