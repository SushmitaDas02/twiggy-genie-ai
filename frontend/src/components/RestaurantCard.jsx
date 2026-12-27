import { ArrowUpRight, Clock3, MapPin, Star } from "lucide-react";
import { Link } from "react-router-dom";

import { FoodArtwork } from "./FoodArtwork";
import { priceBandLabel } from "../utils/format";

export function RestaurantCard({ restaurant }) {
  return (
    <article className="restaurant-card group">
      <Link
        aria-label={`View ${restaurant.name} menu`}
        className="block"
        to={`/restaurants/${encodeURIComponent(restaurant.id)}`}
      >
        <div className="relative">
          <FoodArtwork name={restaurant.name} />
          <span className={`open-pill ${restaurant.accepting_orders ? "open-pill-live" : "open-pill-closed"}`}>
            <span className="status-dot" />
            {restaurant.accepting_orders ? "Accepting orders" : "Not accepting orders"}
          </span>
          <span className="art-arrow"><ArrowUpRight aria-hidden="true" size={17} /></span>
        </div>
        <div className="p-4 pb-5">
          <div className="flex items-start justify-between gap-3">
            <h3 className="line-clamp-1 text-[1.05rem] font-bold tracking-tight text-ink">
              {restaurant.name}
            </h3>
            <span className="rating-badge">
              <Star aria-hidden="true" className="fill-current" size={13} />
              {Number(restaurant.rating).toFixed(1)}
            </span>
          </div>
          <p className="mt-1.5 line-clamp-1 text-sm text-muted">{restaurant.cuisine}</p>
          <div className="mt-4 flex items-center justify-between border-t border-stone-100 pt-3 text-xs text-muted">
            <span className="inline-flex items-center gap-1">
              <MapPin aria-hidden="true" size={13} />
              {restaurant.city}
            </span>
            <span>{priceBandLabel(restaurant.price_band)}</span>
            {restaurant.eta_minutes != null && (
              <span className="inline-flex items-center gap-1">
                <Clock3 aria-hidden="true" size={13} /> {restaurant.eta_minutes} min
              </span>
            )}
          </div>
        </div>
      </Link>
    </article>
  );
}
