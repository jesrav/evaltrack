import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { EvaluatorList } from "./EvaluatorList";
import type { EvaluatorResult } from "../types";

function scores(result: object): string {
  return renderToStaticMarkup(
    <EvaluatorList
      kind="score"
      results={{ Bound: result as unknown as EvaluatorResult }}
      onOpenCase={() => {}}
    />,
  );
}

const reason = "1.5 m: read as not_checkable, expected within";

describe("the line under a score", () => {
  it("is the reason of a result with no view", () => {
    expect(scores({ value: 0.2, reason })).toContain("1.5 m: read as");
  });

  it("is the summary of the result's view, in place of the reason", () => {
    const html = scores({
      value: 0.2,
      reason,
      view: { summary: "4 faults", blocks: [] },
    });
    expect(html).toContain("4 faults");
    expect(html).not.toContain("1.5 m: read as");
  });

  it("is the reason when the view has no summary", () => {
    const html = scores({
      value: 0.2,
      reason,
      view: { summary: null, blocks: [] },
    });
    expect(html).toContain("1.5 m: read as");
  });
});
