// The items an evaluator judged, one row each, for an evaluator whose score is
// about a set: which of the expected rules were found, which returned values
// were invented. The counts above the table are also its filter.

import { useState } from "react";

import { itemsWithStatus } from "../resultItems";
import type { ItemTone, ResultItems } from "../resultItems";
import { TableScroll } from "./TableScroll";

const PILL_TONE: Record<ItemTone, string> = {
  fail: "fail",
  pass: "pass",
  neutral: "missing",
};

export function ItemsTable({ items }: { items: ResultItems }) {
  const [status, setStatus] = useState<string | null>(null);
  // An attempt switch can swap in items that lack the chosen status. Showing
  // them all then beats an empty table under a filter with no button.
  const chosen = items.counts.some((c) => c.status === status) ? status : null;
  const shown = itemsWithStatus(items.items, chosen);
  return (
    <div className="result-items">
      <div className="result-items-counts">
        {items.counts.map((c) => (
          <button
            key={c.status}
            type="button"
            className={`filter-toggle ${c.status === chosen ? "active" : ""}`}
            aria-pressed={c.status === chosen}
            onClick={() => setStatus(c.status === chosen ? null : c.status)}
          >
            <span className={`result-items-dot ${c.tone}`} aria-hidden="true" />
            {c.status} {c.count}
          </button>
        ))}
      </div>
      <TableScroll>
        <table className="result-items-table">
          <thead>
            <tr>
              <th>status</th>
              {items.columns.map((column) => (
                <th key={column}>{column}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {shown.map((item, index) => (
              <tr key={index}>
                <td>
                  <span className={`pill ${PILL_TONE[item.tone]}`}>
                    {item.status}
                  </span>
                </td>
                {items.columns.map((column) => (
                  <td key={column}>{item.cells[column] ?? ""}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </TableScroll>
    </div>
  );
}
