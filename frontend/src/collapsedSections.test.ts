import { describe, expect, it } from "vitest";

import {
  isCollapsed,
  readCollapsed,
  toggleCollapsed,
  type CollapsedStore,
} from "./collapsedSections";

function memoryStore(initial: string | null = null): CollapsedStore & {
  value: string | null;
} {
  return {
    value: initial,
    read() {
      return this.value;
    },
    write(value) {
      this.value = value;
    },
  };
}

const blocked: CollapsedStore = {
  read: () => {
    throw new Error("blocked");
  },
  write: () => {
    throw new Error("blocked");
  },
};

describe("collapsed sections", () => {
  it("remembers a collapsed section for the next pane", () => {
    const store = memoryStore();
    toggleCollapsed(readCollapsed(store), "output", store);
    expect([...readCollapsed(store)]).toEqual(["output"]);
  });

  it("opens a section again on the second toggle", () => {
    const store = memoryStore();
    const once = toggleCollapsed(new Set(), "output", store);
    expect([...toggleCollapsed(once, "output", store)]).toEqual([]);
    expect([...readCollapsed(store)]).toEqual([]);
  });

  it("starts with every section open when nothing usable is stored", () => {
    expect(readCollapsed(memoryStore("not json")).size).toBe(0);
    expect(readCollapsed(memoryStore('{"output": true}')).size).toBe(0);
    expect(readCollapsed(blocked).size).toBe(0);
  });

  it("still collapses when the browser blocks storage", () => {
    expect([...toggleCollapsed(new Set(), "output", blocked)]).toEqual([
      "output",
    ]);
  });

  it("keeps the section the pane was opened on open", () => {
    const collapsed = new Set(["scores", "output"] as const);
    expect(isCollapsed(collapsed, "output", null)).toBe(true);
    expect(isCollapsed(collapsed, "scores", "scores:Judge")).toBe(false);
    expect(isCollapsed(collapsed, "scores", "scores")).toBe(false);
    expect(isCollapsed(collapsed, "output", "scores:Judge")).toBe(true);
    expect(isCollapsed(new Set(), "output", null)).toBe(false);
  });
});
