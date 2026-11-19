import { describe, expect, it } from "vitest";

import {
  INBOX_SHORTCUTS,
  INITIAL_LIST_STATE,
  isEditableTarget,
  isInteractiveTarget,
  keyAction,
  listReducer,
  type ListState,
} from "../keyboard";

describe("keyAction", () => {
  it("maps the inbox keys", () => {
    expect(keyAction({ key: "j" })).toBe("next");
    expect(keyAction({ key: "ArrowDown" })).toBe("next");
    expect(keyAction({ key: "k" })).toBe("prev");
    expect(keyAction({ key: " " })).toBe("toggle-select");
    expect(keyAction({ key: "Enter" })).toBe("open");
    expect(keyAction({ key: "/" })).toBe("search");
    expect(keyAction({ key: "?", shiftKey: true })).toBe("help");
    expect(keyAction({ key: "f" })).toBe("fix");
    expect(keyAction({ key: "F", shiftKey: true })).toBe("fix");
    expect(keyAction({ key: "2" })).toBe("tab-code");
    expect(keyAction({ key: "a", metaKey: true })).toBe("select-all");
    expect(keyAction({ key: "A", ctrlKey: true })).toBe("select-all");
  });

  it("ignores keys typed into fields and modified keys, except Escape", () => {
    expect(keyAction({ key: "j", editable: true })).toBeNull();
    expect(keyAction({ key: "a", metaKey: true, editable: true })).toBeNull();
    expect(keyAction({ key: "Escape", editable: true })).toBe("escape");
    expect(keyAction({ key: "j", ctrlKey: true })).toBeNull();
    expect(keyAction({ key: "a", metaKey: true, altKey: true })).toBeNull();
    expect(keyAction({ key: "x" })).toBeNull();
  });

  it("leaves arrow keys to page scrolling in the PR view", () => {
    expect(keyAction({ key: "ArrowDown", surface: "pr" })).toBeNull();
    expect(keyAction({ key: "ArrowUp", surface: "pr" })).toBeNull();
    expect(keyAction({ key: "j", surface: "pr" })).toBe("next");
    expect(keyAction({ key: "k", surface: "pr" })).toBe("prev");
    expect(keyAction({ key: "1", surface: "pr" })).toBe("tab-overview");
    expect(keyAction({ key: "3", surface: "pr" })).toBe("tab-pr");
  });

  it("leaves Space and Enter to a focused button or link", () => {
    expect(keyAction({ key: " ", interactive: true })).toBeNull();
    expect(keyAction({ key: "Enter", interactive: true })).toBeNull();
    expect(keyAction({ key: "j", interactive: true })).toBe("next");
    expect(isInteractiveTarget(document.createElement("button"))).toBe(true);
    expect(isInteractiveTarget(document.createElement("a"))).toBe(true);
    expect(isInteractiveTarget(document.createElement("tr"))).toBe(false);
  });

  it("recognises editable targets", () => {
    expect(isEditableTarget(document.createElement("input"))).toBe(true);
    expect(isEditableTarget(document.createElement("textarea"))).toBe(true);
    const div = document.createElement("div");
    expect(isEditableTarget(div)).toBe(false);
    expect(isEditableTarget(null)).toBe(false);
  });
});

describe("listReducer", () => {
  const keys = ["a", "b", "c"];
  const run = (state: ListState, ...actions: Parameters<typeof listReducer>[1][]) =>
    actions.reduce((s, a) => listReducer(s, a, keys), state);

  it("moves the cursor within bounds", () => {
    let s = run(INITIAL_LIST_STATE, { type: "next" });
    expect(s.cursor).toBe(0);
    s = run(s, { type: "next" }, { type: "next" }, { type: "next" });
    expect(s.cursor).toBe(2);
    s = run(s, { type: "prev" }, { type: "prev" }, { type: "prev" });
    expect(s.cursor).toBe(0);
    expect(listReducer(INITIAL_LIST_STATE, { type: "prev" }, keys).cursor).toBe(0);
    expect(listReducer(INITIAL_LIST_STATE, { type: "next" }, []).cursor).toBe(-1);
    expect(run(INITIAL_LIST_STATE, { type: "set-cursor", index: 9 }).cursor).toBe(2);
  });

  it("toggles, selects all, and clears", () => {
    let s = run(INITIAL_LIST_STATE, { type: "toggle", key: "b" });
    expect([...s.selected]).toEqual(["b"]);
    s = run(s, { type: "select-all" });
    expect([...s.selected].sort()).toEqual(keys);
    s = run(s, { type: "select-all" });
    expect(s.selected.size).toBe(0);
    s = run(s, { type: "toggle", key: "a" }, { type: "toggle", key: "a" });
    expect(s.selected.size).toBe(0);
    s = run(s, { type: "toggle", key: "c" }, { type: "clear" });
    expect(s.selected.size).toBe(0);
  });

  it("syncs to new rows: drops hidden selections and clamps the cursor", () => {
    const s = run(INITIAL_LIST_STATE, { type: "set-cursor", index: 2 }, { type: "toggle", key: "c" }, {
      type: "toggle",
      key: "a",
    });
    const synced = listReducer(s, { type: "sync", keys: ["a"] }, ["a"]);
    expect(synced.cursor).toBe(0);
    expect([...synced.selected]).toEqual(["a"]);
    expect(listReducer(s, { type: "sync", keys: [] }, []).cursor).toBe(-1);
  });

  it("documents every key the inbox handles", () => {
    const labels = INBOX_SHORTCUTS.flatMap((g) => g.items.map((i) => i.label));
    expect(labels).toEqual(
      expect.arrayContaining(["navigate", "open", "search", "select", "select all", "copy fix prompt"])
    );
    expect(INBOX_SHORTCUTS.map((g) => g.title)).toEqual(["Navigation", "Selection", "Actions"]);
  });
});
