import { afterEach, describe, expect, it, vi } from "vitest";

describe("API client startup configuration", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
    vi.resetModules();
  });

  it("uses the local FastAPI default when VITE_API_BASE_URL is absent", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    vi.resetModules();

    const { API_BASE_URL, api } = await import("./api");

    expect(API_BASE_URL).toBe("http://127.0.0.1:8000");
    expect(api.defaults.baseURL).toBe("/");
  });

  it("requires an explicit API URL in production builds", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "");
    vi.stubEnv("DEV", false);
    vi.resetModules();

    await expect(import("./api")).rejects.toThrow(
      "VITE_API_BASE_URL is required",
    );
  });
});
