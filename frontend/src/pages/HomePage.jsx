import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowRight, Bot, ChevronDown, Search, Sparkles } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";

import { ErrorState, EmptyState } from "../components/Feedback";
import { LoadingSkeleton } from "../components/LoadingSkeleton";
import { RestaurantCard } from "../components/RestaurantCard";
import { useAuth } from "../contexts/AuthContext";
import { getUsualOrder } from "../services/orderService";
import { listRestaurants } from "../services/restaurantService";
import { SUPPORTED_CITIES } from "../utils/cities";

const PAGE_SIZE = 20;
const CITY_SEARCH_DELAY_MS = 300;

function currentMealPeriod() {
  const hour = Number(new Intl.DateTimeFormat("en-IN", {
    hour: "2-digit",
    hourCycle: "h23",
    timeZone: "Asia/Kolkata",
  }).format(new Date()));
  if (hour >= 5 && hour < 11) return "breakfast";
  if (hour >= 11 && hour < 16) return "lunch";
  if (hour >= 16 && hour < 19) return "evening snacks";
  if (hour >= 19 && hour < 23) return "dinner";
  return "late-night";
}

export function HomePage() {
  const { user, isAuthenticated } = useAuth();
  const navigate = useNavigate();
  const [searchText, setSearchText] = useState("");
  const [filters, setFilters] = useState({
    search: "",
    city: "",
    cuisine: "",
    min_rating: "",
    vegetarian: false,
    price_band: "",
  });
  const [debouncedCity, setDebouncedCity] = useState("");
  const [cityQueryRevision, setCityQueryRevision] = useState(0);
  const [page, setPage] = useState(1);
  const [retryKey, setRetryKey] = useState(0);
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [usual, setUsual] = useState(null);
  const [usualLoading, setUsualLoading] = useState(false);
  const [usualError, setUsualError] = useState("");
  const [cityScope, setCityScope] = useState("home");
  const [otherCity, setOtherCity] = useState("");
  const requestVersion = useRef(0);
  const cityWasEdited = useRef(false);
  const mealPeriod = useMemo(currentMealPeriod, []);
  const mealSuggestions = useMemo(() => ({
    breakfast: ["Idli", "Dosa", "Poha"],
    lunch: ["Thali", "Rice bowls", "Paneer curry"],
    "evening snacks": ["Chaat", "Sandwiches", "Samosa"],
    dinner: ["Biryani", "North Indian", "Noodles"],
    "late-night": ["Biryani", "Comfort food", "Dosa"],
  })[mealPeriod], [mealPeriod]);
  const otherCities = useMemo(
    () => SUPPORTED_CITIES.filter(
      (city) => city.toLowerCase() !== user?.city?.trim().toLowerCase(),
    ),
    [user?.city],
  );
  const selectedOtherCity = otherCities.includes(otherCity)
    ? otherCity
    : otherCities[0] || "";
  const restaurantCity = isAuthenticated && user?.city
    ? cityScope === "home" ? user.city : selectedOtherCity
    : debouncedCity.trim() || undefined;

  useEffect(() => {
    const timeout = window.setTimeout(
      () => {
        setDebouncedCity(filters.city);
        if (cityWasEdited.current) {
          cityWasEdited.current = false;
          setCityQueryRevision((current) => current + 1);
        }
      },
      CITY_SEARCH_DELAY_MS,
    );
    return () => window.clearTimeout(timeout);
  }, [filters.city]);

  const params = useMemo(() => {
    const price = Number(filters.price_band);
    return {
      search: filters.search || undefined,
      city: restaurantCity || undefined,
      cuisine: filters.cuisine || undefined,
      rating: filters.min_rating || undefined,
      vegetarian: filters.vegetarian ? true : undefined,
      min_price: price || undefined,
      max_price: price || undefined,
      page,
      page_size: PAGE_SIZE,
    };
  }, [
    filters.search,
    restaurantCity,
    filters.cuisine,
    filters.min_rating,
    filters.vegetarian,
    filters.price_band,
    page,
  ]);

  useEffect(() => {
    if (cityWasEdited.current) return undefined;
    const controller = new AbortController();
    let active = true;
    const currentRequestVersion = requestVersion.current;
    setLoading(true);
    setError("");
    listRestaurants(params, controller.signal)
      .then((response) => {
        if (!active || currentRequestVersion !== requestVersion.current) return;
        setItems((current) => page === 1 ? response.items : [...current, ...response.items]);
        setTotal(response.total);
      })
      .catch((requestError) => {
        if (
          !active
          || currentRequestVersion !== requestVersion.current
          || requestError.name === "CanceledError"
          || requestError.name === "AbortError"
        ) return;
        setError(requestError?.response?.data?.detail || "Restaurants are unavailable right now.");
        if (page === 1) setItems([]);
      })
      .finally(() => {
        if (active && currentRequestVersion === requestVersion.current) {
          setLoading(false);
        }
      });
    return () => {
      active = false;
      controller.abort();
    };
  }, [params, page, retryKey, cityQueryRevision]);

  useEffect(() => {
    if (!isAuthenticated) {
      setUsual(null);
      setUsualLoading(false);
      setUsualError("");
      return undefined;
    }
    let active = true;
    setUsualLoading(true);
    setUsualError("");
    getUsualOrder()
      .then((result) => {
        if (active) setUsual(result?.has_history ? result : null);
      })
      .catch((requestError) => {
        if (active) {
          setUsual(null);
          setUsualError(requestError?.response?.data?.detail || "Your usual could not be loaded.");
        }
      })
      .finally(() => {
        if (active) setUsualLoading(false);
      });
    return () => {
      active = false;
    };
  }, [isAuthenticated, user?.id]);

  function applySearch(event) {
    event.preventDefault();
    const nextSearch = searchText.trim();
    if (nextSearch !== filters.search || page !== 1) {
      requestVersion.current += 1;
      setLoading(true);
    }
    setFilters((current) => ({ ...current, search: nextSearch }));
    setPage(1);
  }

  function updateFilter(key, value) {
    if (filters[key] === value) return;
    if (key === "city") cityWasEdited.current = true;
    requestVersion.current += 1;
    setLoading(true);
    setPage(1);
    setItems([]);
    setFilters((current) => ({ ...current, [key]: value }));
  }

  function clearFilters() {
    if (filters.city) cityWasEdited.current = true;
    requestVersion.current += 1;
    setLoading(true);
    setSearchText("");
    setItems([]);
    setPage(1);
    setCityScope("home");
    setOtherCity("");
    setFilters({
      search: "",
      city: "",
      cuisine: "",
      min_rating: "",
      vegetarian: false,
      price_band: "",
    });
  }

  function changeCityScope(scope) {
    if (cityScope === scope) return;
    requestVersion.current += 1;
    setLoading(true);
    setItems([]);
    setPage(1);
    setCityScope(scope);
  }

  function changeOtherCity(city) {
    if (selectedOtherCity === city) return;
    requestVersion.current += 1;
    setLoading(true);
    setItems([]);
    setPage(1);
    setOtherCity(city);
  }

  const hasFilters = Object.values(filters).some(Boolean)
    || Boolean(isAuthenticated && user?.city && cityScope === "other");

  return (
    <>
      <section className="hero-section">
        <div className="page-wrap hero-layout">
          <div className="hero-copy">
            <span className="hero-kicker"><Sparkles size={14} /> A little more delicious</span>
            <h1>Good food.<br /><span>Your kind of magic.</span></h1>
            <p>Find a table’s worth of flavor, or tell Genie exactly what you’re craving. Dinner starts here.</p>
            <form className="hero-search" onSubmit={applySearch}>
              <Search aria-hidden="true" className="text-muted" size={19} />
              <label className="sr-only" htmlFor="restaurant-search">Search restaurants</label>
              <input
                autoComplete="off"
                id="restaurant-search"
                onChange={(event) => setSearchText(event.target.value)}
                placeholder="Try a restaurant name"
                value={searchText}
              />
              <button aria-label="Search restaurants" className="hero-search-submit" type="submit">
                <ArrowRight size={18} />
              </button>
            </form>
            <div className="hero-meta">
              <span><span className="hero-live-dot" /> Menus from local restaurants</span>
              <span>Built around your cravings</span>
            </div>
          </div>
          <div aria-hidden="true" className="hero-art">
            <div className="hero-orbit hero-orbit-one" />
            <div className="hero-orbit hero-orbit-two" />
            <div className="hero-food-disc">
              <span className="hero-disc-center"><span className="hero-leaf">✦</span></span>
              <span className="hero-food-dot hero-dot-one" />
              <span className="hero-food-dot hero-dot-two" />
              <span className="hero-food-dot hero-dot-three" />
              <span className="hero-food-dot hero-dot-four" />
            </div>
            <div className="hero-sticker hero-sticker-top">fresh picks <Sparkles size={13} /></div>
            <div className="hero-sticker hero-sticker-bottom"><span>Good mood</span><strong>served daily</strong></div>
          </div>
          <Link className="hero-genie-link" to="/genie">
            <span className="genie-bubble"><Bot size={19} /></span>
            <span><strong>Not sure yet?</strong><small>Ask Genie to help you choose</small></span>
            <ArrowRight className="ml-auto" size={17} />
          </Link>
        </div>
      </section>

      <section aria-label="Meal suggestions" className="page-wrap flex flex-wrap gap-3 pt-5">
        {mealSuggestions.map((suggestion) => (
          <button
            className="button-secondary"
            key={suggestion}
            onClick={() => navigate("/genie", {
              state: { draft: `Suggest a profile-compatible ${suggestion.toLowerCase()} option for ${mealPeriod}.` },
            })}
            type="button"
          >
            {suggestion} for {mealPeriod}
          </button>
        ))}
        {isAuthenticated && (
          <button
            className="button-secondary"
            disabled={usualLoading || !usual}
            onClick={() => navigate("/genie", {
              state: { draft: `Help me order my usual, ${usual?.dish_name} from ${usual?.restaurant_name}.` },
            })}
            type="button"
          >
            {usualLoading
              ? "Finding your usual…"
              : usual
                ? `Your usual · ${usual.dish_name}`
                : usualError || "Your usual · No order history"}
          </button>
        )}
      </section>

      <section className="page-wrap section-space" id="restaurants">
        <div className="section-heading">
          <div>
            <p className="eyebrow">A good place to start</p>
            <h2>Restaurants for right now</h2>
            <p className="section-subtitle">A little inspiration from the menu near you.</p>
          </div>
          <span className="result-count">{loading && page === 1 ? "Finding places…" : `${total} ${total === 1 ? "place" : "places"}`}</span>
        </div>

        <form aria-label="Restaurant filters" className="filter-bar" onSubmit={applySearch}>
          {isAuthenticated && user?.city ? (
            <>
              <div className="filter-field">
                <span>Restaurant city</span>
                <div aria-label="Restaurant city scope" className="segmented-control">
                  <button
                    aria-pressed={cityScope === "home"}
                    className={cityScope === "home" ? "segment-active" : ""}
                    onClick={() => changeCityScope("home")}
                    type="button"
                  >
                    My city
                  </button>
                  <button
                    aria-pressed={cityScope === "other"}
                    className={cityScope === "other" ? "segment-active" : ""}
                    onClick={() => changeCityScope("other")}
                    type="button"
                  >
                    Other city
                  </button>
                </div>
                <small className="text-xs text-muted">
                  {cityScope === "home" ? user.city : "Browse another supported city"}
                </small>
              </div>
              {cityScope === "other" && (
                <label className="filter-field">
                  <span>Choose city</span>
                  <select
                    aria-label="Other city"
                    onChange={(event) => changeOtherCity(event.target.value)}
                    value={selectedOtherCity}
                  >
                    {otherCities.map((city) => <option key={city} value={city}>{city}</option>)}
                  </select>
                </label>
              )}
            </>
          ) : (
            <label className="filter-field">
              <span>City</span>
              <input
                onChange={(event) => updateFilter("city", event.target.value)}
                placeholder="Enter city"
                value={filters.city}
              />
            </label>
          )}
          <label className="filter-field">
            <span>Cuisine</span>
            <input
              onChange={(event) => updateFilter("cuisine", event.target.value)}
              placeholder="Any cuisine"
              value={filters.cuisine}
            />
          </label>
          <label className="filter-field filter-select">
            <span>Rating</span>
            <select
              aria-label="Minimum rating"
              onChange={(event) => updateFilter("min_rating", event.target.value)}
              value={filters.min_rating}
            >
              <option value="">Any rating</option>
              <option value="3">3.0+</option>
              <option value="4">4.0+</option>
              <option value="4.5">4.5+</option>
            </select>
            <ChevronDown aria-hidden="true" size={14} />
          </label>
          <label className="filter-field filter-select">
            <span>Price band</span>
            <select
              aria-label="Price band"
              onChange={(event) => updateFilter("price_band", event.target.value)}
              value={filters.price_band}
            >
              <option value="">Any price</option>
              <option value="1">₹</option>
              <option value="2">₹₹</option>
              <option value="3">₹₹₹</option>
              <option value="4">₹₹₹₹</option>
            </select>
            <ChevronDown aria-hidden="true" size={14} />
          </label>
          <label className="veg-toggle">
            <input
              checked={filters.vegetarian}
              onChange={(event) => updateFilter("vegetarian", event.target.checked)}
              type="checkbox"
            />
            <span className="toggle-track" />
            Vegetarian menu
          </label>
        </form>

        {error ? (
          <ErrorState message={error} onRetry={() => setRetryKey((current) => current + 1)} />
        ) : loading && page === 1 ? (
          <LoadingSkeleton cards={6} label="Loading restaurants" />
        ) : items.length === 0 ? (
          <EmptyState
            action={hasFilters ? "Clear filters" : undefined}
            description={hasFilters ? "Try a different city, cuisine, or filter." : "Check back soon as more restaurants join Twiggy."}
            onAction={hasFilters ? clearFilters : undefined}
            title={hasFilters ? "No restaurants match those filters" : "No restaurants to show yet"}
          />
        ) : (
          <>
            <div className="restaurant-grid">
              {items.map((restaurant) => (
                <RestaurantCard key={restaurant.id} restaurant={restaurant} />
              ))}
            </div>
            {items.length < total && (
              <div className="mt-9 flex justify-center">
                <button className="button-secondary" disabled={loading} onClick={() => setPage((current) => current + 1)} type="button">
                  {loading ? "Loading…" : "Show more places"} <ArrowDown size={16} />
                </button>
              </div>
            )}
          </>
        )}
      </section>
    </>
  );
}
