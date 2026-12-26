import { useCallback, useEffect, useRef, useState } from "react";
import { ArrowRight, Check, PackageCheck, RefreshCw } from "lucide-react";
import { Link, useParams } from "react-router-dom";

import { EmptyState, ErrorState } from "../components/Feedback";
import { InlineLoader } from "../components/LoadingSkeleton";
import { StatusBadge } from "../components/StatusBadge";
import { useToast } from "../contexts/ToastContext";
import { getApiErrorMessage } from "../services/api";
import { cancelOrder, getOrder, listOrders, trackOrder } from "../services/orderService";
import { formatDate, formatMoney } from "../utils/format";

function getRestaurantGroups(order) {
  if (order.restaurant_groups?.length) return order.restaurant_groups;
  return [{
    restaurant_id: order.restaurant_id || "restaurant",
    restaurant_name: order.restaurant_name,
    items: order.items || [],
    subtotal: order.item_subtotal,
  }];
}

export function OrdersPage() {
  const { showToast } = useToast();
  const refreshInFlight = useRef(false);
  const [orders, setOrders] = useState([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState("");

  const loadOrders = useCallback(async (quiet = false) => {
    if (quiet) setRefreshing(true);
    else setLoading(true);
    setError("");
    try {
      const result = await listOrders();
      setOrders(result.items);
    } catch (requestError) {
      const message = getApiErrorMessage(requestError, "Your orders couldn’t be loaded.");
      setError(message);
      if (quiet) showToast(message, "error");
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, [showToast]);

  const refreshOrders = useCallback(async (quiet = true) => {
    if (refreshInFlight.current) return;
    refreshInFlight.current = true;
    try {
      await loadOrders(quiet);
    } finally {
      refreshInFlight.current = false;
    }
  }, [loadOrders]);

  useEffect(() => {
    loadOrders();
  }, [loadOrders]);

  return (
    <div className="page-wrap page-content">
      <div className="page-title-row">
        <div>
          <p className="eyebrow">Good things in progress</p>
          <h1>Your orders</h1>
          <p className="section-subtitle">A clear view of what you’ve ordered.</p>
        </div>
        <button className="button-secondary" disabled={refreshing} onClick={() => refreshOrders(true)} type="button">
          <RefreshCw className={refreshing ? "animate-spin" : ""} size={15} /> Refresh
        </button>
      </div>
      {error && <ErrorState message={error} onRetry={() => refreshOrders(false)} />}
      {loading ? (
        <div className="py-16 text-center"><InlineLoader label="Loading your orders" /></div>
      ) : !orders.length && !error ? (
        <EmptyState
          action="Find something delicious"
          description="Once you place an order, its details and status will appear here."
          title="No orders just yet"
        />
      ) : (
        <div className="order-list">
          {orders.map((order) => {
            const groups = getRestaurantGroups(order);
            const restaurantNames = groups.map((group) => group.restaurant_name);
            return (
              <article className="order-card" key={order.id}>
                <span className="order-card-icon"><PackageCheck aria-hidden="true" size={20} /></span>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <h2 className="truncate font-bold text-ink">
                      {groups.length > 1 ? "Combined order" : restaurantNames[0]}
                    </h2>
                    <StatusBadge status={order.status} />
                  </div>
                  {groups.length > 1 && (
                    <p className="mt-1 text-xs text-muted">From {restaurantNames.join(", ")}</p>
                  )}
                  <p className="mt-1 text-xs text-muted">Placed {formatDate(order.created_at)} · {order.items.length} {order.items.length === 1 ? "item" : "items"}</p>
                  <p className="mt-2 line-clamp-1 text-sm text-muted">
                    {order.items.map((item) => `${item.quantity} × ${item.name}`).join(", ")}
                  </p>
                </div>
                <div className="order-card-end">
                  <strong className="text-sm text-ink">{formatMoney(order.final_total)}</strong>
                  <Link className="link-button mt-2" to={`/orders/${encodeURIComponent(order.id)}`}>
                    Order details <ArrowRight size={14} />
                  </Link>
                </div>
              </article>
            );
          })}
        </div>
      )}
    </div>
  );
}

export function OrderDetailPage() {
  const { orderId } = useParams();
  const { showToast } = useToast();
  const requestSequence = useRef(0);
  const refreshInFlight = useRef(false);
  const [order, setOrder] = useState(null);
  const [tracking, setTracking] = useState(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState("");

  const loadOrder = useCallback(async (quiet = false) => {
    const sequence = ++requestSequence.current;
    if (quiet) setRefreshing(true);
    else setLoading(true);
    setError("");
    try {
      const [orderData, statusData] = await Promise.all([
        getOrder(orderId),
        trackOrder(orderId),
      ]);
      if (sequence !== requestSequence.current) return;
      setOrder(orderData);
      setTracking(statusData);
    } catch (requestError) {
      if (sequence !== requestSequence.current) return;
      setError(getApiErrorMessage(requestError, "This order couldn’t be loaded."));
    } finally {
      if (sequence === requestSequence.current) {
        setLoading(false);
        setRefreshing(false);
      }
    }
  }, [orderId]);

  const refreshOrder = useCallback(async (quiet = true) => {
    if (refreshInFlight.current) return;
    refreshInFlight.current = true;
    try {
      await loadOrder(quiet);
    } finally {
      refreshInFlight.current = false;
    }
  }, [loadOrder]);

  useEffect(() => {
    loadOrder();
    return () => {
      requestSequence.current += 1;
    };
  }, [loadOrder]);

  const lifecycle = tracking?.lifecycle ?? order?.lifecycle;
  const currentStatus = tracking?.status ?? order?.status;
  const isCancelled = lifecycle?.is_cancelled ?? currentStatus === "CANCELLED";

  async function handleCancel() {
    if (cancelling || !window.confirm("Cancel this order? The restaurant’s current status will be checked.")) return;
    setCancelling(true);
    try {
      const updated = await cancelOrder(order.id);
      setOrder(updated);
      setTracking({
        order_id: updated.id,
        status: updated.status,
        updated_at: updated.updated_at,
        lifecycle: updated.lifecycle,
      });
      showToast("The order was cancelled.");
    } catch (requestError) {
      showToast(getApiErrorMessage(requestError, "This order can’t be cancelled now."), "error");
    } finally {
      setCancelling(false);
    }
  }

  const canCancel = ["PLACED", "ACCEPTED", "PREPARING"].includes(order?.status);
  const restaurantGroups = order ? getRestaurantGroups(order) : [];
  const lastUpdatedAt = tracking?.updated_at ?? order?.updated_at;

  if (loading) {
    return <div className="page-wrap py-20 text-center"><InlineLoader label="Loading order details" /></div>;
  }

  return (
    <div className="page-wrap page-content">
      <Link className="back-link" to="/orders"><ArrowRight className="rotate-180" size={15} /> Your orders</Link>
      {error ? <ErrorState message={error} onRetry={() => refreshOrder(false)} /> : order && (
        <>
          <div className="page-title-row">
            <div>
              <p className="eyebrow">Order details</p>
              <h1>{restaurantGroups.length > 1 ? "Combined order" : order.restaurant_name}</h1>
              {restaurantGroups.length > 1 && (
                <p className="mt-2 text-sm text-muted">
                  From {restaurantGroups.map((group) => group.restaurant_name).join(", ")}
                </p>
              )}
              <p className="mt-2 text-sm text-muted">Order placed {formatDate(order.created_at)} · #{order.id.slice(0, 8)}</p>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <StatusBadge status={currentStatus} />
              <button className="button-secondary" disabled={refreshing} onClick={() => refreshOrder(true)} type="button">
                <RefreshCw className={refreshing ? "animate-spin" : ""} size={15} /> Refresh status
              </button>
              <span aria-live="polite" className="text-xs text-muted" role="status">
                {refreshing ? "Refreshing tracking…" : ""}
              </span>
            </div>
          </div>

          {isCancelled ? (
            <section className="timeline-card">
              <div className="timeline-cancelled">
                <PackageCheck size={19} />
                {lifecycle?.current_status_description || "This order was cancelled."}
              </div>
            </section>
          ) : (
            <section aria-label="Order progress" className="timeline-card">
              {lifecycle ? (
                <>
                  <div className="timeline-list">
                    {lifecycle.stages.map((stage, index) => (
                      <div
                        aria-current={stage.is_current ? "step" : undefined}
                        className={[
                          "timeline-step",
                          stage.is_completed ? "timeline-step-done" : "",
                          stage.is_current ? "timeline-step-current" : "",
                          !stage.is_completed && !stage.is_current ? "timeline-step-pending" : "",
                        ].filter(Boolean).join(" ")}
                        key={stage.status}
                      >
                        <span className="timeline-marker">
                          {stage.is_completed ? <Check aria-label="Completed" size={15} /> : index + 1}
                        </span>
                        <span className="timeline-copy">
                          <strong>{stage.title}</strong>
                          <small>{stage.description}</small>
                          <small className="timeline-stage-time">
                            {stage.occurred_at
                              ? formatDate(stage.occurred_at)
                              : stage.is_completed
                                ? "Timestamp unavailable"
                                : "Pending"}
                          </small>
                        </span>
                        {index < lifecycle.stages.length - 1 && <span className="timeline-connector" />}
                      </div>
                    ))}
                  </div>
                  <p className="mt-4 text-sm text-ink">
                    {lifecycle.current_status_description}
                  </p>
                  {lifecycle.next_expected_stage && (
                    <p className="mt-1 text-xs text-muted">
                      Next: {lifecycle.stages.find(
                        (stage) => stage.status === lifecycle.next_expected_stage,
                      )?.title || lifecycle.next_expected_stage}
                    </p>
                  )}
                </>
              ) : (
                <p className="text-sm text-muted">Order tracking details are unavailable.</p>
              )}
              <p className="mt-4 text-xs text-muted">
                Status reflects the backend. Refresh manually to check for updates; this page does not display live GPS tracking.
                {lastUpdatedAt ? ` Last updated ${formatDate(lastUpdatedAt)}.` : ""}
              </p>
            </section>
          )}

          <div className="order-detail-grid">
            <section className="order-detail-card">
              <h2 className="text-lg font-bold text-ink">Items by restaurant</h2>
              <div className="mt-4 space-y-5">
                {restaurantGroups.map((group) => (
                  <section key={group.restaurant_id}>
                    <div className="flex justify-between gap-3 border-b border-stone-100 pb-2">
                      <h3 className="font-semibold text-ink">{group.restaurant_name}</h3>
                      <strong className="text-sm text-ink">{formatMoney(group.subtotal)}</strong>
                    </div>
                    <div className="divide-y divide-stone-100">
                      {group.items.map((item, index) => (
                        <div className="flex justify-between gap-4 py-3 text-sm" key={`${item.dish_id || item.name}-${index}`}>
                          <span className="text-ink">{item.quantity} × {item.name}</span>
                          <span className="font-medium text-ink">{formatMoney(item.subtotal)}</span>
                        </div>
                      ))}
                    </div>
                  </section>
                ))}
              </div>
            </section>
            <aside className="order-detail-card">
              <h2 className="text-lg font-bold text-ink">Payment summary</h2>
              <div className="mt-4 space-y-3 text-sm">
                <div className="flex justify-between text-muted"><span>Items</span><span>{formatMoney(order.item_subtotal)}</span></div>
                <div className="flex justify-between text-muted"><span>Delivery</span><span>{formatMoney(order.delivery_fee)}</span></div>
                <div className="flex justify-between border-t border-stone-100 pt-3 font-bold text-ink"><span>Total</span><span>{formatMoney(order.final_total)}</span></div>
              </div>
              <div className="mt-5 border-t border-stone-100 pt-4">
                <p className="text-xs font-semibold uppercase tracking-wide text-muted">Delivery address</p>
                <p className="mt-2 text-sm leading-6 text-ink">{order.delivery_address}</p>
              </div>
              {canCancel && (
                <button className="button-danger mt-5 w-full" disabled={cancelling} onClick={handleCancel} type="button">
                  {cancelling ? "Cancelling…" : "Cancel order"}
                </button>
              )}
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
