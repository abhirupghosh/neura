import { useCallback, useEffect, useReducer } from "react";

type DraftUpdate<T> = T | ((previous: T) => T);

type DraftAction<T> =
  | { type: "reset"; value: T }
  | { type: "update"; update: DraftUpdate<T> };

function draftReducer<T>(state: T, action: DraftAction<T>): T {
  switch (action.type) {
    case "reset":
      return action.value;
    case "update":
      return typeof action.update === "function"
        ? (action.update as (previous: T) => T)(state)
        : action.update;
  }
}

export function useTokenCardDraft<T, S>(
  source: S,
  derive: (source: S) => T,
): readonly [T, (update: DraftUpdate<T>) => void] {
  const [draft, dispatch] = useReducer(draftReducer<T>, source, derive);

  useEffect(() => {
    dispatch({ type: "reset", value: derive(source) });
  }, [source, derive]);

  const updateDraft = useCallback((update: DraftUpdate<T>) => {
    dispatch({ type: "update", update });
  }, []);

  return [draft, updateDraft] as const;
}
