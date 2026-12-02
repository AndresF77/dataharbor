import type { LineageRelated } from "../api/types";

export const LINEAGE_DEPTHS = [1, 2, 3, 5, 10] as const;
export const DEFAULT_DEPTH = 3;

/** `?depth=` from the URL, if it is one of the offered depths; otherwise the default. */
export function parseDepth(raw: string | null): number {
  const value = Number(raw);
  return (LINEAGE_DEPTHS as readonly number[]).includes(value) ? value : DEFAULT_DEPTH;
}

export interface DistanceGroup {
  distance: number;
  items: LineageRelated[];
}

/** Related datasets grouped by distance (nearest first), names sorted inside each group. */
export function groupByDistance(related: readonly LineageRelated[]): DistanceGroup[] {
  const groups = new Map<number, LineageRelated[]>();
  for (const item of related) {
    const list = groups.get(item.distance) ?? [];
    list.push(item);
    groups.set(item.distance, list);
  }
  return [...groups.entries()]
    .sort(([a], [b]) => a - b)
    .map(([distance, items]) => ({
      distance,
      items: [...items].sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0)),
    }));
}

export function distanceLabel(distance: number): string {
  return distance === 1 ? "Direct" : `${distance} steps away`;
}
