import { useSyncExternalStore } from "react";

// Which API answers came from the service worker's saved copy (offline or server down)
// instead of the network. The banner uses this so the map never looks fresher than it is.
// Per request path: the time the copy was saved ("" if unknown), or null when it was live.
const savedAt = new Map<string, string | null>();
const listeners = new Set<() => void>();
let snapshot: string | null = null;

function update() {
  const saved = [...savedAt.values()].filter((t): t is string => t !== null);
  // Oldest copy in use (a "" = unknown time sorts first, which is the cautious choice).
  const next = saved.length ? saved.sort()[0] : null;
  if (next !== snapshot) {
    snapshot = next;
    listeners.forEach((l) => l());
  }
}

export function reportResponse(path: string, fromCacheHeader: string | null) {
  savedAt.set(path, fromCacheHeader);
  update();
}

/** When the saved data on screen was saved ("" = unknown), or null if everything is live. */
export function useSavedDataTime(): string | null {
  return useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => snapshot,
  );
}
