import { useEffect, useRef, useState } from "react";
import { ArrowRight, Minus, Plus, ShoppingBag, Trash2 } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";

import { ErrorState, EmptyState } from "../components/Feedback";
import { OrderPreviewCard } from "../components/OrderPreviewCard";
import { useAuth } from "../contexts/AuthContext";
import { useCart } from "../contexts/CartContext";
import { useToast } from "../contexts/ToastContext";
import { getApiErrorMessage } from "../services/api";
import {
  acknowledgeHighValue,
  placeOrder,
  previewOrder,
} from "../services/orderService";
import { formatMoney } from "../utils/format";

export function CartPage() {
  const { user } = useAuth();
  const { cart, loading, error: cartError, refreshCart, changeQuantity, removeItem, emptyCart } = useCart();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const [address, setAddress] = useState("");
  const [preview, setPreview] = useState(null);
  const [workingDish, setWorkingDish] = useState("");
  const [working, setWorking] = useState(false);
  const [pageError, setPageError] = useState("");
  const [highValueAcknowledged, setHighValueAcknowledged] = useState(false);
  const placingRef = useRef(false);
  const restaurantName =
    preview?.restaurant_name
    || cart.restaurant_name
    || (cart.restaurant_id ? `Restaurant ${cart.restaurant_id}` : "Your restaurant");

  useEffect(() => {
    if (user?.address) setAddress(user.address);
  }, [user?.address]);

  async function mutateItem(action, item) {
    setWorkingDish(item.dish_id);
    setPageError("");
    setPreview(null);
    setHighValueAcknowledged(false);
    try {
      if (action === "remove") {
        await removeItem(item.id);
        showToast(`${item.dish_name} removed from your cart.`);
      } else {
        await changeQuantity(item.id, item.quantity + action);
      }
    } catch (requestError) {
      setPageError(getApiErrorMessage(requestError, "Your cart could not be updated."));
    } finally {
      setWorkingDish("");
    }
  }

  async function clearAll() {
    setWorking(true);
    setPageError("");
    setPreview(null);
    setHighValueAcknowledged(false);
    try {
      await emptyCart();
      showToast("Your cart is clear.");
    } catch (requestError) {
      setPageError(getApiErrorMessage(requestError, "Your cart could not be cleared."));
    } finally {
      setWorking(false);
    }
  }

  async function reviewCheckout(event) {
    event.preventDefault();
    setWorking(true);
    setPageError("");
    setPreview(null);
    setHighValueAcknowledged(false);
    try {
      const result = await previewOrder({ delivery_address: address.trim() });
      setPreview(result);
    } catch (requestError) {
      setPageError(getApiErrorMessage(requestError, "We couldn’t prepare a checkout preview."));
    } finally {
      setWorking(false);
    }
  }

  async function acknowledgeWarning() {
    if (!preview?.confirmation_id || working) return;
    setWorking(true);
    setPageError("");
    try {
      const result = await acknowledgeHighValue({
        confirmation_id: preview.confirmation_id,
        acknowledged: true,
      });
      if (!result.acknowledged) {
        throw new Error("The high-value warning acknowledgment was not recorded.");
      }
      setHighValueAcknowledged(true);
      showToast("High-value warning acknowledged.");
    } catch (requestError) {
      setPageError(getApiErrorMessage(
        requestError,
        "The high-value warning could not be acknowledged.",
      ));
    } finally {
      setWorking(false);
    }
  }

  async function confirmOrder() {
    if (placingRef.current || !preview) return;
    if (
      preview.requires_high_value_confirmation
      && !highValueAcknowledged
    ) {
      setPageError("Acknowledge the high-value warning before placing this order.");
      return;
    }
    placingRef.current = true;
    setWorking(true);
    setPageError("");
    try {
      const order = await placeOrder({
        confirmation_id: preview.confirmation_id,
        confirmed: true,
      });
      setPreview(null);
      setHighValueAcknowledged(false);
      showToast("Your order has been placed.");
      navigate(`/orders/${encodeURIComponent(order.id)}`, { state: { placed: true } });
      void refreshCart().catch(() => {
        showToast("Your order was placed, but the cart could not refresh.", "error");
      });
    } catch (requestError) {
      setPageError(getApiErrorMessage(requestError, "Your order could not be placed. Please review your cart."));
    } finally {
      placingRef.current = false;
      setWorking(false);
    }
  }

  if (loading && !cart.items.length) {
    return <div className="page-wrap py-20 text-center"><span className="spinner" /> <span className="sr-only">Loading cart</span></div>;
  }

  return (
    <div className="page-wrap page-content">
      <div className="page-title-row">
        <div>
          <p className="eyebrow">Your picks</p>
          <h1>Your cart</h1>
        </div>
        {cart.items.length > 0 && (
          <button className="text-button text-red-600" disabled={working} onClick={clearAll} type="button">
            <Trash2 size={15} /> Clear cart
          </button>
        )}
      </div>
      {(cartError || pageError) && (
        <ErrorState
          compact
          message={pageError || cartError}
          onRetry={pageError ? () => setPageError("") : refreshCart}
        />
      )}
      {!cart.items.length ? (
        <EmptyState
          action="Explore restaurants"
          description="Once something catches your eye, it’ll be waiting here."
          title="Your cart is taking a breather"
        />
      ) : (
        <div className="cart-layout">
          <section aria-label="Cart items" className="cart-items-panel">
            <div className="space-y-6">
              <section aria-label={`${restaurantName} items`}>
                <div className="cart-restaurant-line">
                  <span className="cart-store-icon"><ShoppingBag size={17} /></span>
                  <div className="flex-1">
                    <p className="text-xs text-muted">From</p>
                    <p className="font-semibold text-ink">{restaurantName}</p>
                  </div>
                  <strong className="text-sm text-ink">{formatMoney(cart.subtotal)}</strong>
                </div>
                <div className="divide-y divide-stone-100">
                  {cart.items.map((item) => (
                    <article className="cart-row" key={item.id}>
                      <div className="dish-mark cart-dish-mark"><ShoppingBag size={17} /></div>
                      <div className="min-w-0 flex-1">
                        <h2 className="font-semibold text-ink">{item.dish_name}</h2>
                        <p className="mt-1 text-sm text-muted">{formatMoney(item.unit_price)} each</p>
                        <button className="text-button mt-3 text-xs text-muted hover:text-red-600" disabled={workingDish === item.dish_id} onClick={() => mutateItem("remove", item)} type="button">
                          <Trash2 size={13} /> Remove
                        </button>
                      </div>
                      <div className="cart-row-end">
                        <div aria-label={`Quantity ${item.quantity}`} className="quantity-control">
                          <button
                            aria-label={`Decrease ${item.dish_name} quantity`}
                            disabled={workingDish === item.dish_id || item.quantity <= 1}
                            onClick={() => mutateItem(-1, item)}
                            type="button"
                          ><Minus size={13} /></button>
                          <span>{item.quantity}</span>
                          <button
                            aria-label={`Increase ${item.dish_name} quantity`}
                            disabled={workingDish === item.dish_id || item.quantity >= 100}
                            onClick={() => mutateItem(1, item)}
                            type="button"
                          ><Plus size={13} /></button>
                        </div>
                        <strong className="mt-3 text-sm text-ink">{formatMoney(item.subtotal)}</strong>
                      </div>
                    </article>
                  ))}
                </div>
              </section>
            </div>
            <Link className="back-link mt-5" to="/"><ArrowRight className="rotate-180" size={15} /> Add something else</Link>
          </section>

          <aside className="checkout-panel">
            <p className="eyebrow">The final details</p>
            <h2 className="mt-1 text-xl font-bold text-ink">Checkout</h2>
            <form className="mt-5" onSubmit={reviewCheckout}>
              <label className="form-field" htmlFor="delivery-address">
                <span>Delivery address</span>
                <textarea
                  autoComplete="street-address"
                  id="delivery-address"
                  maxLength={500}
                  onChange={(event) => {
                    setAddress(event.target.value);
                    setPreview(null);
                  }}
                  required
                  rows={3}
                  value={address}
                />
              </label>
              <div className="mt-5 flex justify-between border-t border-stone-100 pt-4 text-sm">
                <span className="text-muted">Cart subtotal</span>
                <strong className="text-ink">{formatMoney(cart.subtotal)}</strong>
              </div>
              <p className="mt-2 text-xs leading-5 text-muted">
                The preview below uses the backend’s current prices, delivery fee, and totals.
              </p>
              <button className="button-primary mt-5 w-full" disabled={working || !address.trim()} type="submit">
                {working ? "Preparing preview…" : "Review order"} <ArrowRight size={16} />
              </button>
            </form>
            {preview && (
              <div className="mt-5">
                <OrderPreviewCard
                  confirming={working}
                  highValueAcknowledged={highValueAcknowledged}
                  onAcknowledge={acknowledgeWarning}
                  onConfirm={confirmOrder}
                  preview={preview}
                />
              </div>
            )}
            <p className="mt-4 text-center text-xs text-muted">
              You’ll see the full total before you place your order.
            </p>
          </aside>
        </div>
      )}
    </div>
  );
}
