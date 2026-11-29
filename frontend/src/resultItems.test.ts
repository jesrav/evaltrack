import { describe, it, expect } from "vitest";

import {
  detailsBesideItems,
  itemsWithStatus,
  readResultItems,
} from "./resultItems";

const missing = { status: "missing", ok: false, expected: "roof_pitch 25" };
const matched = { status: "matched", ok: true, expected: "height 8.5" };

describe("readResultItems", () => {
  it("reads nothing from details that carry no items", () => {
    expect(readResultItems(undefined)).toBeNull();
    expect(readResultItems({})).toBeNull();
    expect(readResultItems({ evaluation_model: "gpt" })).toBeNull();
    expect(readResultItems({ items: [] })).toBeNull();
  });

  it("leaves another runner's `items` to the plain view", () => {
    // `details` belongs to the runner, which may use the key for its own data.
    expect(readResultItems({ items: "three" })).toBeNull();
    expect(readResultItems({ items: ["a", "b"] })).toBeNull();
    expect(readResultItems({ items: [{ name: "no status" }] })).toBeNull();
  });

  it("reads none of a list in which one entry does not fit", () => {
    expect(readResultItems({ items: [missing, { status: 3 }] })).toBeNull();
  });

  it("puts the failures first and the passes last", () => {
    const unjudged = { status: "skipped" };
    const read = readResultItems({ items: [matched, unjudged, missing] });
    expect(read?.items.map((i) => i.status)).toEqual([
      "missing",
      "skipped",
      "matched",
    ]);
    expect(read?.items.map((i) => i.tone)).toEqual(["fail", "neutral", "pass"]);
  });

  it("keeps the recorded order among items that fare alike", () => {
    const items = ["a", "b", "c"].map((label) => ({ ...missing, label }));
    const read = readResultItems({ items });
    expect(read?.items.map((i) => i.cells.label)).toEqual(["a", "b", "c"]);
  });

  it("counts each status once, in the order shown", () => {
    const read = readResultItems({ items: [matched, missing, matched] });
    expect(read?.counts).toEqual([
      { status: "missing", tone: "fail", count: 1 },
      { status: "matched", tone: "pass", count: 2 },
    ]);
  });

  it("gives a status whose items fared differently no colour of its own", () => {
    const unmatched = { ...matched, ok: false };
    const read = readResultItems({ items: [matched, unmatched, matched] });
    expect(read?.counts).toEqual([
      { status: "matched", tone: "neutral", count: 3 },
    ]);
  });

  it("makes a column of every key but the status and the verdict", () => {
    const read = readResultItems({
      items: [missing, { status: "wrong", ok: false, got: "25", note: "unit" }],
    });
    expect(read?.columns).toEqual(["expected", "got", "note"]);
  });

  it("shows a cell that is not text as text", () => {
    const read = readResultItems({
      items: [
        { status: "wrong", page: 23, where: { section: "8.21" }, got: null },
      ],
    });
    expect(read?.items[0]?.cells).toEqual({
      page: "23",
      where: '{"section":"8.21"}',
      got: "",
    });
  });
});

describe("itemsWithStatus", () => {
  it("narrows to one status, and to nothing for none", () => {
    const items = readResultItems({ items: [matched, missing] })!.items;
    expect(itemsWithStatus(items, "missing").map((i) => i.status)).toEqual([
      "missing",
    ]);
    expect(itemsWithStatus(items, null)).toHaveLength(2);
  });
});

describe("detailsBesideItems", () => {
  it("keeps what the table does not show", () => {
    expect(detailsBesideItems({ items: [missing], model: "gpt" })).toEqual({
      model: "gpt",
    });
  });
});
