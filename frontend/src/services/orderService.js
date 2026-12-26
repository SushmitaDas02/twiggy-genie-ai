import { api } from "./api";

export async function previewOrder(address) {
  const { data } = await api.post("/api/orders/preview", { address });
  return data;
}

export async function placeOrder(address) {
  const { data } = await api.post("/api/orders", { address });
  return data;
}

export async function listOrders() {
  const { data } = await api.get("/api/orders");
  return data;
}

export async function getOrder(orderId) {
  const { data } = await api.get(
    `/api/orders/${encodeURIComponent(orderId)}`,
  );
  return data;
}

export async function trackOrder(orderId) {
  const { data } = await api.get(
    `/api/orders/${encodeURIComponent(orderId)}/track`,
  );
  return data;
}

export async function cancelOrder(orderId) {
  const { data } = await api.post(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
  );
  return data;
}
