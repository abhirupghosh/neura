"use client";

/**
 * Keeps a narrative render error inside the narrative: the panel falls back to
 * "Summary unavailable" while the verdict and issues around it keep rendering.
 * A new `resetKey` (the next narrative document) tries again.
 */
import { Component, type ReactNode } from "react";

import { NarrativeNotice } from "./narrative-panels";

interface Props {
  resetKey: unknown;
  children: ReactNode;
  fallback?: ReactNode;
}

export class NarrativeBoundary extends Component<Props, { failed: boolean }> {
  state = { failed: false };

  static getDerivedStateFromError(): { failed: boolean } {
    return { failed: true };
  }

  componentDidUpdate(prev: Props) {
    if (this.state.failed && prev.resetKey !== this.props.resetKey) this.setState({ failed: false });
  }

  render() {
    if (this.state.failed) return this.props.fallback ?? <NarrativeNotice kind="unavailable" />;
    return this.props.children;
  }
}
