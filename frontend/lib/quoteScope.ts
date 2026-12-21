// The "when this insurer opens" setting, as the admin screen edits it: a table of cover types per kind of vehicle.
// The rules (what each group means, what happens with no setting) live on the server in
// backend/app/services/provider_scope.py; this mirrors its names so the two always speak the same language.

export const VEHICLE_GROUPS = [
  { key: "private", label: "Private", hint: "Private cars" },
  { key: "commercial", label: "Commercial", hint: "Goods vehicles, prime movers, commercial hybrids" },
  { key: "psv", label: "PSV", hint: "Taxis, matatus and buses, tuk-tuks, tour vehicles" },
  { key: "specialised", label: "Specialised vehicles", hint: "School buses, motorcycles, tractors, driving schools, motor trade" },
] as const;

export const COVER_TYPES = [
  { key: "comprehensive", label: "Comprehensive", hint: "" },
  { key: "tpo", label: "Third party", hint: "Includes third party, fire & theft" },
] as const;

export type VehicleGroupKey = (typeof VEHICLE_GROUPS)[number]["key"];
export type CoverTypeKey = (typeof COVER_TYPES)[number]["key"];

/** What the server stores and returns. null = no restriction (the insurer opens for everything). */
export type OpenFor = Partial<Record<VehicleGroupKey, CoverTypeKey[]>> | null;

/** One tick box per (kind of vehicle, cover type). */
export type Grid = Record<VehicleGroupKey, Record<CoverTypeKey, boolean>>;

function filled(value: (group: VehicleGroupKey, cover: CoverTypeKey) => boolean): Grid {
  const grid = {} as Grid;
  for (const g of VEHICLE_GROUPS) {
    grid[g.key] = {} as Record<CoverTypeKey, boolean>;
    for (const c of COVER_TYPES) grid[g.key][c.key] = value(g.key, c.key);
  }
  return grid;
}

export const everythingOpen = (): Grid => filled(() => true);

export function gridFromServer(openFor: OpenFor | undefined): Grid {
  // no setting (or an empty one, which the server also reads as "no restriction") = open for everything
  if (!openFor || Object.keys(openFor).length === 0) return everythingOpen();
  return filled((group, cover) => (openFor[group] ?? []).includes(cover));
}

export function tickedCount(grid: Grid): number {
  return VEHICLE_GROUPS.reduce((n, g) => n + COVER_TYPES.filter((c) => grid[g.key][c.key]).length, 0);
}

/** What to send to the server. Everything ticked is the same as no restriction, so that is sent as null. */
export function openForFromGrid(grid: Grid): OpenFor {
  if (tickedCount(grid) === VEHICLE_GROUPS.length * COVER_TYPES.length) return null;
  const openFor: Partial<Record<VehicleGroupKey, CoverTypeKey[]>> = {};
  for (const g of VEHICLE_GROUPS) {
    const covers = COVER_TYPES.filter((c) => grid[g.key][c.key]).map((c) => c.key);
    if (covers.length > 0) openFor[g.key] = covers;
  }
  return openFor;
}

export function sameGrid(a: Grid, b: Grid): boolean {
  return VEHICLE_GROUPS.every((g) => COVER_TYPES.every((c) => a[g.key][c.key] === b[g.key][c.key]));
}

// ---- one-click starting points (the admin can still adjust any box before saving) ----

export const PRESETS: { label: string; grid: () => Grid }[] = [
  { label: "Open for everything", grid: everythingOpen },
  { label: "PSV or third party only", grid: () => filled((group, cover) => group === "psv" || cover === "tpo") },
  { label: "Third party only", grid: () => filled((_group, cover) => cover === "tpo") },
];

// ---- the setting in plain words ----

const COVER_WORDS: Record<string, string> = {
  "comprehensive,tpo": "comprehensive and third party",
  comprehensive: "comprehensive only",
  tpo: "third party only",
};

const listOf = (items: string[]) => (items.length <= 1 ? items.join("") : `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`);

/** "PSV: comprehensive and third party. Private, Commercial and Specialised vehicles: third party only." */
export function describe(grid: Grid): string {
  const total = tickedCount(grid);
  if (total === VEHICLE_GROUPS.length * COVER_TYPES.length) return "Open for every request.";
  if (total === 0) return "Not open for anything - no customer would see this insurer.";

  const bySignature = new Map<string, string[]>();
  for (const g of VEHICLE_GROUPS) {
    const covers = COVER_TYPES.filter((c) => grid[g.key][c.key]).map((c) => c.key);
    if (covers.length === 0) continue;
    const signature = covers.join(",");
    bySignature.set(signature, [...(bySignature.get(signature) ?? []), g.label]);
  }
  const closed = VEHICLE_GROUPS.filter((g) => COVER_TYPES.every((c) => !grid[g.key][c.key])).map((g) => g.label);
  // the broadest permission first ("comprehensive and third party" before "third party only")
  const ordered = [...bySignature.entries()].sort(([a], [b]) => b.split(",").length - a.split(",").length || a.localeCompare(b));
  const parts = ordered.map(([signature, groups]) => `${listOf(groups)}: ${COVER_WORDS[signature]}.`);
  if (closed.length > 0) parts.push(`Never open for ${listOf(closed)}.`);
  return parts.join(" ");
}
