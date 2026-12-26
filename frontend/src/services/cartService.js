import { api } from "./api";

export async function getCart() {
  const { data } = await api.get("/api/cart");
  return data;
}

export async function addCartItem(dishId, quantity = 1) {
  const { data } = await api.post("/api/cart/items", {
    dish_id: dishId,
    quantity,
  });
  return data;
}

export async function updateCartItem(dishId, quantity) {
  const { data } = await api.patch(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    { quantity },
  );
  return data;
}

export async function removeCartItem(dishId) {
  const { data } = await api.delete(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
  );
  return data;
}

export async function clearCart() {
  const { data } = await api.delete("/api/cart");
  return data;
}
