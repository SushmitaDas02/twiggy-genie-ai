import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter, Route, Routes } from "react-router-dom";

import { RestaurantPage } from "./RestaurantPage";
import { getMenu, getRestaurant } from "../services/restaurantService";

const { addItem, showToast, profileState } = vi.hoisted(() => ({
  addItem: vi.fn(),
  showToast: vi.fn(),
  profileState: {
    user: {
      diet: "veg",
      allergens: [],
    },
  },
}));

vi.mock("../contexts/AuthContext", () => ({
  useAuth: () => ({ isAuthenticated: true, user: profileState.user }),
}));

vi.mock("../contexts/CartContext", () => ({
  useCart: () => ({ addItem }),
}));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast }),
}));

vi.mock("../services/restaurantService", () => ({
  getMenu: vi.fn(),
  getRestaurant: vi.fn(),
}));

const restaurant = {
  id: "R001",
  name: "Test Restaurant",
  city: "Bengaluru",
  cuisine: "Indian",
  description: "Test menu",
  rating: 4.5,
  open_hours: "09:00-22:00",
  is_open: true,
  accepting_orders: true,
};

function renderRestaurantPage() {
  return render(
    <MemoryRouter initialEntries={["/restaurants/R001"]}>
      <Routes>
        <Route path="/restaurants/:restaurantId" element={<RestaurantPage />} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("restaurant menu dietary availability", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    profileState.user = { diet: "veg", allergens: [] };
    getRestaurant.mockResolvedValue(restaurant);
    getMenu.mockResolvedValue({ items: [
      {
        id: "D0001",
        name: "Vegetarian dish",
        veg_type: "veg",
        allergens: [],
        jain_friendly: false,
        spice_level: 1,
        price: 100,
        rating: 4.5,
        is_available: true,
      },
      {
        id: "D0002",
        name: "Chicken dish",
        veg_type: "nonveg",
        allergens: [],
        jain_friendly: false,
        spice_level: 2,
        price: 200,
        rating: 4.5,
        is_available: true,
      },
      {
        id: "D0003",
        name: "Egg dish",
        veg_type: "egg",
        allergens: [],
        jain_friendly: false,
        spice_level: 2,
        price: 150,
        rating: 4.5,
        is_available: true,
      },
    ] });
  });

  it("disables egg and non-vegetarian dishes while leaving vegetarian dishes addable", async () => {
    renderRestaurantPage();

    expect(await screen.findByText("Chicken dish")).toBeInTheDocument();
    expect(screen.getAllByText("Not available — your profile is Vegetarian.")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Add Chicken dish to cart" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add Egg dish to cart" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Add Vegetarian dish to cart" })).toBeEnabled();
  });

  it("shows a readable backend dietary rejection if another add path is attempted", async () => {
    const user = userEvent.setup();
    const rejection = "This dish cannot be added because your profile diet preference is Vegetarian.";
    addItem.mockRejectedValue({ response: { data: { detail: rejection } } });
    getMenu.mockResolvedValueOnce({ items: [
      {
        id: "D0001",
        name: "Vegetarian dish",
        veg_type: "veg",
        allergens: [],
        jain_friendly: false,
        spice_level: 1,
        price: 100,
        rating: 4.5,
        is_available: true,
      },
    ] });
    renderRestaurantPage();

    await user.click(await screen.findByRole("button", { name: "Add Vegetarian dish to cart" }));

    await waitFor(() => expect(showToast).toHaveBeenCalledWith(rejection, "error"));
  });
});
