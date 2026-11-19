/**
 * Keyboard model for the Reviews surfaces: one key map, one list reducer.
 *
 * `keyAction` turns a keydown into an action (or null) and ignores keys typed
 * into inputs, so the page handler stays a thin switch. `listReducer` owns
 * the cursor and selection of the inbox table. Both are pure and unit-tested.
 */

export type KeyAction =
  | "next"
  | "prev"
  | "toggle-select"
  | "select-all"
  | "open"
  | "search"
  | "help"
  | "fix"
  | "escape"
  | "tab-overview"
  | "tab-code"
  | "tab-pr";

export interface KeyEventLike {
  key: string;
  metaKey?: boolean;
  ctrlKey?: boolean;
  altKey?: boolean;
  shiftKey?: boolean;
  /** True when focus is in an input, textarea, select or contenteditable. */
  editable?: boolean;
  /** True when focus is on a button, link or summary, which own Space and Enter. */
  interactive?: boolean;
  /**
   * `list` (default): the inbox table, where arrows move the cursor too. `pr`: the
   * PR view, where arrows scroll the page and only J/K move between PRs.
   */
  surface?: "list" | "pr";
}

export function isEditableTarget(target: EventTarget | null): boolean {
  if (!target || typeof (target as HTMLElement).tagName !== "string") return false;
  const el = target as HTMLElement;
  const tag = el.tagName.toLowerCase();
  if (tag === "input" || tag === "textarea" || tag === "select") return true;
  return el.isContentEditable === true;
}

export function isInteractiveTarget(target: EventTarget | null): boolean {
  if (!target || typeof (target as HTMLElement).tagName !== "string") return false;
  const tag = (target as HTMLElement).tagName.toLowerCase();
  return tag === "button" || tag === "a" || tag === "summary";
}

export function keyAction(e: KeyEventLike): KeyAction | null {
  if (e.key === "Escape") return "escape";
  if (e.editable) return null;
  if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === "a") return "select-all";
  if (e.metaKey || e.ctrlKey || e.altKey) return null;
  if (e.interactive && (e.key === " " || e.key === "Enter")) return null;
  switch (e.key) {
    case "j":
      return "next";
    case "k":
      return "prev";
    case "ArrowDown":
      return e.surface === "pr" ? null : "next";
    case "ArrowUp":
      return e.surface === "pr" ? null : "prev";
    case " ":
      return "toggle-select";
    case "Enter":
      return "open";
    case "/":
      return "search";
    case "?":
      return "help";
    case "f":
    case "F":
      return "fix";
    case "1":
      return "tab-overview";
    case "2":
      return "tab-code";
    case "3":
      return "tab-pr";
    default:
      return null;
  }
}

export interface ListState {
  /** Index of the focused row, -1 when none. */
  cursor: number;
  /** Selected row keys. */
  selected: ReadonlySet<string>;
}

export type ListAction =
  | { type: "next" }
  | { type: "prev" }
  | { type: "set-cursor"; index: number }
  | { type: "toggle"; key: string }
  | { type: "select-all" }
  | { type: "clear" }
  | { type: "sync"; keys: readonly string[] };

export const INITIAL_LIST_STATE: ListState = { cursor: -1, selected: new Set() };

/**
 * `keys` are the visible rows' keys in order. `sync` (rows changed) clamps the
 * cursor and drops selections that are no longer visible.
 */
export function listReducer(
  state: ListState,
  action: ListAction,
  keys: readonly string[]
): ListState {
  const n = keys.length;
  switch (action.type) {
    case "next":
      if (n === 0) return state;
      return { ...state, cursor: Math.min(n - 1, state.cursor + 1) };
    case "prev":
      if (n === 0) return state;
      return { ...state, cursor: state.cursor <= 0 ? 0 : state.cursor - 1 };
    case "set-cursor":
      return { ...state, cursor: n === 0 ? -1 : Math.max(0, Math.min(n - 1, action.index)) };
    case "toggle": {
      const selected = new Set(state.selected);
      if (selected.has(action.key)) selected.delete(action.key);
      else selected.add(action.key);
      return { ...state, selected };
    }
    case "select-all": {
      const all = keys.every((k) => state.selected.has(k));
      return { ...state, selected: all ? new Set() : new Set(keys) };
    }
    case "clear":
      return { ...state, selected: new Set() };
    case "sync": {
      const visible = new Set(action.keys);
      const selected = new Set([...state.selected].filter((k) => visible.has(k)));
      const cursor = action.keys.length === 0 ? -1 : Math.min(state.cursor, action.keys.length - 1);
      return { cursor, selected };
    }
  }
}

export interface ShortcutGroup {
  title: string;
  items: { keys: string[]; label: string }[];
}

/** The shortcut sheet and the bottom strip read from here so they never drift. */
export const INBOX_SHORTCUTS: ShortcutGroup[] = [
  {
    title: "Navigation",
    items: [
      { keys: ["J", "K"], label: "navigate" },
      { keys: ["Enter"], label: "open" },
      { keys: ["/"], label: "search" },
    ],
  },
  {
    title: "Selection",
    items: [
      { keys: ["Space"], label: "select" },
      { keys: ["⌘A / Ctrl+A"], label: "select all" },
    ],
  },
  {
    title: "Actions",
    items: [
      { keys: ["F"], label: "copy fix prompt" },
      { keys: ["?"], label: "shortcuts" },
    ],
  },
];

export const PR_SHORTCUTS: ShortcutGroup[] = [
  {
    title: "Navigation",
    items: [
      { keys: ["J", "K"], label: "next / previous PR" },
      { keys: ["1", "2", "3"], label: "Overview, Code, Pull request" },
      { keys: ["/"], label: "search the queue" },
    ],
  },
  {
    title: "Actions",
    items: [
      { keys: ["F"], label: "copy fix prompt" },
      { keys: ["?"], label: "shortcuts" },
    ],
  },
];
