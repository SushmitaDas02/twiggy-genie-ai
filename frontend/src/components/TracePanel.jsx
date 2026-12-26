import { ChevronDown, CircleAlert, CircleCheck, LoaderCircle, Radio } from "lucide-react";

const STATUS_VIEW = {
  running: { label: "Running", icon: LoaderCircle, color: "text-blue-600" },
  success: { label: "Completed", icon: CircleCheck, color: "text-emerald-600" },
  tool_error: { label: "Tool error", icon: CircleAlert, color: "text-red-600" },
  transport_error: { label: "Connection issue", icon: Radio, color: "text-amber-600" },
};

function SafeJson({ value }) {
  if (!value || !Object.keys(value).length) return <span className="text-muted">No arguments</span>;
  return <pre className="trace-json">{JSON.stringify(value, null, 2)}</pre>;
}

export function TracePanel({ traces = [] }) {
  if (!traces.length) return null;
  const completed = traces.filter((trace) => trace.status !== "running").length;
  return (
    <details className="trace-panel">
      <summary className="trace-summary">
        <span className="flex items-center gap-2">
          <Radio aria-hidden="true" size={16} />
          Activity · {completed}/{traces.length}
        </span>
        <ChevronDown aria-hidden="true" className="trace-chevron" size={16} />
      </summary>
      <ol className="mt-3 space-y-2">
        {traces.map((trace) => {
          const view = STATUS_VIEW[trace.status] || STATUS_VIEW.running;
          const Icon = view.icon;
          return (
            <li className="trace-item" key={`${trace.sequence}-${trace.tool_name}`}>
              <div className="flex min-w-0 items-center gap-2">
                <Icon aria-hidden="true" className={view.color} size={15} />
                <span className="truncate font-mono text-xs font-semibold text-ink">
                  {trace.tool_name}
                </span>
                <span className="ml-auto whitespace-nowrap text-[11px] text-muted">{view.label}</span>
              </div>
              {trace.status !== "running" && (
                <div className="mt-2 space-y-2 pl-6">
                  {trace.duration_ms != null && (
                    <p className="text-[11px] text-muted">{trace.duration_ms} ms</p>
                  )}
                  {trace.arguments && (
                    <details>
                      <summary className="cursor-pointer text-xs font-medium text-muted">Safe arguments</summary>
                      <SafeJson value={trace.arguments} />
                    </details>
                  )}
                  {trace.result_summary && (
                    <details>
                      <summary className="cursor-pointer text-xs font-medium text-muted">Result summary</summary>
                      <SafeJson value={trace.result_summary} />
                    </details>
                  )}
                  {trace.error && <p className="text-xs text-red-700">{trace.error}</p>}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </details>
  );
}
