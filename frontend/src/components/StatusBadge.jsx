const STATUS_LABELS = {
  PLACED: "Placed",
  ACCEPTED: "Accepted",
  PREPARING: "Preparing",
  OUT_FOR_DELIVERY: "On the way",
  DELIVERED: "Delivered",
  CANCELLED: "Cancelled",
};

export function StatusBadge({ status }) {
  const tone = status === "DELIVERED"
    ? "status-green"
    : status === "CANCELLED"
      ? "status-gray"
      : status === "OUT_FOR_DELIVERY"
        ? "status-orange"
        : "status-neutral";
  return (
    <span className={`status-badge ${tone}`}>
      <span className="status-dot" />
      {STATUS_LABELS[status] || status}
    </span>
  );
}

export const ORDER_STEPS = [
  { key: "PLACED", title: "Order placed", description: "We received your order." },
  { key: "ACCEPTED", title: "Restaurant accepted", description: "The kitchen is getting ready." },
  { key: "PREPARING", title: "Preparing", description: "Fresh food is on its way to being ready." },
  { key: "OUT_FOR_DELIVERY", title: "Out for delivery", description: "Your order is on the way." },
  { key: "DELIVERED", title: "Delivered", description: "Enjoy your meal." },
];
