import { describe, it, expect } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { readBlock } from "../views";
import { BlockList } from "./BlockView";

function render(...raw: unknown[]): string {
  return renderToStaticMarkup(
    <BlockList blocks={raw.map((block) => readBlock(block))} />,
  );
}

const markdown = (text: string) => ({ type: "markdown", text });

describe("a markdown block", () => {
  it("draws markdown as elements", () => {
    const html = render(markdown("# Title\n\nSome **bold** text."));
    expect(html).toContain("<strong>bold</strong>");
    expect(html).toMatch(/<h1[^>]*>Title<\/h1>/);
  });

  // The text comes from a model or from a user's data, and the report's CSP
  // is the only other thing between it and the page.
  it("shows raw HTML as text and never as an element", () => {
    const html = render(
      markdown(
        'before <script>alert(1)</script> <img src=x onerror="alert(2)"> after',
      ),
    );
    expect(html).not.toContain("<script");
    expect(html).not.toContain("<img");
    expect(html).toContain("&lt;script&gt;");
  });

  it("does not load an image from the web", () => {
    const html = render(markdown("![a chart](https://example.com/chart.png)"));
    expect(html).not.toContain("<img");
    expect(html).not.toContain("example.com");
    expect(html).toContain("[image: a chart]");
  });

  it("draws an image that is inside the document", () => {
    const html = render(markdown("![dot](data:image/png;base64,iVBORw0KGgo=)"));
    expect(html).toContain('src="data:image/png;base64,iVBORw0KGgo="');
  });

  it("drops the address of a link that would run script", () => {
    const html = render(markdown("[click](javascript:alert(1))"));
    expect(html).not.toContain("javascript:");
  });

  it("opens a link in a new tab without handing over the opener", () => {
    const html = render(markdown("[docs](https://example.com/docs)"));
    expect(html).toContain('href="https://example.com/docs"');
    expect(html).toContain('rel="noreferrer noopener"');
  });
});

describe("the other blocks", () => {
  it("draws a key_value block as a list of labels and values", () => {
    const html = render({
      type: "key_value",
      items: [{ label: "Plan", value: "pro" }],
    });
    expect(html).toContain("<dt>Plan</dt>");
    expect(html).toContain("<dd>pro</dd>");
  });

  it("draws markup in a value as text", () => {
    const html = render({
      type: "table",
      columns: ["<b>col</b>"],
      rows: [["<i>cell</i>"]],
    });
    expect(html).toContain("&lt;b&gt;col&lt;/b&gt;");
    expect(html).toContain("&lt;i&gt;cell&lt;/i&gt;");
  });

  it("puts the user's messages on their own side of a chat", () => {
    const html = render({
      type: "chat",
      messages: [
        { role: "user", content: "hi" },
        { role: "assistant", content: "hello" },
      ],
    });
    expect(html).toMatch(/block-chat-message own.*hi/s);
    expect(html).toMatch(/block-chat-message other.*hello/s);
  });

  it("draws a badge in a table cell or a value as a badge", () => {
    const status = { type: "badge", text: "exceeds", tone: "warn" };
    const html = render(
      { type: "table", columns: ["status"], rows: [[status]] },
      { type: "key_value", items: [{ label: "Status", value: status }] },
    );
    expect(
      html.match(/<span class="block-badge warn">exceeds<\/span>/g),
    ).toHaveLength(2);
    expect(html).not.toContain("json-");
  });

  it("keeps showing any other structure in a cell as a tree", () => {
    const html = render({
      type: "table",
      columns: ["value"],
      rows: [[{ type: "markdown", text: "# no" }]],
    });
    expect(html).not.toContain("<h1");
    expect(html).toContain("markdown");
  });

  it("starts a collapsed section folded", () => {
    const open = render({ type: "section", title: "T", blocks: [] });
    const folded = render({
      type: "section",
      title: "T",
      blocks: [],
      collapsed: true,
    });
    expect(open).toContain("<details");
    expect(open).toContain("open");
    expect(folded).not.toContain("open");
  });

  it("draws a timeline with a folded step folded and its tokens beside it", () => {
    const html = render({
      type: "steps",
      steps: [
        { kind: "user", title: "User prompt", blocks: [markdown("hi")] },
        {
          kind: "tool_call",
          title: "search(q)",
          blocks: [],
          collapsed: true,
          tokens: 1200,
        },
        { kind: "handoff", title: "To billing" },
      ],
    });
    expect(html).toMatch(/block-step user"><details open/);
    expect(html).toMatch(/block-step tool_call"><details>/);
    expect(html).toContain("1,200 tokens");
    expect(html).toMatch(/block-step other.*handoff.*To billing/s);
  });

  it("names a block type it cannot draw and shows its data", () => {
    const html = render({ type: "hologram", depth: 3 });
    expect(html).toContain("hologram");
    expect(html).toContain("depth");
  });
});
