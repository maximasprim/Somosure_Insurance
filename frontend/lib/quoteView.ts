// How the quote comparison page is sorted and filtered. Pure functions, no React, so the rules sit in one place
// and can be tested on their own.
//
// Two rules keep the page calm while someone is choosing:
//  1. Sorting and the budget use the price of the COVER ITSELF, before any add-on the customer has ticked. Ticking
//     an add-on changes what a card shows, so if the order or the budget followed it, the card under the customer's
//     finger would jump to another position or vanish from the list.
//  2. The same goes for the facts used by the filters: they are read from the quote itself and never change when
//     something is ticked, or when new prices come back for the same insurers.

import { livePrice, optionsOf } from "@/lib/quotePricing";
import type { ExcessLine, NormalizedQuote } from "@/lib/types";

// ---- small readers shared with the quote cards (one definition, so a card and a filter never disagree) ----

/** Third Party Only: one standard price, nothing to tick, paid a month at a time with a one-month sticker each time. */
export function isTpo(q: NormalizedQuote): boolean {
  return q.provider_metadata?.cover_type === "tpo";
}

export function excessesOf(q: NormalizedQuote): ExcessLine[] {
  const raw = (q.deductibles as { excesses?: unknown }).excesses;
  return Array.isArray(raw) ? (raw as ExcessLine[]).filter((e) => e && typeof e.label === "string") : [];
}

/** A text field from the quote, only when it really is a non-empty string. */
export function textOf(source: unknown, key: string): string | null {
  const value = (source as Record<string, unknown> | null | undefined)?.[key];
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** Nothing to show about excess or included benefits (the card says so plainly instead of leaving a gap). */
export function lacksDetails(q: NormalizedQuote): boolean {
  const freeBenefits = q.coverage.free_benefits ?? [];
  return !q.is_mock && freeBenefits.length === 0 && excessesOf(q).length === 0 && !textOf(q.deductibles, "excess");
}

// ---- the facts a quote is sorted and filtered by ----

/** The quote's price with none of the optional add-ons, whatever is ticked right now. */
export function basePriceOf(q: NormalizedQuote): number {
  const total = Number(q.total);
  if (!optionsOf(q).some((o) => o.selected)) return total; // nothing extra priced in: the server's figure is the cover's price
  const bare = livePrice(q, new Set());
  return bare ? Number(bare.total) : total;
}

export type FeatureKey = "excess_protector" | "instalments" | "add_ons" | "details_listed";

export const FEATURE_LABELS: Record<FeatureKey, string> = {
  excess_protector: "Excess protector offered",
  instalments: "Pay in instalments",
  add_ons: "Add-ons you can tick",
  details_listed: "Excess & benefits listed",
};

// Add-ons and excess protectors are only offered as tick boxes when the page can re-price (and never on Third Party Only).
const NEEDS_CUSTOMISING: FeatureKey[] = ["excess_protector", "add_ons"];

export function hasFeature(q: NormalizedQuote, feature: FeatureKey): boolean {
  switch (feature) {
    case "excess_protector":
      return !isTpo(q) && optionsOf(q).some((o) => o.kind === "excess_protector");
    case "add_ons":
      return !isTpo(q) && optionsOf(q).length > 0;
    case "instalments":
      return (q.payment_options.plans ?? []).some((p) => p.type === "installments");
    case "details_listed":
      return !lacksDetails(q);
  }
}

// ---- the customer's choices ----

export type SortKey = "default" | "price_asc" | "price_desc" | "benefits" | "insurer";

export const SORT_LABELS: Record<SortKey, string> = {
  default: "Default order",
  price_asc: "Price: low to high",
  price_desc: "Price: high to low",
  benefits: "Most benefits included",
  insurer: "Insurer name (A–Z)",
};

export type CoverFilter = "all" | "comprehensive" | "tpo";

export interface QuoteView {
  sort: SortKey;
  /** Only quotes whose cover costs at most this much. null = any price. */
  maxPrice: number | null;
  /** Only these insurers (any of them). Empty = all. */
  insurers: string[];
  cover: CoverFilter;
  /** Quotes must have every one of these. */
  features: FeatureKey[];
}

export const DEFAULT_VIEW: QuoteView = { sort: "default", maxPrice: null, insurers: [], cover: "all", features: [] };

/** How many filters are switched on (sorting is not a filter). */
export function activeFilterCount(view: QuoteView): number {
  return (view.maxPrice !== null ? 1 : 0) + view.insurers.length + (view.cover !== "all" ? 1 : 0) + view.features.length;
}

export function withoutFilters(view: QuoteView): QuoteView {
  return { ...DEFAULT_VIEW, sort: view.sort };
}

/** Filter, then sort. Never changes the quotes themselves; with the default view it returns them as they came. */
export function arrange(quotes: NormalizedQuote[], view: QuoteView): NormalizedQuote[] {
  const rows = quotes.map((q, index) => ({ q, index, price: basePriceOf(q) }));
  const kept = rows.filter(({ q, price }) => {
    if (view.maxPrice !== null && !(price <= view.maxPrice)) return false;
    if (view.insurers.length > 0 && !view.insurers.includes(q.provider_name)) return false;
    if (view.cover !== "all" && (view.cover === "tpo") !== isTpo(q)) return false;
    return view.features.every((f) => hasFeature(q, f));
  });

  const byPrice = (a: (typeof rows)[number], b: (typeof rows)[number]) => a.price - b.price;
  kept.sort((a, b) => {
    let order = 0;
    switch (view.sort) {
      case "price_asc":
        order = byPrice(a, b);
        break;
      case "price_desc":
        order = byPrice(b, a);
        break;
      case "benefits":
        order = (b.q.coverage.free_benefits ?? []).length - (a.q.coverage.free_benefits ?? []).length || byPrice(a, b);
        break;
      case "insurer":
        order = a.q.provider_name.localeCompare(b.q.provider_name, "en");
        break;
    }
    return order || a.index - b.index; // ties keep the order the quotes came in
  });
  return kept.map((r) => r.q);
}

// ---- which controls are worth showing for this set of quotes ----

export interface Facets {
  /** Insurer names, in the order they appear. Empty when there is only one to pick from. */
  insurers: string[];
  /** Both comprehensive and Third Party Only quotes are on offer. */
  mixedCover: boolean;
  /** The budget slider's range; null when the prices are too close together (under 3 steps apart) for a slider to mean anything. */
  price: { min: number; max: number; step: number } | null;
  /** Only features that some quotes have and others lack: a filter that keeps everything, or nothing, is no help. */
  features: FeatureKey[];
}

function niceStep(range: number): number {
  if (range >= 200_000) return 10_000;
  if (range >= 50_000) return 5_000;
  if (range >= 10_000) return 1_000;
  if (range >= 2_000) return 500;
  return 100;
}

export function facetsOf(quotes: NormalizedQuote[], canCustomise: boolean): Facets {
  const insurers = [...new Set(quotes.map((q) => q.provider_name))];

  const tpoCount = quotes.filter(isTpo).length;
  const mixedCover = tpoCount > 0 && tpoCount < quotes.length;

  const prices = quotes.map(basePriceOf).filter((p) => Number.isFinite(p) && p > 0);
  let price: Facets["price"] = null;
  if (prices.length > 1) {
    const lo = Math.min(...prices);
    const hi = Math.max(...prices);
    const step = niceStep(hi - lo);
    // The slider starts at the first step that still includes the cheapest quote and ends at the first that includes them all.
    const min = Math.ceil(lo / step) * step;
    const max = Math.ceil(hi / step) * step;
    if ((max - min) / step >= 3) price = { min, max, step }; // a slider with only a step or two is just clutter
  }

  const features = (Object.keys(FEATURE_LABELS) as FeatureKey[]).filter((f) => {
    if (!canCustomise && NEEDS_CUSTOMISING.includes(f)) return false;
    const n = quotes.filter((q) => hasFeature(q, f)).length;
    return n > 0 && n < quotes.length;
  });

  return { insurers: insurers.length > 1 ? insurers : [], mixedCover, price, features };
}