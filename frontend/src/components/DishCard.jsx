import { CircleCheck, Leaf, Plus, Star } from "lucide-react";

import { useAuth } from "../contexts/AuthContext";
import { getDietaryRestrictionMessage } from "../utils/dietary";
import { formatMoney } from "../utils/format";

const DIET_LABEL = {
  veg: "Vegetarian",
  egg: "Contains egg",
  nonveg: "Non-vegetarian",
};

export function DishCard({
  dish,
  onAdd,
  adding = false,
  acceptingOrders = true,
}) {
  const { isAuthenticated, user } = useAuth();
  const dietaryIssue = getDietaryRestrictionMessage(dish, user);
  const unavailable = !dish.is_available || Boolean(dietaryIssue) || !acceptingOrders;
  return (
    <article className="dish-card">
      <div className="dish-mark" aria-hidden="true">
        <Leaf size={18} />
      </div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <h3 className="font-semibold text-ink">{dish.name}</h3>
          {dish.jain_friendly && <span className="mini-tag">Jain-friendly</span>}
        </div>
        <p className="mt-1.5 text-xs text-muted">
          {DIET_LABEL[dish.veg_type] || dish.veg_type}
          <span className="mx-1.5 text-stone-300">·</span>
          Spice {dish.spice_level}/5
          {dish.prep_minutes ? <><span className="mx-1.5 text-stone-300">·</span>{dish.prep_minutes} min prep</> : null}
        </p>
        {dish.description ? (
          <p className="mt-2 text-sm leading-5 text-muted">{dish.description}</p>
        ) : (
          <p className="mt-2 text-xs text-muted">Description not provided in the menu data.</p>
        )}
        {dish.allergens?.length > 0 && (
          <p className="mt-2 text-xs text-amber-800">
            Allergens listed: {dish.allergens.join(", ")}
          </p>
        )}
        <div className="mt-3 flex items-center gap-3">
          <span className="font-bold text-ink">{formatMoney(dish.price)}</span>
          {dish.rating != null && (
            <span className="inline-flex items-center gap-1 text-xs text-muted">
              <Star className="fill-amber-400 text-amber-400" size={12} />
              {Number(dish.rating).toFixed(1)}
            </span>
          )}
          {dietaryIssue ? (
            <span className="ml-auto text-[11px] font-medium text-red-600">
              {dietaryIssue}
            </span>
          ) : dish.is_available ? (
            <span className="ml-auto inline-flex items-center gap-1 text-[11px] font-medium text-emerald-700">
              <CircleCheck size={13} /> Available
            </span>
          ) : (
            <span className="ml-auto text-[11px] font-medium text-muted">Unavailable</span>
          )}
          {!acceptingOrders && (
            <span className="ml-auto text-[11px] font-medium text-muted">
              Restaurant not accepting orders
            </span>
          )}
        </div>
      </div>
      <button
        aria-label={`${isAuthenticated ? "Add" : "Sign in to add"} ${dish.name} to cart`}
        className="add-dish-button"
        disabled={unavailable || adding}
        onClick={() => onAdd(dish)}
        type="button"
      >
        {adding ? <span className="spinner spinner-small" /> : <Plus aria-hidden="true" size={19} />}
      </button>
    </article>
  );
}
