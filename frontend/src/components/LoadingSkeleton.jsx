export function LoadingSkeleton({ cards = 3, label = "Loading" }) {
  return (
    <div aria-label={label} aria-busy="true" className="grid gap-5 sm:grid-cols-2 xl:grid-cols-3">
      {Array.from({ length: cards }, (_, index) => (
        <div className="skeleton-card" key={index}>
          <div className="skeleton h-44 rounded-[1.4rem]" />
          <div className="mt-5 space-y-3">
            <div className="skeleton h-5 w-3/5 rounded-full" />
            <div className="skeleton h-4 w-4/5 rounded-full" />
            <div className="skeleton h-4 w-2/5 rounded-full" />
          </div>
        </div>
      ))}
    </div>
  );
}

export function InlineLoader({ label = "Loading" }) {
  return (
    <span aria-label={label} className="inline-flex items-center gap-2 text-sm text-muted">
      <span className="spinner" />
      {label}
    </span>
  );
}
