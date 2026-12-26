import { Component } from "react";
import { AlertTriangle, RotateCcw } from "lucide-react";

export class ErrorBoundary extends Component {
  state = { hasError: false };

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  render() {
    if (!this.state.hasError) return this.props.children;
    return (
      <main className="page-wrap flex min-h-screen items-center justify-center">
        <section className="feedback-card max-w-lg">
          <span className="feedback-icon bg-amber-50 text-amber-700"><AlertTriangle size={22} /></span>
          <div>
            <h1 className="text-lg font-bold text-ink">Twiggy Genie needs a refresh</h1>
            <p className="mt-2 text-sm leading-6 text-muted">The page ran into an unexpected issue. Your account and checkout are safe.</p>
            <button className="button-primary mt-4" onClick={() => window.location.reload()} type="button">
              <RotateCcw size={15} /> Reload page
            </button>
          </div>
        </section>
      </main>
    );
  }
}
