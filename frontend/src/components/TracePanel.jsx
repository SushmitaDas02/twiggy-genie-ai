import { useState } from "react";
import { ChevronDown, CircleAlert, CircleCheck, LoaderCircle, Radio } from "lucide-react";

const STATUS_VIEW = {
  running: { label: "Running", icon: LoaderCircle, color: "text-blue-600" },
  success: { label: "Completed", icon: CircleCheck, color: "text-emerald-600" },
  tool_error: { label: "Tool error", icon: CircleAlert, color: "text-red-600" },
  transport_error: { label: "Connection issue", icon: Radio, color: "text-amber-600" },
};

function summarizeTool(trace) {
  const args = trace.arguments || {};
  const result = trace.result || {};
  if (trace.status === "running") {
    const running = {
      search_restaurants: `Searching restaurants${args.city ? ` in ${args.city}` : ""}`,
      get_menu: `Checking the menu at ${args.restaurant_id || "a restaurant"}`,
      add_to_cart: "Adding an item to the cart",
      update_cart_item: "Updating a cart item",
      remove_cart_item: "Removing an item from the cart",
      clear_cart: "Clearing the cart",
      view_cart: "Checking the cart",
      preview_order: "Preparing an order preview",
      stage_order_preview: "Adding an item and preparing an order preview",
      get_usual_orders: "Checking your usual order",
      list_orders: "Loading your orders",
      track_order: "Checking order status",
      place_order: "Placing the order",
    };
    return running[trace.tool_name] || "Working on your request";
  }
  if (trace.status === "tool_error" || result.error) {
    return result.error || "The tool request failed.";
  }
  switch (trace.tool_name) {
    case "search_restaurants":
      return `Searched ${[args.search, args.cuisine].filter(Boolean).join(" ") || "restaurants"}${args.city ? ` in ${args.city}` : ""}${result.total != null ? ` · ${result.total} found` : ""}`;
    case "get_menu":
      return `Loaded the menu for ${result.restaurant?.name || args.restaurant_id || "a restaurant"}`;
    case "add_to_cart":
      return `Added ${args.quantity || 1} × ${args.dish_id || "dish"} to the cart`;
    case "update_cart_item":
      return `Updated cart item quantity to ${args.quantity}`;
    case "remove_cart_item":
      return "Removed an item from the cart";
    case "clear_cart":
      return "Cleared the cart";
    case "view_cart":
      return `Viewed the cart${result.subtotal != null ? ` · ₹${result.subtotal}` : ""}`;
    case "preview_order":
      return `Prepared checkout preview${result.final_total != null ? ` · ₹${result.final_total}` : ""}`;
    case "stage_order_preview":
      return `Added ${args.quantity || 1} × ${result.items?.[0]?.dish_name || args.dish_id || "dish"} and prepared a checkout preview`;
    case "get_usual_orders":
      return result.has_history
        ? `Found your usual: ${result.dish_name} from ${result.restaurant_name}`
        : "Checked your order history for a usual";
    case "list_orders":
      return `Loaded ${result.total ?? result.orders?.length ?? 0} order(s)`;
    case "track_order":
      return `Checked order status${result.status ? ` · ${result.status.replaceAll("_", " ")}` : ""}`;
    case "place_order":
      return `Placed order${result.id ? ` #${String(result.id).slice(0, 8)}` : ""}`;
    case "cancel_order":
      return "Cancelled an order";
    default:
      return trace.tool_name || "Completed tool request";
  }
}

function SafeJson({ value }) {
  if (!value || typeof value !== "object" || !Object.keys(value).length) {
    return <span className="text-muted">No data</span>;
  }
  return <pre className="trace-json">{JSON.stringify(value, null, 2)}</pre>;
}

export function TracePanel({ traces = [] }) {
  const [showRaw, setShowRaw] = useState(false);
  if (!traces.length) return null;
  const completed = traces.filter((trace) => trace.status !== "running").length;
  return (
    <details className="trace-panel">
      <summary className="trace-summary">
        <span className="flex items-center gap-2">
          <Radio aria-hidden="true" size={16} />
          Tool activity · {completed}/{traces.length}
        </span>
        <ChevronDown aria-hidden="true" className="trace-chevron" size={16} />
      </summary>
      <ol className="mt-3 space-y-2">
        {traces.map((trace) => {
          const view = STATUS_VIEW[trace.status] || STATUS_VIEW.running;
          const Icon = view.icon;
          return (
            <li className="trace-item" key={trace.id || `${trace.sequence}-${trace.tool_name}`}>
              <div className="flex min-w-0 items-center gap-2">
                <Icon aria-hidden="true" className={view.color} size={15} />
                <span className="truncate text-xs font-semibold text-ink">
                  {summarizeTool(trace)}
                </span>
                <span className="ml-auto whitespace-nowrap text-[11px] text-muted">{view.label}</span>
              </div>
              {trace.status !== "running" && showRaw && (
                <div className="mt-2 space-y-2 pl-6">
                  <div>
                    <p className="text-[11px] font-medium text-muted">Arguments</p>
                    <SafeJson value={trace.arguments} />
                  </div>
                  <div>
                    <p className="text-[11px] font-medium text-muted">Result</p>
                    <SafeJson value={trace.result} />
                  </div>
                </div>
              )}
            </li>
          );
        })}
      </ol>
      <button
        className="mt-2 text-xs font-medium text-muted underline"
        onClick={() => setShowRaw((current) => !current)}
        type="button"
      >
        {showRaw ? "Hide raw JSON" : "Raw JSON"}
      </button>
    </details>
  );
}
