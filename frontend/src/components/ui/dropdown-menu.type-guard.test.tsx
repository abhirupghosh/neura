import { describe, expect, it } from "vitest";

import {
  DropdownMenuCheckboxItem,
  DropdownMenuItem,
  DropdownMenuRadioItem,
  DropdownMenuSubTrigger,
} from "./dropdown-menu";

/**
 * Locks the `onSelect?: never` guard in `dropdown-menu.tsx`.
 *
 * These wrappers render Base UI's `Menu.*`, which fires `onClick` and has no
 * `onSelect` prop. Because `Menu.*.Props` extends the `<div>` DOM attributes
 * and React declares `onSelect` there for text-selection events, a Radix-era
 * `onSelect={handler}` would otherwise type-check, reach the DOM as a selection
 * handler, and silently never fire — a dead menu item no compiler catches.
 *
 * The `@ts-expect-error` directives below ARE the assertion. `tsc --noEmit`
 * fails with "Unused '@ts-expect-error' directive" the moment a guard is
 * removed, so this stays enforced even if every real call site disappears.
 * Nothing here is rendered; the runtime body just keeps vitest happy.
 */
describe("DropdownMenu item prop guards", () => {
  it("rejects Radix-era onSelect at compile time", () => {
    const handler = () => {};

    const rejected = [
      // @ts-expect-error onSelect is not a Base UI menu-item prop — use onClick.
      <DropdownMenuItem key="item" onSelect={handler} />,
      // @ts-expect-error onSelect is not a Base UI menu-item prop — use onClick.
      <DropdownMenuCheckboxItem key="checkbox" onSelect={handler} />,
      // @ts-expect-error onSelect is not a Base UI menu-item prop — use onClick.
      <DropdownMenuRadioItem key="radio" value="x" onSelect={handler} />,
      // @ts-expect-error onSelect is not a Base UI menu-item prop — use onClick.
      <DropdownMenuSubTrigger key="sub" onSelect={handler} />,
    ];

    expect(rejected).toHaveLength(4);
  });

  it("still accepts onClick", () => {
    const accepted = <DropdownMenuItem onClick={() => {}} />;

    expect(accepted).toBeTruthy();
  });
});
