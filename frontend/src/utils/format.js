export function formatMoney(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return "—";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(amount);
}

export function priceBandLabel(value) {
  const band = Number(value);
  return Number.isInteger(band) && band > 0
    ? "₹".repeat(Math.min(band, 4))
    : "Price varies";
}

export function formatDate(
  value,
  timeZone = Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Kolkata",
) {
  if (!value) return "Date unavailable";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Date unavailable";
  try {
    return new Intl.DateTimeFormat("en-IN", {
      day: "numeric",
      month: "short",
      year: "numeric",
      hour: "numeric",
      minute: "2-digit",
      hour12: true,
      timeZone,
    }).format(date);
  } catch (error) {
    if (error instanceof RangeError) return "Date unavailable";
    throw error;
  }
}
