import * as React from "react";

/**
 * Map Radix-style `asChild` + single child onto Base UI's `render` prop.
 * Returns props to spread onto a Base UI primitive.
 */
export function resolveAsChildProps<T extends { children?: React.ReactNode; render?: unknown }>(
  props: T & { asChild?: boolean },
): Omit<T, "asChild"> {
  const { asChild, children, render, ...rest } = props;
  if (render != null) {
    return { ...rest, children, render } as Omit<T, "asChild">;
  }
  if (asChild && React.isValidElement(children)) {
    return {
      ...rest,
      render: children,
    } as Omit<T, "asChild">;
  }
  return { ...rest, children } as Omit<T, "asChild">;
}
