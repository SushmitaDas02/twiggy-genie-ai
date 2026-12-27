import { useEffect, useRef, useState } from "react";

import { StatusBadge, ORDER_STEPS } from "./StatusBadge";
import { trackOrder, streamOrderEvents } from "../services/orderService";
import { formatDate } from "../utils/format";

function isTerminal(status) {
  return status === "DELIVERED" || status === "CANCELLED";
}

export function LiveOrderProgress({ initialOrder, onOrderUpdate }) {
  const [order, setOrder] = useState(initialOrder);
  const [polling, setPolling] = useState(false);
  const [connectionMessage, setConnectionMessage] = useState("");
  const orderRef = useRef(order);
  const orderId = initialOrder?.id;

  useEffect(() => {
    setOrder(initialOrder);
  }, [initialOrder, orderId]);

  useEffect(() => {
    orderRef.current = order;
  }, [order]);

  useEffect(() => {
    if (!orderId || isTerminal(initialOrder?.status)) return undefined;
    const controller = new AbortController();
    let active = true;
    setPolling(false);
    setConnectionMessage("");

    streamOrderEvents(orderId, {
      signal: controller.signal,
      onUpdate: (event) => {
        if (!active) return;
        const update = event.order || {};
        const current = orderRef.current || initialOrder;
        const next = {
          ...current,
          ...update,
          status: event.status || update.status || current.status,
          eta_minutes: event.eta_minutes ?? update.eta_minutes ?? current.eta_minutes,
          status_history: event.stage_history || update.status_history || current.status_history,
        };
        orderRef.current = next;
        setOrder(next);
        onOrderUpdate?.(next);
      },
    }).then(() => {
      if (active && !isTerminal(orderRef.current?.status)) {
        setConnectionMessage("Live updates disconnected; checking status periodically.");
        setPolling(true);
      }
    }).catch((error) => {
      if (active && error.name !== "AbortError") {
        setConnectionMessage("Live updates are unavailable; checking status periodically.");
        setPolling(true);
      }
    });

    return () => {
      active = false;
      controller.abort();
    };
  }, [onOrderUpdate, orderId]);

  useEffect(() => {
    if (!polling || !orderId || isTerminal(order?.status)) return undefined;
    let active = true;
    const refresh = async () => {
      try {
        const latest = await trackOrder(orderId);
        if (active) {
          orderRef.current = latest;
          setOrder(latest);
          onOrderUpdate?.(latest);
        }
      } catch {
        if (active) {
          setConnectionMessage("Unable to refresh order status. Retrying shortly.");
        }
      }
    };
    void refresh();
    const interval = window.setInterval(refresh, 5000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [onOrderUpdate, orderId, order?.status, polling]);

  if (!order) return null;
  const status = order.status || "PLACED";
  const currentStep = ORDER_STEPS.findIndex((step) => step.key === status);
  const history = order.status_history || [];

  return (
    <section aria-label="Live order progress" className="timeline-card">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <p className="eyebrow">Order tracking</p>
          <p className="mt-1 text-sm font-semibold text-ink">
            {status === "CANCELLED"
              ? "Cancelled"
              : status === "DELIVERED"
              ? "Delivered"
              : order.eta_remaining_minutes != null
                ? `${order.eta_remaining_minutes} min remaining`
                : order.eta_minutes != null
                  ? `Estimated delivery in ${order.eta_minutes} min`
                  : "Delivery estimate unavailable"}
          </p>
        </div>
        <StatusBadge status={status} />
      </div>

      {status !== "CANCELLED" && (
        <ol className="timeline-list mt-5">
          {ORDER_STEPS.map((step, index) => {
            const occurred = history.find((entry) => entry.status === step.key);
            const done = status === "DELIVERED" || index < currentStep;
            return (
              <li
                aria-current={step.key === status ? "step" : undefined}
                className={[
                  "timeline-step",
                  done ? "timeline-step-done" : "",
                  step.key === status ? "timeline-step-current" : "",
                  !done && step.key !== status ? "timeline-step-pending" : "",
                ].filter(Boolean).join(" ")}
                key={step.key}
              >
                <span className="timeline-marker">{done ? "✓" : index + 1}</span>
                <span className="timeline-copy">
                  <strong>{step.title}</strong>
                  <small>{occurred ? formatDate(occurred.changed_at) : "Pending"}</small>
                </span>
                {index < ORDER_STEPS.length - 1 && <span className="timeline-connector" />}
              </li>
            );
          })}
        </ol>
      )}
      {status === "CANCELLED" && (
        <p className="mt-4 text-sm text-red-700">This order was cancelled.</p>
      )}
      {connectionMessage && (
        <p aria-live="polite" className="mt-3 text-xs text-muted">{connectionMessage}</p>
      )}
    </section>
  );
}
