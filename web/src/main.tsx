import React from "react";
import ReactDOM from "react-dom/client";

import App from "./App";
import "./styles.css";

class ErrorBoundary extends React.Component<
  { children: React.ReactNode },
  { error: Error | null }
> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error): { error: Error } {
    return { error };
  }

  render() {
    if (this.state.error) {
      return (
        <main className="gate" role="alert">
          <h1>The messenger could not start</h1>
          <p className="muted">{this.state.error.message}</p>
          <div className="row">
            <button type="button" onClick={() => this.setState({ error: null })}>Retry</button>
            <button
              type="button"
              className="ghost"
              onClick={() => {
                indexedDB.deleteDatabase("e2ee-messenger");
                location.reload();
              }}
            >
              Reset local identity
            </button>
          </div>
        </main>
      );
    }
    return this.props.children;
  }
}

const root = document.getElementById("root");
if (!root) throw new Error("root element is missing");

ReactDOM.createRoot(root).render(
  <React.StrictMode>
    <ErrorBoundary>
      <App />
    </ErrorBoundary>
  </React.StrictMode>,
);

if ("serviceWorker" in navigator) {
  window.addEventListener("load", () => {
    void navigator.serviceWorker.register("/sw.js");
  });
}
