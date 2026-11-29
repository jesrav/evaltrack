// The one shape inside an evaluator result's `details` that the dashboard
// reads: `items`, one entry per thing the evaluator judged.
//
//   { "items": [{ "status": "missing", "ok": false, "expected": "…" }, …] }
//
// `status` names what happened to the item, in the evaluator's own words. `ok`
// says whether that counts against the result, and an item without it counts
// neither way. Every other key is a column. Anything that does not fit is left
// to the plain JSON view, so `details` stays the runner's own.

export type ItemTone = "fail" | "neutral" | "pass";

export interface ResultItem {
  status: string;
  tone: ItemTone;
  /** The item's columns, as text. */
  cells: Record<string, string>;
}

export interface StatusCount {
  status: string;
  tone: ItemTone;
  count: number;
}

export interface ResultItems {
  /** Failures first, passes last, otherwise in the order recorded. */
  items: ResultItem[];
  /** Column names, in the order the items first use them. */
  columns: string[];
  /** One entry per status, in the order of `items`. */
  counts: StatusCount[];
}

const TONE_ORDER: Record<ItemTone, number> = { fail: 0, neutral: 1, pass: 2 };

// Not columns: `status` has its own, and `ok` shows as the row's tone.
const RESERVED = new Set(["status", "ok"]);

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function toneOf(ok: unknown): ItemTone {
  if (ok === false) return "fail";
  return ok === true ? "pass" : "neutral";
}

function cellText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

/** The items in a result's details, or null when it carries none the table can
 *  show. One malformed entry makes the whole list opaque, since a table that
 *  silently leaves a row out misreports what the evaluator judged. */
export function readResultItems(details: unknown): ResultItems | null {
  if (!isRecord(details)) return null;
  const raw = details.items;
  if (!Array.isArray(raw) || raw.length === 0) return null;
  const items: ResultItem[] = [];
  const columns: string[] = [];
  for (const entry of raw) {
    if (!isRecord(entry) || typeof entry.status !== "string") return null;
    const cells: Record<string, string> = {};
    for (const [key, value] of Object.entries(entry)) {
      if (RESERVED.has(key)) continue;
      if (!columns.includes(key)) columns.push(key);
      cells[key] = cellText(value);
    }
    items.push({ status: entry.status, tone: toneOf(entry.ok), cells });
  }
  // Array.prototype.sort is stable, so recorded order survives within a tone.
  items.sort((a, b) => TONE_ORDER[a.tone] - TONE_ORDER[b.tone]);
  return { items, columns, counts: countStatuses(items) };
}

function countStatuses(items: ResultItem[]): StatusCount[] {
  const counts = new Map<string, StatusCount>();
  for (const item of items) {
    const seen = counts.get(item.status);
    if (seen) {
      seen.count += 1;
      // One colour cannot stand for a status whose items fared differently.
      if (seen.tone !== item.tone) seen.tone = "neutral";
    } else {
      counts.set(item.status, {
        status: item.status,
        tone: item.tone,
        count: 1,
      });
    }
  }
  return [...counts.values()];
}

/** The items of one status, or all of them for null. */
export function itemsWithStatus(
  items: ResultItem[],
  status: string | null,
): ResultItem[] {
  return status === null ? items : items.filter((i) => i.status === status);
}

/** The details the items table does not show, for the plain view under it. */
export function detailsBesideItems(
  details: Record<string, unknown>,
): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(details).filter(([key]) => key !== "items"),
  );
}
