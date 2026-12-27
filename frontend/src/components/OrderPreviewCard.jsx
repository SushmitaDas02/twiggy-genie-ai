import { MapPin, ShieldCheck } from "lucide-react";

import { formatMoney } from "../utils/format";

export function OrderPreviewCard({ preview, onConfirm, confirming = false }) {
  if (!preview) return null;
  const groups = preview.restaurant_groups?.length
    ? preview.restaurant_groups
    : [{
        restaurant_id: preview.restaurant_id || "restaurant",
        restaurant_name: preview.restaurant_name,
        items: preview.items || [],
        subtotal: preview.item_subtotal,
      }];
  const overProfileBudget = preview.within_budget === false;
  const overRequestedCap = preview.within_requested_cap === false;
  return (
    <section aria-label="Order preview" className="preview-card">
      <div className="flex items-start justify-between gap-3">
        <div>
          <p className="eyebrow">Your checkout preview</p>
          <h3 className="mt-1 text-lg font-bold text-ink">
            {groups.length > 1 ? "Combined order" : groups[0].restaurant_name}
          </h3>
        </div>
        <span className="rounded-full bg-emerald-50 p-2 text-emerald-700">
          <ShieldCheck aria-hidden="true" size={19} />
        </span>
      </div>
      <div className="mt-4 space-y-4">
        {groups.map((group) => (
          <div key={group.restaurant_id}>
            <div className="flex justify-between gap-3 border-b border-orange-100 pb-2">
              <span className="text-sm font-semibold text-ink">{group.restaurant_name}</span>
              <span className="text-sm font-semibold text-ink">{formatMoney(group.subtotal)}</span>
            </div>
            <div className="mt-2 space-y-2">
              {(group.items || []).map((item) => (
                <div className="flex justify-between gap-3 text-sm" key={item.dish_id}>
                  <span className="text-ink">{item.quantity} × {item.name}</span>
                  <span className="font-medium text-ink">{formatMoney(item.subtotal)}</span>
                </div>
              ))}
            </div>
          </div>
        ))}
      </div>
      <div className="mt-4 space-y-2 border-t border-orange-100 pt-3 text-sm">
        <div className="flex justify-between text-muted">
          <span>Items</span><span>{formatMoney(preview.item_subtotal)}</span>
        </div>
        <div className="flex justify-between text-muted">
          <span>Delivery</span><span>{formatMoney(preview.delivery_fee)}</span>
        </div>
        {(preview.taxes || 0) > 0 && (
          <div className="flex justify-between text-muted">
            <span>Taxes</span><span>{formatMoney(preview.taxes)}</span>
          </div>
        )}
        <div className="flex justify-between border-t border-orange-100 pt-3 text-base font-bold text-ink">
          <span>Total</span><span>{formatMoney(preview.final_total)}</span>
        </div>
        {overProfileBudget && (
          <p className="mt-3 rounded-lg bg-amber-50 p-3 text-xs leading-5 text-amber-900">
            This total is {formatMoney(preview.budget_delta)} over your profile
            budget of {formatMoney(preview.profile_budget)}. Your profile budget
            is a soft guide.
          </p>
        )}
        {overRequestedCap && (
          <p role="alert" className="mt-3 rounded-lg bg-red-50 p-3 text-xs leading-5 text-red-800">
            This order exceeds your requested maximum of{" "}
            {formatMoney(preview.requested_max_total)}. Adjust the cart before
            continuing.
          </p>
        )}
        {preview.requires_high_value_approval && (
          <p className="mt-3 rounded-lg bg-orange-50 p-3 text-xs leading-5 text-orange-900">
            Orders above ₹2,000 require a separate second approval.
          </p>
        )}
      </div>
      <p className="mt-3 flex items-start gap-2 text-xs leading-5 text-muted">
        <MapPin aria-hidden="true" className="mt-0.5 shrink-0" size={14} />
        Delivering to {preview.delivery_address}
      </p>
      {onConfirm && (
        <button
          className="button-primary mt-4 w-full"
          disabled={confirming || overRequestedCap}
          onClick={onConfirm}
          type="button"
        >
          {confirming
            ? "Confirming…"
            : overRequestedCap
              ? "Adjust cart to meet the cap"
              : preview.requires_high_value_approval && preview.standard_confirmed
                ? "Confirm high-value order"
                : preview.requires_high_value_approval
                  ? "Continue to high-value approval"
                  : "Confirm this order"}
        </button>
      )}
      <p className="mt-2 text-center text-[11px] text-muted">
        Nothing is placed until you choose to confirm.
      </p>
    </section>
  );
}
