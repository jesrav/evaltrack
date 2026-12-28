// The stored form of a binary payload. A run records bytes it cannot store as
// UTF-8 text as `{"$binary": {"sha256": ..., "size": ...}}`. A fingerprint
// supports display and diffing by hash equality, where raw content supports
// neither. This module is the one place the dashboard gives that shape meaning.
//
// A fingerprint can also name the file's media type and its name, and say that
// the content is stored apart from the run, under the hash. A page can then
// show an image or offer the file. A run from before files were stored has
// none of the three, and shows as the chip it always was.

import { formatBytes } from "./format";

export interface BinaryEnvelope {
  sha256: string;
  size: number;
  /** For example "image/png". Null when the run does not say. */
  mediaType: string | null;
  name: string | null;
  /** Whether the content was stored when the run was recorded. */
  stored: boolean;
}

/** The fingerprint inside `value`, or null for anything else.
 *
 *  Strict on the outer shape. Only an object whose single key is `$binary`
 *  counts, so user data that carries a `$binary` field among others never
 *  renders as binary. The inner object can grow extra fields without breaking
 *  detection. */
export function readBinaryEnvelope(value: unknown): BinaryEnvelope | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return null;
  }
  const keys = Object.keys(value);
  if (keys.length !== 1 || keys[0] !== "$binary") return null;
  const inner = (value as Record<string, unknown>)["$binary"];
  if (typeof inner !== "object" || inner === null || Array.isArray(inner)) {
    return null;
  }
  const { sha256, size, media_type, name, stored } = inner as Record<
    string,
    unknown
  >;
  if (typeof sha256 !== "string" || typeof size !== "number") return null;
  return {
    sha256,
    size,
    mediaType: typeof media_type === "string" ? media_type : null,
    name: typeof name === "string" ? name : null,
    stored: stored === true,
  };
}

/** Whether two values are fingerprints of the same content. The hash and the
 *  size decide, so a file that one run stored and another only fingerprinted
 *  is no change. */
export function sameBinaryContent(a: unknown, b: unknown): boolean {
  const ea = readBinaryEnvelope(a);
  const eb = readBinaryEnvelope(b);
  return (
    ea !== null && eb !== null && ea.sha256 === eb.sha256 && ea.size === eb.size
  );
}

// The types a page draws as an image. Every other file is a download. Keep
// the same as `INLINE_IMAGE_TYPES` in the backend, which serves only these
// with an image type.
const IMAGE_TYPES = new Set([
  "image/png",
  "image/jpeg",
  "image/gif",
  "image/webp",
]);

export function isImage(env: BinaryEnvelope): boolean {
  return env.mediaType !== null && IMAGE_TYPES.has(env.mediaType);
}

// Long enough to tell a handful of payloads apart at a glance. The full hash
// stays in the raw value for anything stronger.
const HASH_PREFIX = 4;

/** Chip label for a fingerprint, for example "binary · 1.2 MB · a3f9…". A
 *  file with a name or a type shows those in place of "binary". */
export function formatBinaryLabel(env: BinaryEnvelope): string {
  const what = [env.name, env.mediaType].filter((part) => part !== null);
  const head = what.length > 0 ? what.join(" · ") : "binary";
  return `${head} · ${formatBytes(env.size)} · ${env.sha256.slice(0, HASH_PREFIX)}…`;
}
