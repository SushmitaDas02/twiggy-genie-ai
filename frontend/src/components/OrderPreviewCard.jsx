import { MapPin, ShieldCheck } from "lucide-react";

import { formatMoney } from "../utils/format";

export function OrderPreviewCard({
  preview,
  onConfirm,
  onAcknowledge,
  highValueAcknowledged = false,
  confirming = false,
}) {
  if (!preview) return null;
  const requiresHighValueAcknowledgment =
    preview.requires_high_value_confirmation === true;
  return (
    <section aria-label="Order preview" className="preview-card">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="eyebrow">Your checkout preview</p>
          <h3 className="mt-1 text-lg font-bold text-ink">
            {preview.restaurant_name
              || preview.restaurant?.name
              || `Restaurant ${preview.restaurant_id || preview.restaurant?.id || ""}`}
          </h3>
        </div>
        <span className="rounded-full bg-emerald-50 p-2 text-emerald-700">
          <ShieldCheck aria-hidden="true" size={19} />
        </span>
      </div>
      <div className="mt-4 space-y-4">
        <div className="mt-2 space-y-2">
          {(preview.items || []).map((item) => (
            <div className="flex justify-between gap-3 text-sm" key={item.dish_id}>
              <span className="text-ink">{item.quantity} × {item.dish_name}</span>
              <span className="font-medium text-ink">{formatMoney(item.subtotal)}</span>
            </div>
          ))}
        </div>
      </div>
      <div className="mt-4 space-y-2 border-t border-orange-100 pt-3 text-sm">
        <div className="flex justify-between text-muted">
          <span>Items</span><span>{formatMoney(preview.item_subtotal)}</span>
        </div>
        <div className="flex justify-between text-muted">
          <span>Delivery</span><span>{formatMoney(preview.delivery_fee)}</span>
        </div>
        <div className="flex justify-between border-t border-orange-100 pt-3 text-base font-bold text-ink">
          <span>Total</span><span>{formatMoney(preview.final_total)}</span>
        </div>
        {requiresHighValueAcknowledgment && (
          <div className="mt-3 space-y-2 rounded-lg bg-orange-50 p-3 text-xs leading-5 text-orange-900">
            <p>{preview.high_value_warning || "This total requires separate acknowledgment before order placement."}</p>
            {highValueAcknowledged ? (
              <p className="font-semibold">High-value warning acknowledged.</p>
            ) : onAcknowledge ? (
              <button
                className="button-secondary w-full"
                disabled={confirming}
                onClick={onAcknowledge}
                type="button"
              >
                Acknowledge high-value warning
              </button>
            ) : null}
          </div>
        )}
      </div>
      <p className="mt-3 flex items-start gap-2 text-xs leading-5 text-muted">
        <MapPin aria-hidden="true" className="mt-0.5 shrink-0" size={14} />
        Delivering to {preview.delivery_address}
      </p>
      {onConfirm && (
        <button
          className="button-primary mt-4 w-full"
          disabled={
            confirming
            || (
              requiresHighValueAcknowledgment
              && !highValueAcknowledged
            )
          }
          onClick={onConfirm}
          type="button"
        >
          {confirming
            ? "Confirming…"
            : requiresHighValueAcknowledgment
              ? "Confirm high-value order"
              : "Confirm this order"}
        </button>
      )}
      <p className="mt-2 text-center text-[11px] text-muted">
        Nothing is placed until you choose to confirm.
      </p>
    </section>
  );
}
