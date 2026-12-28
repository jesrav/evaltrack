// Draws the blocks of a view. Each block type has one component, and all of
// them draw data only: no block can carry markup or script into the page.

import Markdown from "markdown-to-jsx";
import type { ComponentPropsWithoutRef } from "react";
import { formatFallbackString } from "../extract";
import { formatDuration } from "../format";
import { readBadge } from "../views";
import type { Block, ChatMessage, Step } from "../views";
import { FileView } from "./FileView";
import { JsonView } from "./JsonView";

export function BlockList({ blocks }: { blocks: Block[] }) {
  return (
    <div className="blocks">
      {blocks.map((block, i) => (
        <BlockView key={i} block={block} />
      ))}
    </div>
  );
}

function BlockView({ block }: { block: Block }) {
  switch (block.type) {
    case "markdown":
      return <MarkdownText text={block.text} />;
    case "key_value":
      return (
        <dl className="block-key-value">
          {block.items.map((item, i) => (
            <div className="block-key-value-row" key={i}>
              <dt>{item.label}</dt>
              <dd>
                <BlockValue value={item.value} />
              </dd>
            </div>
          ))}
        </dl>
      );
    case "table":
      return (
        <div className="block-table-scroll">
          <table className="block-table">
            <thead>
              <tr>
                {block.columns.map((column, i) => (
                  <th key={i}>{column}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {block.rows.map((row, r) => (
                <tr key={r}>
                  {row.map((cell, c) => (
                    <td key={c}>
                      <BlockValue value={cell} />
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    case "code":
      return (
        <div className="block-code">
          {block.language && (
            <span className="block-code-language">{block.language}</span>
          )}
          <pre>
            <code>{block.text}</code>
          </pre>
        </div>
      );
    case "chat":
      return (
        <ol className="block-chat">
          {block.messages.map((message, i) => (
            <ChatBubble key={i} message={message} />
          ))}
        </ol>
      );
    case "badge":
      return <span className={`block-badge ${block.tone}`}>{block.text}</span>;
    case "section":
      return (
        <details className="block-section" open={!block.collapsed}>
          <summary>{block.title}</summary>
          <BlockList blocks={block.blocks} />
        </details>
      );
    case "steps":
      return (
        <ol className="block-steps">
          {block.steps.map((step, i) => (
            <StepItem key={i} step={step} />
          ))}
        </ol>
      );
    case "image":
      return <FileView env={block.file} alt={block.alt} size="block" />;
    case "file":
      return <FileView env={block.file} />;
    case "unknown":
      return (
        <div className="block-unknown">
          <span className="hint">
            {block.name
              ? `This page cannot draw a "${block.name}" block. Its data:`
              : "This block could not be read. Its data:"}
          </span>
          <JsonView value={block.raw} />
        </div>
      );
  }
}

// The kinds a step is marked for. Any other kind shows by its own name.
const STEP_LABELS: Record<string, string> = {
  system: "system",
  user: "user",
  model: "model",
  thinking: "thinking",
  tool_call: "tool call",
  tool_result: "tool result",
  retry: "retry",
};

function StepItem({ step }: { step: Step }) {
  const known = step.kind in STEP_LABELS;
  const meta = [
    step.tokens !== null
      ? `${step.tokens.toLocaleString("en-US")} tokens`
      : null,
    step.duration !== null ? formatDuration(step.duration) : null,
  ].filter((part) => part !== null);
  return (
    <li className={`block-step ${known ? step.kind : "other"}`}>
      <details open={!step.collapsed}>
        <summary>
          <span className="block-step-kind">
            {STEP_LABELS[step.kind] ?? step.kind}
          </span>
          <span className="block-step-title">{step.title}</span>
          {meta.length > 0 && (
            <span className="block-step-meta">{meta.join(" · ")}</span>
          )}
        </summary>
        {step.blocks.length > 0 && <BlockList blocks={step.blocks} />}
      </details>
    </li>
  );
}

// The roles that sit on the reader's own side of a conversation. Every other
// role, a name of the user's choosing included, sits on the other side.
const OWN_ROLES = new Set(["user", "human"]);

function ChatBubble({ message }: { message: ChatMessage }) {
  const side = OWN_ROLES.has(message.role.toLowerCase()) ? "own" : "other";
  return (
    <li className={`block-chat-message ${side}`}>
      <span className="block-chat-role">{message.role}</span>
      <div className="block-chat-content">
        {typeof message.content === "string" ? (
          <MarkdownText text={message.content} />
        ) : (
          <BlockValue value={message.content} />
        )}
      </div>
    </li>
  );
}

/** A value inside a block. Text and numbers read as text, a badge is drawn
 *  as one, and any other structure keeps the tree that the raw pane gives it. */
function BlockValue({ value }: { value: unknown }) {
  if (value === null || value === undefined) {
    return <span className="json-null">—</span>;
  }
  const badge = readBadge(value);
  if (badge !== null) {
    return <span className={`block-badge ${badge.tone}`}>{badge.text}</span>;
  }
  if (typeof value === "object") return <JsonView value={value} />;
  if (typeof value === "string") return <>{value}</>;
  return <>{formatFallbackString(value)}</>;
}

// A report must open with no network, and its CSP refuses a remote image. So
// only an image that is inside the document is drawn, and any other shows as
// its description.
function MarkdownImage({ src, alt }: ComponentPropsWithoutRef<"img">) {
  if (typeof src === "string" && src.startsWith("data:image/")) {
    return <img className="block-markdown-image" src={src} alt={alt ?? ""} />;
  }
  return (
    <span className="block-markdown-noimage">
      [image: {alt || "not shown"}]
    </span>
  );
}

function MarkdownLink({ href, children }: ComponentPropsWithoutRef<"a">) {
  return (
    <a href={href} target="_blank" rel="noreferrer noopener">
      {children}
    </a>
  );
}

// `disableParsingRawHTML` makes a tag in the text show as text. The library
// builds React elements and never sets inner HTML, so nothing in the text runs.
const MARKDOWN_OPTIONS = {
  disableParsingRawHTML: true,
  forceBlock: true,
  overrides: { img: MarkdownImage, a: MarkdownLink },
} as const;

function MarkdownText({ text }: { text: string }) {
  return (
    <div className="block-markdown">
      <Markdown options={MARKDOWN_OPTIONS}>{text}</Markdown>
    </div>
  );
}
