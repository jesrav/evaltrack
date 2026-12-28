import type { CaseSectionId } from "./caseSections";

const STORAGE_KEY = "evaltrack-collapsed-sections";

/** Where the collapsed sections are remembered between cases and visits. */
export interface CollapsedStore {
  read(): string | null;
  write(value: string): void;
}

const browserStore: CollapsedStore = {
  read: () => localStorage.getItem(STORAGE_KEY),
  write: (value) => localStorage.setItem(STORAGE_KEY, value),
};

/** The sections the reader last left collapsed. Empty when nothing is
 *  remembered, or when the browser blocks site data and throws on the access. */
export function readCollapsed(
  store: CollapsedStore = browserStore,
): ReadonlySet<CaseSectionId> {
  try {
    const stored: unknown = JSON.parse(store.read() ?? "[]");
    return new Set(
      Array.isArray(stored)
        ? stored.filter((id): id is CaseSectionId => typeof id === "string")
        : [],
    );
  } catch {
    return new Set();
  }
}

/** `collapsed` with `section` flipped, remembered if the browser allows it. */
export function toggleCollapsed(
  collapsed: ReadonlySet<CaseSectionId>,
  section: CaseSectionId,
  store: CollapsedStore = browserStore,
): ReadonlySet<CaseSectionId> {
  const next = new Set(collapsed);
  if (!next.delete(section)) next.add(section);
  try {
    store.write(JSON.stringify([...next]));
  } catch {
    // Blocked storage loses the memory and nothing else.
  }
  return next;
}

/** Whether to show `section` collapsed. A section the pane was opened on
 *  stays open, since the reader asked to see something in it. */
export function isCollapsed(
  collapsed: ReadonlySet<CaseSectionId>,
  section: CaseSectionId,
  anchor: string | null,
): boolean {
  const focused = anchor === section || anchor?.startsWith(`${section}:`);
  return collapsed.has(section) && !focused;
}
