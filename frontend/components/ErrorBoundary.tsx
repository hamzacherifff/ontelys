"use client";
import { Component, ReactNode } from "react";

/** Contains rendering errors to the page that raised them instead of blanking the whole app. */
export class ErrorBoundary extends Component<{ children: ReactNode; resetKey?: string }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidUpdate(prev: { resetKey?: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }
  render() {
    if (this.state.error) {
      return (
        <div role="alert" className="rounded border border-bad/40 bg-bad/10 p-4 text-[12.5px] text-bad">
          <div className="mb-1 font-semibold">This view failed to render.</div>
          <div className="mono text-[11.5px]">{this.state.error.message}</div>
          <button className="btn btn-sm mt-3" onClick={() => this.setState({ error: null })}>Try again</button>
        </div>
      );
    }
    return this.props.children;
  }
}
