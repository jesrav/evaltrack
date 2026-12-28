// Where a page gets the content of a stored file. The dashboard asks its
// server, and a report holds the files it was written with. The pieces that
// draw a file read the source from context, so neither knows which page it
// is on.

import { createContext } from "react";
import type { BinaryEnvelope } from "./binaryEnvelope";

/** The address of a file's content, or null when the page has none for it. */
export type FileUrlResolver = (env: BinaryEnvelope) => string | null;

/** No page holds a file unless it says so. */
export const FileUrlContext = createContext<FileUrlResolver>(() => null);

/** The dashboard's source. The server finds the file by its hash alone, in
 *  whichever repository holds it. */
export function resolveFromServer(env: BinaryEnvelope): string | null {
  if (!env.stored) return null;
  const query = env.name ? `?${new URLSearchParams({ name: env.name })}` : "";
  return `/api/files/${encodeURIComponent(env.sha256)}${query}`;
}

/** A report's source: the `data:` URLs it embeds, by hash. */
export function resolveFromEmbedded(
  files: Record<string, string> | null | undefined,
): FileUrlResolver {
  return (env) => files?.[env.sha256] ?? null;
}
