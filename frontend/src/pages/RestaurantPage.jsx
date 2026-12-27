import { useEffect, useState } from "react";
import { ArrowLeft, Clock3, MapPin, Star } from "lucide-react";
import { Link, useNavigate, useParams } from "react-router-dom";

import { DishCard } from "../components/DishCard";
import { EmptyState, ErrorState } from "../components/Feedback";
import { FoodArtwork } from "../components/FoodArtwork";
import { InlineLoader } from "../components/LoadingSkeleton";
import { useAuth } from "../contexts/AuthContext";
import { useCart } from "../contexts/CartContext";
import { useToast } from "../contexts/ToastContext";
import { getApiErrorMessage } from "../services/api";
import { getMenu, getRestaurant } from "../services/restaurantService";

const DIET_FILTERS = [
  { value: "", label: "Everything" },
  { value: "veg", label: "Vegetarian" },
  { value: "jain", label: "Jain" },
  { value: "eggetarian", label: "Eggetarian" },
  { value: "nonveg", label: "Non-veg" },
];

export function RestaurantPage() {
  const { restaurantId } = useParams();
  const navigate = useNavigate();
  const { isAuthenticated } = useAuth();
  const { addItem } = useCart();
  const { showToast } = useToast();
  const [restaurant, setRestaurant] = useState(null);
  const [dishes, setDishes] = useState([]);
  const [filter, setFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [addingDish, setAddingDish] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError("");
    Promise.all([
      getRestaurant(restaurantId, controller.signal),
      getMenu(restaurantId, {}, controller.signal),
    ])
      .then(([restaurantData, menu]) => {
        setRestaurant(restaurantData);
        setDishes(menu.items);
      })
      .catch((requestError) => {
        if (requestError.name === "CanceledError" || requestError.name === "AbortError") return;
        setError(getApiErrorMessage(requestError, "We couldn’t load this restaurant."));
      })
      .finally(() => {
        if (!controller.signal.aborted) setLoading(false);
      });
    return () => controller.abort();
  }, [restaurantId]);

  async function handleAdd(dish) {
    if (!isAuthenticated) {
      navigate("/login", { state: { from: { pathname: `/restaurants/${restaurantId}` } } });
      return;
    }
    setAddingDish(dish.id);
    try {
      await addItem(dish.id, 1);
      showToast(`${dish.name} added to your cart.`);
    } catch (requestError) {
      showToast(getApiErrorMessage(requestError, "That item couldn’t be added."), "error");
    } finally {
      setAddingDish("");
    }
  }

  const visibleDishes = filter
    ? dishes.filter((dish) => {
      if (filter === "jain") return dish.jain_friendly;
      if (filter === "eggetarian") return ["veg", "egg"].includes(dish.veg_type);
      return dish.veg_type === filter;
    })
    : dishes;

  if (loading) {
    return <div className="page-wrap py-24 text-center"><InlineLoader label="Opening the menu" /></div>;
  }
  if (error || !restaurant) {
    return (
      <div className="page-wrap py-16">
        <Link className="back-link" to="/"><ArrowLeft size={15} /> All restaurants</Link>
        <ErrorState message={error || "Restaurant not found."} />
      </div>
    );
  }

  return (
    <div className="page-wrap page-content">
      <Link className="back-link" to="/"><ArrowLeft size={15} /> All restaurants</Link>
      <section className="restaurant-hero">
        <FoodArtwork name={restaurant.name} />
        <div className="restaurant-hero-copy">
          <div className="flex flex-wrap items-center gap-2">
            <span className={`open-pill ${restaurant.is_open ? "open-pill-live" : "open-pill-closed"}`}>
              <span className="status-dot" /> {restaurant.is_open ? "Open now" : "Closed"}
            </span>
            <span className={`open-pill ${restaurant.accepting_orders ? "open-pill-live" : "open-pill-closed"}`}>
              {restaurant.accepting_orders ? "Accepting orders" : "Not accepting orders"}
            </span>
            <span className="rating-badge"><Star className="fill-current" size={13} /> {Number(restaurant.rating).toFixed(1)}</span>
          </div>
          <h1>{restaurant.name}</h1>
          <p className="restaurant-description">{restaurant.description || "Restaurant information is not available."}</p>
          <div className="restaurant-meta">
            <span><MapPin size={15} /> {restaurant.city}</span>
            <span>{restaurant.cuisine}</span>
            <span><Clock3 size={15} /> {restaurant.open_hours}</span>
            {restaurant.eta_minutes != null && <span><Clock3 size={15} /> {restaurant.eta_minutes} min ETA</span>}
          </div>
        </div>
      </section>

      <section className="menu-section">
        <div className="section-heading menu-heading">
          <div>
            <p className="eyebrow">From the kitchen</p>
            <h2>Menu</h2>
          </div>
          <div aria-label="Filter menu by food type" className="segmented-control">
            {DIET_FILTERS.map((item) => (
              <button
                aria-pressed={filter === item.value}
                className={filter === item.value ? "segment-active" : ""}
                key={item.value}
                onClick={() => setFilter(item.value)}
                type="button"
              >
                {item.label}
              </button>
            ))}
          </div>
        </div>
        {!restaurant.accepting_orders && (
          <div className="notice-banner">
            This restaurant is not accepting orders right now. You can browse the menu, but items cannot be added.
          </div>
        )}
        {visibleDishes.length ? (
          <div className="dish-list">
            {visibleDishes.map((dish) => (
              <DishCard
                adding={addingDish === dish.id}
                dish={dish}
                key={dish.id}
                onAdd={handleAdd}
                acceptingOrders={restaurant.accepting_orders}
              />
            ))}
          </div>
        ) : (
          <EmptyState
            description="There aren’t any dishes in this menu filter."
            title="Nothing on this part of the menu"
          />
        )}
      </section>
    </div>
  );
}
