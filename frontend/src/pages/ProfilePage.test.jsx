import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ProfilePage } from "./ProfilePage";
import { updateProfile } from "../services/authService";

const { setUser, resetConversation, user } = vi.hoisted(() => ({
  setUser: vi.fn(),
  resetConversation: vi.fn(),
  user: {
    id: "user-1",
    name: "Mira Rao",
    email: "mira@example.test",
    address: "12 Example Road",
    city: "Bengaluru",
    diet: "veg",
    allergens: ["peanuts"],
    default_budget: 500,
  },
}));

vi.mock("../contexts/AuthContext", () => ({
  useAuth: () => ({ user, setUser }),
}));

vi.mock("../contexts/ToastContext", () => ({
  useToast: () => ({ showToast: vi.fn() }),
}));

vi.mock("../contexts/GenieContext", () => ({
  useGenieConversation: () => ({ resetConversation }),
}));

vi.mock("../services/authService", () => ({
  updateProfile: vi.fn(),
}));

describe("profile preferences", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("saves supported diet, allergens, address, and budget through the profile API", async () => {
    updateProfile.mockResolvedValue({ ...user, diet: "jain", allergens: ["peanuts", "sesame"], default_budget: 700 });
    render(<ProfilePage />);

    fireEvent.change(screen.getByRole("combobox", { name: "Diet preference" }), { target: { value: "jain" } });
    fireEvent.change(screen.getByRole("textbox", { name: /allergens/i }), { target: { value: "peanuts, sesame" } });
    fireEvent.change(screen.getByRole("spinbutton", { name: /default budget/i }), { target: { value: "700" } });
    fireEvent.submit(screen.getByRole("button", { name: /save changes/i }).closest("form"));

    await waitFor(() => expect(updateProfile).toHaveBeenCalledWith({
      name: "Mira Rao",
      email: "mira@example.test",
      address: "12 Example Road",
      city: "Bengaluru",
      diet: "jain",
      allergens: ["peanuts", "sesame"],
      budget: 700,
    }));
    expect(setUser).toHaveBeenCalledWith(expect.objectContaining({ diet: "jain" }));
  });

  it("clears the active Genie conversation when the saved city changes", async () => {
    updateProfile.mockResolvedValue({ ...user, city: "Mumbai" });
    render(<ProfilePage />);

    expect(screen.getByText(/cities in our current restaurant dataset and ETA map/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole("combobox", { name: "City" }), {
      target: { value: "Mumbai" },
    });
    fireEvent.submit(screen.getByRole("button", { name: /save changes/i }).closest("form"));

    await waitFor(() => expect(resetConversation).toHaveBeenCalledOnce());
    expect(updateProfile).toHaveBeenCalledWith(expect.objectContaining({ city: "Mumbai" }));
  });
});
