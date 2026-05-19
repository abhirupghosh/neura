import { act } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { createRoot, type Root } from "react-dom/client";

import type { DSComponent, Prototype } from "@/lib/design-system/types";

const usePrototypesMock = vi.fn();

vi.mock("@/lib/design-system/hooks", () => ({
  usePrototypes: (...args: unknown[]) => usePrototypesMock(...args),
}));

class MockIntersectionObserver {
  static instances: MockIntersectionObserver[] = [];

  private callback: IntersectionObserverCallback;

  constructor(callback: IntersectionObserverCallback) {
    this.callback = callback;
    MockIntersectionObserver.instances.push(this);
  }

  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}

  emit(isIntersecting: boolean): void {
    this.callback(
      [{ isIntersecting } as IntersectionObserverEntry],
      this as unknown as IntersectionObserver,
    );
  }
}

(globalThis as unknown as { IntersectionObserver: typeof IntersectionObserver }).IntersectionObserver =
  MockIntersectionObserver as unknown as typeof IntersectionObserver;

function makeComponent(overrides: Partial<DSComponent> = {}): DSComponent {
  return {
    id: "component-1",
    slug: "primary-button",
    name: "Primary Button",
    when_used: "",
    how_behaves: "",
    interactions: "",
    information: "",
    status: "approved",
    version: 1,
    created_by: null,
    created_at: null,
    updated_at: null,
    canonical_prototype_id: "prototype-1",
    category: "action",
    tags: [],
    component_path: null,
    props_schema: null,
    default_props: null,
    storybook_ref: null,
    description: null,
    ...overrides,
  };
}

function makePrototype(): Prototype {
  return {
    id: "prototype-1",
    target_kind: "component",
    target_id: "component-1",
    source: "screenshot",
    image_url: "https://assets.example.com/prototype.png",
    thumbnail_url: null,
    video_url: null,
    is_live_rendition: true,
    prompt: null,
    model: null,
    parent_id: null,
    notes: null,
    created_by: null,
    created_at: "2026-05-19T00:00:00Z",
  };
}

async function render(node: React.ReactElement): Promise<{
  container: HTMLDivElement;
  root: Root;
}> {
  const container = document.createElement("div");
  document.body.appendChild(container);
  const root = createRoot(container);
  await act(async () => {
    root.render(node);
  });
  return { container, root };
}

async function unmount(root: Root, container: HTMLDivElement) {
  await act(async () => {
    root.unmount();
  });
  container.remove();
}

describe("<PrototypeImage>", () => {
  beforeEach(() => {
    usePrototypesMock.mockReturnValue({
      data: undefined,
      isLoading: false,
    });
    MockIntersectionObserver.instances = [];
  });

  afterEach(() => {
    vi.clearAllMocks();
  });

  it("does not request a card prototype before the card is near the viewport", async () => {
    const { PrototypeImage } = await import("../prototype-image");
    const { container, root } = await render(
      <PrototypeImage component={makeComponent()} />,
    );

    expect(usePrototypesMock).toHaveBeenLastCalledWith(null, null);

    await unmount(root, container);
  });

  it("requests the prototype once the card intersects the viewport margin", async () => {
    const { PrototypeImage } = await import("../prototype-image");
    const { container, root } = await render(
      <PrototypeImage component={makeComponent()} />,
    );

    await act(async () => {
      MockIntersectionObserver.instances[0]?.emit(true);
    });

    expect(usePrototypesMock).toHaveBeenLastCalledWith("component", "component-1");

    await unmount(root, container);
  });

  it("renders the prototype image once lazy data is available", async () => {
    usePrototypesMock.mockReturnValue({
      data: [makePrototype()],
      isLoading: false,
    });
    const { PrototypeImage } = await import("../prototype-image");
    const { container, root } = await render(
      <PrototypeImage component={makeComponent()} />,
    );

    await act(async () => {
      MockIntersectionObserver.instances[0]?.emit(true);
    });

    const img = container.querySelector("[data-testid='prototype-image']");
    expect(img?.getAttribute("src")).toBe("https://assets.example.com/prototype.png");

    await unmount(root, container);
  });
});
