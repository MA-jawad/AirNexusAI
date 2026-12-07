import type { RouteKind } from "../api/types";
import { tr } from "../i18n";

export type { RouteKind };

// Route colours (fastest green, cleanest blue, balanced orange), darker than the AQI greens
// and oranges so lines don't read as AQI categories; each line has a white casing and a
// label in the panel, so colour is never the only cue.
export const ROUTE_STYLES: Record<RouteKind, { name: string; color: string; hint: string }> = {
  fastest: { name: "Fastest", color: "#15803d", hint: "least travel time" },
  balanced: { name: "Balanced", color: "#ea580c", hint: "time vs. clean air, set below" },
  cleanest: { name: "Cleanest", color: "#1d4ed8", hint: "cleanest air along the way" },
};
export const ROUTE_ORDER: RouteKind[] = ["fastest", "balanced", "cleanest"];

/** "7 h 54 min" / "45 min". */
export function durationText(minutes: number): string {
  const total = Math.round(minutes); // whole minutes first: 59.7 is "1 h 0 min", not "60 min"
  const h = Math.floor(total / 60);
  const m = total - h * 60;
  return h > 0 ? tr("time.hmin", { h, m }) : tr("time.min", { m });
}

/** "Fastest" / "Balanced" / "Cleanest" in the current language. */
export function kindName(kind: RouteKind): string {
  return tr(`kind.${kind}`);
}


/** The route a kind is drawn as: balanced/cleanest may be "the same roads as" another. */
export function canonicalKind(plan: { [k in RouteKind]: { same_as?: RouteKind | null } }, kind: RouteKind): RouteKind {
  const same = plan[kind].same_as;
  return same && same !== kind ? canonicalKind(plan, same) : kind;
}

/** The distinct roads of a plan, each with the kinds that chose it (in ROUTE_ORDER):
 *  [["fastest","balanced","cleanest"]] when all three are the same road. */
export function routeGroups(plan: { [k in RouteKind]: { same_as?: RouteKind | null } }): RouteKind[][] {
  const groups = new Map<RouteKind, RouteKind[]>();
  for (const kind of ROUTE_ORDER) {
    const c = canonicalKind(plan, kind);
    groups.set(c, [...(groups.get(c) ?? []), kind]);
  }
  return [...groups.values()];
}

/** "Fastest = Cleanest" for a road chosen by several kinds. */
export function groupName(kinds: RouteKind[]): string {
  return kinds.map(kindName).join(" = ");
}
