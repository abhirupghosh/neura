"use client";

/**
 * A transcript timestamp that survives hydration.
 *
 * The obvious spelling — `formatRelative(date)` with `date.toLocaleString()`
 * in the title — is non-deterministic twice over: `formatRelative` reads
 * `Date.now()`, and both it and `toLocaleString` render in whatever timezone
 * the process happens to be in. Server and client disagree on every load and
 * React reports a hydration mismatch for the whole tree.
 *
 * So the first paint is timezone-independent: the instant formatted in UTC by
 * a fixed formatter, identical on both sides. Only after mount — where there
 * is a real reader with a real timezone — does it re-render in local time.
 * That swap is deliberate, hence `suppressHydrationWarning`: it is the one
 * difference we want, and marking it keeps the console honest about the ones
 * we do not.
 */

import { useSyncExternalStore } from "react";

/** Fixed, timezone-pinned: the same instant formats the same everywhere. */
const UTC_TIME = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  timeZone: "UTC",
  hour12: false,
});

const UTC_FULL = new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium",
  timeStyle: "medium",
  timeZone: "UTC",
});

/** The reader's own zone — only ever used after mount. */
const LOCAL_TIME = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
});

const LOCAL_FULL = new Intl.DateTimeFormat("en-GB", {
  dateStyle: "medium",
  timeStyle: "medium",
});

function toDate(iso: string | null | undefined): Date | null {
  if (!iso) return null;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
}

/**
 * `HH:MM:SS` in UTC, or null when the instant is missing or unparseable.
 * Exported so a test can assert server/client agreement without a DOM.
 */
export function formatEventTimeUtc(iso: string | null | undefined): string | null {
  const date = toDate(iso);
  return date ? UTC_TIME.format(date) : null;
}

/**
 * True only once the component is running in a browser. `useSyncExternalStore`
 * rather than a `useEffect` flag: React reads the server snapshot during
 * hydration and the client one straight after, which is exactly the two-phase
 * render we want — and it does not set state from inside an effect.
 */
const subscribeToNothing = () => () => {};
const useMounted = () =>
  useSyncExternalStore(
    subscribeToNothing,
    () => true,
    () => false,
  );

export function EventTime({
  iso,
  className,
}: {
  iso: string | null | undefined;
  className?: string;
}) {
  const mounted = useMounted();

  const date = toDate(iso);
  if (!date) return null;

  const label = mounted ? LOCAL_TIME.format(date) : UTC_TIME.format(date);
  const title = mounted ? LOCAL_FULL.format(date) : `${UTC_FULL.format(date)} UTC`;

  return (
    <time dateTime={date.toISOString()} title={title} className={className} suppressHydrationWarning>
      {label}
    </time>
  );
}
