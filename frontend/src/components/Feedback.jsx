import { AlertCircle, ArrowRight, UtensilsCrossed } from "lucide-react";
import { Link } from "react-router-dom";

export function ErrorState({ message, onRetry, compact = false }) {
  return (
    <div className={`feedback-card ${compact ? "feedback-compact" : ""}`} role="alert">
      <span className="feedback-icon bg-red-50 text-red-600">
        <AlertCircle aria-hidden="true" size={21} />
      </span>
      <div>
        <h3 className="font-semibold text-ink">We hit a small snag</h3>
        <p className="mt-1 text-sm leading-6 text-muted">{message}</p>
        {onRetry && (
          <button className="link-button mt-3" onClick={onRetry} type="button">
            Try again <ArrowRight size={15} />
          </button>
        )}
      </div>
    </div>
  );
}

export function EmptyState({ title, description, action, to = "/", onAction }) {
  return (
    <div className="empty-state">
      <span className="feedback-icon bg-twiggy-50 text-twiggy-600">
        <UtensilsCrossed aria-hidden="true" size={22} />
      </span>
      <h3 className="mt-4 text-lg font-semibold text-ink">{title}</h3>
      <p className="mt-2 max-w-md text-sm leading-6 text-muted">{description}</p>
      {action && (
        onAction ? (
          <button className="button-primary mt-5" onClick={onAction} type="button">
            {action} <ArrowRight size={16} />
          </button>
        ) : (
          <Link className="button-primary mt-5" to={to}>
            {action} <ArrowRight size={16} />
          </Link>
        )
      )}
    </div>
  );
}
