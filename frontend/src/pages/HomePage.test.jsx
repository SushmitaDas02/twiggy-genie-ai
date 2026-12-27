import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { AuthProvider } from "../contexts/AuthContext";
import { TOKEN_STORAGE_KEY } from "../services/api";
import { HomePage } from "./HomePage";

const { getCurrentUserMock, listRestaurantsMock, getUsualOrderMock } = vi.hoisted(() => ({
  getCurrentUserMock: vi.fn(),
  listRestaurantsMock: vi.fn(),
  getUsualOrderMock: vi.fn(),
}));

vi.mock("../services/authService", () => ({
  getCurrentUser: getCurrentUserMock,
  login: vi.fn(),
  signup: vi.fn(),
}));

vi.mock("../services/restaurantService", () => ({
  listRestaurants: listRestaurantsMock,
}));
vi.mock("../services/orderService", () => ({
  getUsualOrder: getUsualOrderMock,
}));

const profileWithSavedCity = {
  id: "user-1",
  name: "Mira Rao",
  email: "mira@example.test",
  address: "12 Example Road",
  city: "Bengaluru",
  diet: "veg",
  allergens: [],
  default_budget: 500,
};

const restaurantResponse = {
  items: [{
    id: "R001",
    name: "Response restaurant",
    city: "Response City",
    cuisine: "Indian",
    rating: 4.5,
    price_band: 2,
    is_open: true,
  }],
  total: 1,
};

function renderExplore({ authenticated = true } = {}) {
  if (authenticated) localStorage.setItem(TOKEN_STORAGE_KEY, "profile-token");
  return render(
    <MemoryRouter>
      <AuthProvider>
        <HomePage />
      </AuthProvider>
    </MemoryRouter>,
  );
}

function latestSearchParams() {
  return listRestaurantsMock.mock.calls.at(-1)?.[0];
}

describe("Explore city search", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  beforeEach(() => {
    vi.clearAllMocks();
    getCurrentUserMock.mockResolvedValue(profileWithSavedCity);
    listRestaurantsMock.mockResolvedValue(restaurantResponse);
    getUsualOrderMock.mockResolvedValue({ has_history: false });
  });

  it("defaults authenticated restaurant browsing to the saved profile city", async () => {
    renderExplore();
    expect(await screen.findByRole("button", { name: "My city" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await waitFor(() => expect(latestSearchParams().city).toBe("Bengaluru"));
  });

  it("switches to a different supported city and filters restaurants there", async () => {
    const user = userEvent.setup();
    renderExplore();
    await user.click(await screen.findByRole("button", { name: "Other city" }));
    const city = screen.getByRole("combobox", { name: "Other city" });
    expect(city).toHaveValue("Mumbai");
    await waitFor(() => expect(latestSearchParams().city).toBe("Mumbai"));
    await user.selectOptions(city, "Delhi");
    await waitFor(() => expect(latestSearchParams().city).toBe("Delhi"));
  });

  it("lets guests search any city by name", async () => {
    const user = userEvent.setup();
    renderExplore({ authenticated: false });
    const city = screen.getByLabelText("City");

    await user.type(city, "Mysuru");
    expect(city).toHaveValue("Mysuru");
    await waitFor(() => expect(latestSearchParams().city).toBe("Mysuru"));
  });

  it("continues sending cuisine, rating, price, and vegetarian filters", async () => {
    renderExplore();
    await screen.findByRole("button", { name: "My city" });
    fireEvent.change(screen.getByLabelText("Cuisine"), { target: { value: "Indian" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Minimum rating" }), { target: { value: "4.5" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Price band" }), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Vegetarian menu" }));

    await waitFor(() => {
      expect(latestSearchParams()).toMatchObject({
        city: "Bengaluru",
        cuisine: "Indian",
        rating: "4.5",
        vegetarian: true,
        min_price: 3,
        max_price: 3,
      });
    });
  });

  it("debounces guest city searches and ignores stale restaurant results", async () => {
    vi.useFakeTimers();
    let resolveInitialSearch;
    listRestaurantsMock
      .mockImplementationOnce(() => new Promise((resolve) => {
        resolveInitialSearch = resolve;
      }))
      .mockResolvedValue({
        ...restaurantResponse,
        items: [{ ...restaurantResponse.items[0], name: "Latest city result" }],
      });

    renderExplore({ authenticated: false });
    const city = screen.getByLabelText("City");
    fireEvent.change(city, { target: { value: "Beng" } });
    fireEvent.change(city, { target: { value: "Bengal" } });

    expect(listRestaurantsMock).toHaveBeenCalledTimes(1);
    await act(async () => {
      vi.advanceTimersByTime(299);
    });
    expect(listRestaurantsMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      vi.advanceTimersByTime(1);
      await Promise.resolve();
    });
    expect(listRestaurantsMock).toHaveBeenCalledTimes(2);
    expect(latestSearchParams().city).toBe("Bengal");
    expect(screen.getByText("Latest city result")).toBeInTheDocument();

    await act(async () => {
      resolveInitialSearch(restaurantResponse);
      await Promise.resolve();
    });
    expect(screen.queryByText("Response restaurant")).not.toBeInTheDocument();
    expect(city).toHaveValue("Bengal");
  });
});
