import { describe, it, expect } from "vitest";

import {
  hasBlocks,
  readBlock,
  readView,
  readViewSummary,
  viewOf,
} from "./views";

const envelope = (extra: Record<string, unknown> = {}) => ({
  $deferred: {
    preview: "Refund, #4711",
    size: 40_000,
    sha256: "ab",
    run: "r",
    test: "t",
    case: "c",
    field: "inputs",
    view: true,
    ...extra,
  },
});

describe("readView", () => {
  it("reads a stored view", () => {
    const view = readView({
      summary: "Refund, #4711",
      blocks: [{ type: "markdown", text: "**hi**" }],
      renderer: "ticket",
    });
    expect(view).toEqual({
      summary: "Refund, #4711",
      blocks: [{ type: "markdown", text: "**hi**" }],
    });
  });

  it("gives null where a record has no view", () => {
    expect(readView(undefined)).toBeNull();
    expect(readView(null)).toBeNull();
  });

  it("gives null for a view the server left out of the run", () => {
    expect(readView(envelope())).toBeNull();
  });

  it("gives null for the text a report puts where a view was left out", () => {
    expect(
      readView("Refund… [40 KB in all, left out of the report]"),
    ).toBeNull();
  });
});

describe("readBlock", () => {
  it("keeps the fields of each known block", () => {
    expect(
      readBlock({ type: "code", text: "select 1", language: "sql" }),
    ).toEqual({ type: "code", text: "select 1", language: "sql" });
    expect(
      readBlock({ type: "key_value", items: [{ label: "Plan", value: 3 }] }),
    ).toEqual({ type: "key_value", items: [{ label: "Plan", value: 3 }] });
    expect(
      readBlock({ type: "table", columns: ["a"], rows: [[1], [2]] }),
    ).toEqual({ type: "table", columns: ["a"], rows: [[1], [2]] });
    expect(
      readBlock({ type: "chat", messages: [{ role: "user", content: "hi" }] }),
    ).toEqual({ type: "chat", messages: [{ role: "user", content: "hi" }] });
  });

  it("reads the blocks inside a section", () => {
    const block = readBlock({
      type: "section",
      title: "Trace",
      collapsed: true,
      blocks: [{ type: "badge", text: "refund", tone: "warn" }],
    });
    expect(block).toEqual({
      type: "section",
      title: "Trace",
      collapsed: true,
      blocks: [{ type: "badge", text: "refund", tone: "warn" }],
    });
  });

  it("reads a timeline of steps, each with its own blocks", () => {
    const block = readBlock({
      type: "steps",
      steps: [
        {
          kind: "tool_call",
          title: "search(q)",
          blocks: [{ type: "code", text: "{}" }],
          collapsed: true,
          tokens: 58,
        },
        { kind: "model", title: "Model" },
      ],
    });
    expect(block).toEqual({
      type: "steps",
      steps: [
        {
          kind: "tool_call",
          title: "search(q)",
          blocks: [{ type: "code", text: "{}", language: null }],
          collapsed: true,
          tokens: 58,
          duration: null,
        },
        {
          kind: "model",
          title: "Model",
          blocks: [],
          collapsed: false,
          tokens: null,
          duration: null,
        },
      ],
    });
  });

  it("draws a badge of an unknown tone as neutral", () => {
    expect(readBlock({ type: "badge", text: "x", tone: "loud" })).toEqual({
      type: "badge",
      text: "x",
      tone: "neutral",
    });
  });

  it("keeps a block type a newer evaltrack added, as data to show", () => {
    const raw = { type: "hologram", depth: 3 };
    expect(readBlock(raw)).toEqual({ type: "unknown", name: "hologram", raw });
  });

  it("keeps a known block with a field missing, as data to show", () => {
    const raw = { type: "table", columns: ["a"] };
    expect(readBlock(raw)).toEqual({ type: "unknown", name: "table", raw });
  });

  it("stops at sections nested deeper than any renderer would write", () => {
    let raw: unknown = { type: "markdown", text: "deep" };
    for (let i = 0; i < 20; i++) {
      raw = { type: "section", title: "s", blocks: [raw] };
    }
    let block = readBlock(raw);
    let depth = 0;
    while (block.type === "section") {
      block = block.blocks[0]!;
      depth += 1;
    }
    expect(block.type).toBe("unknown");
    expect(depth).toBeLessThan(20);
  });
});

describe("readViewSummary", () => {
  it("reads the summary of a stored view", () => {
    expect(readViewSummary({ summary: "Refund", blocks: [] })).toBe("Refund");
  });

  it("gives null for a view with no summary, so the cell shows the value", () => {
    expect(readViewSummary({ summary: null, blocks: [] })).toBeNull();
    expect(readViewSummary({ summary: "", blocks: [] })).toBeNull();
    expect(readViewSummary(undefined)).toBeNull();
  });

  it("reads the summary of a view the server left out from its envelope", () => {
    expect(readViewSummary(envelope())).toBe("Refund, #4711");
    expect(readViewSummary(envelope({ preview: "" }))).toBeNull();
  });
});

describe("viewOf", () => {
  it("gives undefined for a record made before views existed", () => {
    expect(viewOf({}, "inputs")).toBeUndefined();
    expect(viewOf(undefined, "output")).toBeUndefined();
  });

  it("gives the stored view of the field", () => {
    const stored = { summary: "s", blocks: [] };
    expect(viewOf({ views: { inputs: stored } }, "inputs")).toBe(stored);
  });
});

describe("hasBlocks", () => {
  it("is false for a view that only summarises, which leaves the pane as it is", () => {
    expect(hasBlocks(readView({ summary: "s", blocks: [] }))).toBe(false);
    expect(hasBlocks(null)).toBe(false);
  });
});
