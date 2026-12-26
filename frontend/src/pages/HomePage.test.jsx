import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { MemoryRouter } from "react-router-dom";

import { AuthProvider } from "../contexts/AuthContext";
import { TOKEN_STORAGE_KEY } from "../services/api";
import { HomePage } from "./HomePage";

const { getCurrentUserMock, listRestaurantsMock } = vi.hoisted(() => ({
  getCurrentUserMock: vi.fn(),
  listRestaurantsMock: vi.fn(),
}));

vi.mock("../services/authService", () => ({
  getCurrentUser: getCurrentUserMock,
  login: vi.fn(),
  signup: vi.fn(),
}));

vi.mock("../services/restaurantService", () => ({
  listRestaurants: listRestaurantsMock,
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

function renderExplore() {
  sessionStorage.setItem(TOKEN_STORAGE_KEY, "profile-token");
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
  });

  it("starts empty even after loading an authenticated profile with a saved city", async () => {
    renderExplore();
    const city = screen.getByLabelText("City");

    await waitFor(() => expect(getCurrentUserMock).toHaveBeenCalled());
    expect(city).toHaveValue("");
    expect(city).toHaveAttribute("placeholder", "Enter city");
  });

  it("shows exactly the city text the user types", async () => {
    const user = userEvent.setup();
    renderExplore();
    const city = screen.getByLabelText("City");

    await user.type(city, "Mysuru");

    expect(city).toHaveValue("Mysuru");
    await waitFor(() => expect(latestSearchParams().city).toBe("Mysuru"));
  });

  it("lets Backspace remove the last character without restoring the profile city", async () => {
    const user = userEvent.setup();
    renderExplore();
    const city = screen.getByLabelText("City");

    await user.type(city, "Mysuru");
    await user.keyboard("{Backspace}");

    expect(city).toHaveValue("Mysur");
    await waitFor(() => expect(latestSearchParams().city).toBe("Mysur"));
  });

  it("keeps the input empty after clearing it and after search results update", async () => {
    const user = userEvent.setup();
    renderExplore();
    const city = screen.getByLabelText("City");

    await user.type(city, "Mysuru");
    await user.clear(city);
    expect(city).toHaveValue("");

    await screen.findByText("Response restaurant");
    await waitFor(() => expect(latestSearchParams().city).toBeUndefined());
    expect(city).toHaveValue("");
    expect(city).not.toHaveValue("Bengaluru");
  });

  it("does not replace the current input when a restaurant response contains city data", async () => {
    const user = userEvent.setup();
    listRestaurantsMock.mockResolvedValue({
      ...restaurantResponse,
      city: "Server Default City",
    });
    renderExplore();
    const city = screen.getByLabelText("City");

    await user.type(city, "Mysuru");
    await screen.findByText("Response restaurant");

    expect(city).toHaveValue("Mysuru");
  });

  it("continues sending cuisine, rating, price, and vegetarian filters", async () => {
    renderExplore();
    fireEvent.change(screen.getByLabelText("Cuisine"), { target: { value: "Indian" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Minimum rating" }), { target: { value: "4.5" } });
    fireEvent.change(screen.getByRole("combobox", { name: "Price band" }), { target: { value: "3" } });
    fireEvent.click(screen.getByRole("checkbox", { name: "Vegetarian menu" }));

    await waitFor(() => {
      expect(latestSearchParams()).toMatchObject({
        city: undefined,
        cuisine: "Indian",
        min_rating: "4.5",
        vegetarian: true,
        price_min: 3,
        price_max: 3,
      });
    });
    expect(screen.getByLabelText("City")).toHaveValue("");
  });

  it("debounces partial city searches and ignores stale restaurant results", async () => {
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

    renderExplore();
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
