import { api } from "./api";

export async function previewOrder(address, maxTotal) {
  const { data } = await api.post("/api/orders/preview", {
    address,
    max_total: maxTotal,
  });
  return data;
}

export async function confirmCheckout(confirmationId, approvalType) {
  const { data } = await api.post("/api/orders/confirm", {
    confirmation_id: confirmationId,
    approval_type: approvalType,
    confirmed: true,
  });
  return data;
}

export async function placeOrder(confirmationId, address) {
  const { data } = await api.post("/api/orders", {
    confirmation_id: confirmationId,
    confirmed: true,
    address,
  });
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
