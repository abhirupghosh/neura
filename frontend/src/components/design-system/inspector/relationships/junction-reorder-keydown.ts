/**
 * Shared keydown handler for Ctrl/Cmd + Arrow Up/Down reorder.
 *
 * Attach to a junction row's ``onKeyDown``. We bind to Ctrl OR Meta so
 * the shortcut works on both Windows/Linux and macOS. Plain ArrowUp /
 * ArrowDown without a modifier is intentionally left alone because
 * those are standard text-cursor controls inside row inputs.
 */
export function handleReorderKeydown(
  e: React.KeyboardEvent,
  onMove: (delta: -1 | 1) => boolean,
): void {
  if (!(e.ctrlKey || e.metaKey)) return;
  if (e.key === "ArrowUp") {
    if (onMove(-1)) {
      e.preventDefault();
      e.stopPropagation();
    }
  } else if (e.key === "ArrowDown") {
    if (onMove(1)) {
      e.preventDefault();
      e.stopPropagation();
    }
  }
}
