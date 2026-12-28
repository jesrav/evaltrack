// A view is how a renderer in the user's test suite asked for a stored value
// to be shown: a summary for the table cell, and blocks for the pane. It is
// stored next to the value, in `views` on the case or the attempt, keyed by
// the field's name. This module is the one place that reads that shape.
//
// The block format is experimental. A run can hold a block type that this page
// does not know, or a known type with a field missing. Reading is lenient for
// that reason: what cannot be read becomes an `unknown` block, which the pane
// shows as data, and never an error.

import { readBinaryEnvelope, type BinaryEnvelope } from "./binaryEnvelope";
import { readDeferredEnvelope } from "./deferred";

export type ViewField =
  "inputs" | "expected_output" | "metadata" | "output" | "details";

export type BadgeTone = "neutral" | "info" | "warn";

export interface ChatMessage {
  role: string;
  content: unknown;
}

/** One step of a timeline. `kind` is free text: a page marks the kinds it
 *  knows and shows any other by its name. */
export interface Step {
  kind: string;
  title: string;
  blocks: Block[];
  collapsed: boolean;
  tokens: number | null;
  /** Seconds. */
  duration: number | null;
}

export type Block =
  | { type: "markdown"; text: string }
  | { type: "key_value"; items: { label: string; value: unknown }[] }
  | { type: "table"; columns: string[]; rows: unknown[][] }
  | { type: "code"; text: string; language: string | null }
  | { type: "chat"; messages: ChatMessage[] }
  | { type: "badge"; text: string; tone: BadgeTone }
  | { type: "section"; title: string; blocks: Block[]; collapsed: boolean }
  | { type: "steps"; steps: Step[] }
  | { type: "image"; file: BinaryEnvelope; alt: string | null }
  | { type: "file"; file: BinaryEnvelope }
  /** A block this page cannot draw. `name` is the type it claimed. */
  | { type: "unknown"; name: string | null; raw: unknown };

export interface View {
  summary: string | null;
  blocks: Block[];
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const TONES = new Set<string>(["neutral", "info", "warn"]);

// A section inside a section inside a section is a renderer's mistake or a
// cycle, and either would otherwise recurse until the stack ends.
const MAX_DEPTH = 8;

function readKnownBlock(
  raw: Record<string, unknown>,
  depth: number,
): Block | null {
  switch (raw.type) {
    case "markdown":
      return typeof raw.text === "string"
        ? { type: "markdown", text: raw.text }
        : null;
    case "code":
      return typeof raw.text === "string"
        ? {
            type: "code",
            text: raw.text,
            language: typeof raw.language === "string" ? raw.language : null,
          }
        : null;
    case "badge":
      return typeof raw.text === "string"
        ? {
            type: "badge",
            text: raw.text,
            tone:
              typeof raw.tone === "string" && TONES.has(raw.tone)
                ? (raw.tone as BadgeTone)
                : "neutral",
          }
        : null;
    case "image": {
      const file = readBinaryEnvelope(raw.file);
      if (!file) return null;
      return {
        type: "image",
        file,
        alt: typeof raw.alt === "string" ? raw.alt : null,
      };
    }
    case "file": {
      const file = readBinaryEnvelope(raw.file);
      return file ? { type: "file", file } : null;
    }
    case "key_value": {
      if (!Array.isArray(raw.items)) return null;
      const items: { label: string; value: unknown }[] = [];
      for (const item of raw.items) {
        if (!isRecord(item) || typeof item.label !== "string") return null;
        items.push({ label: item.label, value: item.value });
      }
      return { type: "key_value", items };
    }
    case "table": {
      const { columns, rows } = raw;
      if (!Array.isArray(columns) || !Array.isArray(rows)) return null;
      if (!columns.every((c): c is string => typeof c === "string"))
        return null;
      if (!rows.every((r): r is unknown[] => Array.isArray(r))) return null;
      return { type: "table", columns, rows };
    }
    case "chat": {
      if (!Array.isArray(raw.messages)) return null;
      const messages: ChatMessage[] = [];
      for (const message of raw.messages) {
        if (!isRecord(message) || typeof message.role !== "string") return null;
        messages.push({ role: message.role, content: message.content });
      }
      return { type: "chat", messages };
    }
    case "section":
      if (typeof raw.title !== "string" || !Array.isArray(raw.blocks)) {
        return null;
      }
      if (depth >= MAX_DEPTH) return null;
      return {
        type: "section",
        title: raw.title,
        blocks: raw.blocks.map((b) => readBlock(b, depth + 1)),
        collapsed: raw.collapsed === true,
      };
    case "steps": {
      if (!Array.isArray(raw.steps) || depth >= MAX_DEPTH) return null;
      const steps: Step[] = [];
      for (const step of raw.steps) {
        if (
          !isRecord(step) ||
          typeof step.kind !== "string" ||
          typeof step.title !== "string"
        ) {
          return null;
        }
        const inner = Array.isArray(step.blocks) ? step.blocks : [];
        steps.push({
          kind: step.kind,
          title: step.title,
          blocks: inner.map((b) => readBlock(b, depth + 1)),
          collapsed: step.collapsed === true,
          tokens: typeof step.tokens === "number" ? step.tokens : null,
          duration: typeof step.duration === "number" ? step.duration : null,
        });
      }
      return { type: "steps", steps };
    }
    default:
      return null;
  }
}

/** One stored block, or an `unknown` block holding it when it cannot be read. */
/** `raw` as a badge, or null when it is not one. A badge is the one block a
 *  table cell or a `key_value` value can hold, to colour a short status. */
export function readBadge(
  raw: unknown,
): Extract<Block, { type: "badge" }> | null {
  if (!isRecord(raw) || raw.type !== "badge") return null;
  const block = readBlock(raw);
  return block !== null && block.type === "badge" ? block : null;
}

export function readBlock(raw: unknown, depth = 0): Block {
  const known = isRecord(raw) ? readKnownBlock(raw, depth) : null;
  if (known) return known;
  const name = isRecord(raw) && typeof raw.type === "string" ? raw.type : null;
  return { type: "unknown", name, raw };
}

/** The view inside `value`, or null for anything else: no view, a view the
 *  server left out of the run, or one the report replaced with text. */
export function readView(value: unknown): View | null {
  if (!isRecord(value) || !Array.isArray(value.blocks)) return null;
  if (readDeferredEnvelope(value)) return null;
  return {
    summary: typeof value.summary === "string" ? value.summary : null,
    blocks: value.blocks.map((b) => readBlock(b)),
  };
}

/** The text a table cell shows in place of the value, or null to show the
 *  value. A view the server left out still gives its summary, since the
 *  envelope carries it as the preview. An empty summary counts as none. */
export function readViewSummary(value: unknown): string | null {
  const deferred = readDeferredEnvelope(value);
  if (deferred)
    return deferred.view && deferred.preview ? deferred.preview : null;
  if (!isRecord(value)) return null;
  return typeof value.summary === "string" && value.summary !== ""
    ? value.summary
    : null;
}

/** The stored view of one field, as written. Undefined when the record has
 *  none, which is every record made before views existed. */
export function viewOf(
  record: { views?: Record<string, unknown> } | null | undefined,
  field: ViewField,
): unknown {
  return record?.views?.[field];
}

/** Whether a pane has something to show for the view beside the raw value. */
export function hasBlocks(view: View | null): view is View {
  return view !== null && view.blocks.length > 0;
}
