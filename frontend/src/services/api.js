import axios from "axios";

export const TOKEN_STORAGE_KEY = "twiggy_access_token";
const DEFAULT_DEV_API_BASE_URL = "http://127.0.0.1:8000";

export function normalizeApiBaseUrl(value) {
  if (typeof value !== "string" || !value.trim()) {
    throw new Error(
      "VITE_API_BASE_URL is required. Copy .env.example to .env and set the FastAPI base URL.",
    );
  }

  let parsed;
  try {
    parsed = new URL(value.trim());
  } catch {
    throw new Error(
      "VITE_API_BASE_URL must be an absolute HTTP or HTTPS URL.",
    );
  }

  if (
    !["http:", "https:"].includes(parsed.protocol) ||
    parsed.username ||
    parsed.password ||
    parsed.search ||
    parsed.hash
  ) {
    throw new Error(
      "VITE_API_BASE_URL must be an HTTP(S) URL without credentials, query, or fragment.",
    );
  }

  const path = parsed.pathname.replace(/\/+$/, "");
  return `${parsed.origin}${path}`;
}

const configuredApiBaseUrl = import.meta.env.VITE_API_BASE_URL?.trim();
export const API_BASE_URL = normalizeApiBaseUrl(
  configuredApiBaseUrl ||
    (import.meta.env.DEV ? DEFAULT_DEV_API_BASE_URL : window.location.origin),
);

export const api = axios.create({
  baseURL: import.meta.env.DEV ? "/" : API_BASE_URL,
  timeout: 20_000,
  headers: { Accept: "application/json" },
});

api.interceptors.request.use((config) => {
  const token = sessionStorage.getItem(TOKEN_STORAGE_KEY);
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  (error) => {
    if (error.response?.status === 401) {
      sessionStorage.removeItem(TOKEN_STORAGE_KEY);
      window.dispatchEvent(new Event("twiggy:session-expired"));
    }
    return Promise.reject(error);
  },
);

export function getApiErrorMessage(error, fallback = "Something went wrong.") {
  const detail = error?.response?.data?.detail;
  if (typeof detail === "string") return detail;
  if (detail && typeof detail.message === "string") return detail.message;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => item.msg)
      .filter(Boolean)
      .join(" ");
  }
  return fallback;
}

export function notifyUnauthorized() {
  sessionStorage.removeItem(TOKEN_STORAGE_KEY);
  window.dispatchEvent(new Event("twiggy:session-expired"));
}
