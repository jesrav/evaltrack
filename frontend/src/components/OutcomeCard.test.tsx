import { describe, it, expect } from "vitest";

import { renderToStaticMarkup } from "react-dom/server";

import { OutcomeCard, otherKeys } from "./OutcomeCard";
import type { EvaluatorResult } from "../types";

describe("otherKeys", () => {
  it("leaves out the fields that every serialised result carries", () => {
    // `verdict` and the three bars arrive on every result, so a card that
    // lists them shows an "other" tree of nulls under every evaluator.
    const result = {
      value: 0.5,
      verdict: null,
      bar: null,
      runner_bar: null,
      marker_bar: null,
      reason: null,
      evaluator: null,
      details: {},
    };
    expect(otherKeys(result)).toEqual([]);
  });

  it("keeps what a runner recorded beyond the schema", () => {
    const result = {
      value: true,
      reason: "matched",
      evaluator: null,
      details: { answer: "42" },
      evidence: ["line 3"],
      judge_model: "gpt",
    };
    expect(otherKeys(result)).toEqual(["evidence", "judge_model"]);
  });
});

describe("the reason of a result", () => {
  const result = (extra: object) =>
    ({
      value: 0.2,
      reason: "two boxes read wrongly",
      evaluator: null,
      details: {},
      ...extra,
    }) as unknown as EvaluatorResult;
  const view = {
    summary: "2 faults",
    blocks: [{ type: "badge", text: "20%", tone: "warn" }],
  };

  it("is shown open when the result has no view", () => {
    const html = renderToStaticMarkup(<OutcomeCard outcome={result({})} />);
    expect(html).toContain("two boxes read wrongly");
    expect(html).not.toContain("<details");
  });

  it("waits folded under a view, which says the same in a readable form", () => {
    const html = renderToStaticMarkup(
      <OutcomeCard outcome={result({ view })} />,
    );
    expect(html).toMatch(
      /<details class="[^"]*outcome-reason-folded[^"]*"><summary[^>]*>reason<\/summary>/,
    );
    expect(html).not.toMatch(/<details[^>]* open/);
    expect(html).toContain("two boxes read wrongly");
  });

  it("is shown open under a view that draws nothing", () => {
    const html = renderToStaticMarkup(
      <OutcomeCard outcome={result({ view: { summary: "x", blocks: [] } })} />,
    );
    expect(html).not.toContain("<details");
  });
});
