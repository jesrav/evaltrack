import { describe, it, expect } from "vitest";

import {
  readBinaryEnvelope,
  formatBinaryLabel,
  isImage,
  type BinaryEnvelope,
} from "./binaryEnvelope";
import { resolveFromEmbedded, resolveFromServer } from "./files";
import { readBlock } from "./views";
import { diffRuns } from "./diff";
import { buildAttempt, buildCaseResult, buildRun } from "./test-support";

const SHA = "a3f9" + "0".repeat(60);

const envelope = (sha256 = SHA, size = 10) => ({ $binary: { sha256, size } });

const read = (over: Partial<BinaryEnvelope> = {}): BinaryEnvelope => ({
  sha256: SHA,
  size: 10,
  mediaType: null,
  name: null,
  stored: false,
  ...over,
});

// Detection must be exact. A false positive replaces a user's real value with
// a "binary" chip, which is worse than showing a raw envelope object.
describe("readBinaryEnvelope", () => {
  it("matches the recorded fingerprint shape", () => {
    expect(readBinaryEnvelope(envelope())).toEqual(read());
  });

  it("reads what a run says of a stored file", () => {
    expect(
      readBinaryEnvelope({
        $binary: {
          sha256: SHA,
          size: 10,
          media_type: "image/png",
          name: "chart.png",
          stored: true,
        },
      }),
    ).toEqual(
      read({ mediaType: "image/png", name: "chart.png", stored: true }),
    );
  });

  it("takes only a true `stored` as stored", () => {
    expect(
      readBinaryEnvelope({ $binary: { sha256: SHA, size: 10, stored: "yes" } }),
    ).toEqual(read());
  });

  it("tolerates extra fields inside the envelope, so the format can grow", () => {
    expect(
      readBinaryEnvelope({
        $binary: { sha256: SHA, size: 10, mime: "image/png" },
      }),
    ).toEqual(read());
  });

  it("refuses user data that merely carries a $binary key among others", () => {
    expect(
      readBinaryEnvelope({ $binary: { sha256: SHA, size: 1 }, note: "hi" }),
    ).toBe(null);
  });

  it("refuses wrong types inside the envelope", () => {
    expect(readBinaryEnvelope({ $binary: { sha256: 7, size: 1 } })).toBe(null);
    expect(readBinaryEnvelope({ $binary: { sha256: SHA, size: "1" } })).toBe(
      null,
    );
    expect(readBinaryEnvelope({ $binary: { sha256: SHA } })).toBe(null);
    expect(readBinaryEnvelope({ $binary: "a3f9" })).toBe(null);
    expect(readBinaryEnvelope({ $binary: null })).toBe(null);
    expect(readBinaryEnvelope({ $binary: [SHA, 1] })).toBe(null);
  });

  it("refuses non-envelope values outright", () => {
    expect(readBinaryEnvelope(null)).toBe(null);
    expect(readBinaryEnvelope(undefined)).toBe(null);
    expect(readBinaryEnvelope("$binary")).toBe(null);
    expect(readBinaryEnvelope([envelope()])).toBe(null);
    expect(readBinaryEnvelope({ data: envelope() })).toBe(null);
  });
});

describe("formatBinaryLabel", () => {
  it("names what is known: size and a short hash prefix", () => {
    expect(formatBinaryLabel(read())).toBe("binary · 10 B · a3f9…");
    expect(formatBinaryLabel(read({ size: 1258291 }))).toBe(
      "binary · 1.2 MB · a3f9…",
    );
  });

  it("names a file by its name and type when the run has them", () => {
    expect(
      formatBinaryLabel(read({ name: "q3.pdf", mediaType: "application/pdf" })),
    ).toBe("q3.pdf · application/pdf · 10 B · a3f9…");
  });
});

describe("isImage", () => {
  it("is true only for the types a page draws", () => {
    expect(isImage(read({ mediaType: "image/png" }))).toBe(true);
    // An SVG can carry script, so it is a download.
    expect(isImage(read({ mediaType: "image/svg+xml" }))).toBe(false);
    expect(isImage(read())).toBe(false);
  });
});

describe("where a page gets a file", () => {
  it("asks the server only for a file the run stored", () => {
    expect(resolveFromServer(read())).toBe(null);
    expect(resolveFromServer(read({ stored: true }))).toBe(`/api/files/${SHA}`);
    expect(resolveFromServer(read({ stored: true, name: "a b.pdf" }))).toBe(
      `/api/files/${SHA}?name=a+b.pdf`,
    );
  });

  it("finds an embedded file by its hash", () => {
    const resolve = resolveFromEmbedded({ [SHA]: "data:image/png;base64,AA" });
    expect(resolve(read({ stored: true }))).toBe("data:image/png;base64,AA");
    expect(resolve(read({ sha256: "ff", stored: true }))).toBe(null);
    expect(resolveFromEmbedded(undefined)(read({ stored: true }))).toBe(null);
  });
});

describe("image and file blocks", () => {
  it("reads an image block with its file and alt text", () => {
    expect(
      readBlock({ type: "image", file: envelope(), alt: "the chart" }),
    ).toEqual({ type: "image", file: read(), alt: "the chart" });
  });

  it("reads a file block", () => {
    expect(readBlock({ type: "file", file: envelope() })).toEqual({
      type: "file",
      file: read(),
    });
  });

  it("shows a block whose file is no fingerprint as data", () => {
    expect(readBlock({ type: "image", file: "chart.png" })?.type).toBe(
      "unknown",
    );
  });
});

// The run diff compares values structurally, so two fingerprints are equal
// exactly when their full hashes are. Tested because hash equality is the one
// diff signal a content-free record offers.
describe("fingerprints in a run diff", () => {
  const runWithOutput = (id: string, output: unknown) =>
    buildRun(id, {
      t: {
        outcome: "passed",
        cases: {
          c: buildCaseResult({ attempts: [buildAttempt(true, { output })] }),
        },
      },
    });

  it("reads equal hashes as unchanged", () => {
    const diff = diffRuns(
      runWithOutput("a", envelope()),
      runWithOutput("b", envelope()),
    );
    const row = diff.tests[0]!.cases[0]!;
    expect(row.outputChanged).toBe(false);
    expect(row.changed).toBe(false);
  });

  it("reads different hashes as a change", () => {
    const diff = diffRuns(
      runWithOutput("a", envelope()),
      runWithOutput("b", envelope("ff01" + "0".repeat(60))),
    );
    const row = diff.tests[0]!.cases[0]!;
    expect(row.outputChanged).toBe(true);
    expect(row.changed).toBe(true);
  });

  it("reads the same content as unchanged when only one run stored it", () => {
    const stored = {
      $binary: { sha256: SHA, size: 10, stored: true, name: "a.png" },
    };
    const diff = diffRuns(
      runWithOutput("a", envelope()),
      runWithOutput("b", { image: stored }),
    );
    expect(diff.tests[0]!.cases[0]!.outputChanged).toBe(true);
    const same = diffRuns(
      runWithOutput("a", { image: envelope() }),
      runWithOutput("b", { image: stored }),
    );
    expect(same.tests[0]!.cases[0]!.outputChanged).toBe(false);
  });

  it("reads a size change under the same hash as a change", () => {
    // Hash collisions aside, this only happens to corrupt data. It must not
    // show as "unchanged" just because the hash matched.
    const diff = diffRuns(
      runWithOutput("a", envelope(SHA, 10)),
      runWithOutput("b", envelope(SHA, 11)),
    );
    expect(diff.tests[0]!.cases[0]!.outputChanged).toBe(true);
  });
});
