import { api } from "./api";

export async function login(credentials) {
  const { data } = await api.post("/api/auth/login", credentials);
  return data;
}

export async function signup(payload) {
  const { data } = await api.post("/api/auth/signup", payload);
  return data;
}

export async function getCurrentUser() {
  const { data } = await api.get("/api/auth/me");
  return data;
}

export async function updateProfile(payload) {
  const { data } = await api.put("/api/auth/me", payload);
  return data;
}
