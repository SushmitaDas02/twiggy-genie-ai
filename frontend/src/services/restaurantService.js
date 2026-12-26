import { api } from "./api";

export async function listRestaurants(params = {}, signal) {
  const { data } = await api.get("/api/restaurants", { params, signal });
  return data;
}

export async function getRestaurant(restaurantId, signal) {
  const { data } = await api.get(`/api/restaurants/${encodeURIComponent(restaurantId)}`, {
    signal,
  });
  return data;
}

export async function getMenu(restaurantId, params = {}, signal) {
  const { data } = await api.get(
    `/api/restaurants/${encodeURIComponent(restaurantId)}/menu`,
    { params, signal },
  );
  return data;
}
