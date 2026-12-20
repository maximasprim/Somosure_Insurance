import { useId, useMemo, useState, type ReactNode } from "react";
import clsx from "clsx";
import { ChevronDown, SlidersHorizontal } from "lucide-react";
import { Card } from "@/components/ui/Card";
import {
  FEATURE_LABELS,
  SORT_LABELS,
  activeFilterCount,
  facetsOf,
  withoutFilters,
  type CoverFilter,
  type FeatureKey,
  type QuoteView,
  type SortKey,
} from "@/lib/quoteView";
import type { NormalizedQuote } from "@/lib/types";

function kes(amount: number) {
  return `KES ${Math.round(amount).toLocaleString("en-KE")}`;
}

const toggleIn = <T,>(list: T[], item: T): T[] => (list.includes(item) ? list.filter((x) => x !== item) : [...list, item]);

function Chip({ active, onClick, title, children }: { active: boolean; onClick: () => void; title?: string; children: ReactNode }) {
  return (
    <button
      type="button"
      aria-pressed={active}
      onClick={onClick}
      title={title}
      className={clsx(
        "max-w-full truncate rounded-full border px-3 py-1.5 text-sm transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand",
        active ? "border-brand bg-brand-tint font-semibold text-ink" : "border-neutral-border bg-white text-ink-soft hover:border-brand/60 hover:text-ink"
      )}
    >
      {children}
    </button>
  );
}

function Group({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div>
      <p className="mb-2 text-xs font-semibold uppercase tracking-wide text-ink-soft">{label}</p>
      <div className="flex flex-wrap gap-2">{children}</div>
    </div>
  );
}

/**
 * Sort and filter controls for the quote cards. Controlled: the parent owns the choices (`view`) and does the
 * arranging; this only shows what is worth offering for this set of quotes (a filter every quote passes, or none
 * does, is left out) and reports changes.
 */
export function QuoteTools({
  quotes,
  view,
  onChange,
  shown,
  canCustomise,
}: {
  quotes: NormalizedQuote[];
  view: QuoteView;
  onChange: (next: QuoteView) => void;
  /** How many quotes the current choices leave on the page. */
  shown: number;
  canCustomise: boolean;
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  const facets = useMemo(() => facetsOf(quotes, canCustomise), [quotes, canCustomise]);

  // A filter that is switched on stays visible (so it can be switched off) even if it no longer tells quotes apart.
  const insurers = [...new Set([...facets.insurers, ...view.insurers])];
  const features = (Object.keys(FEATURE_LABELS) as FeatureKey[]).filter((f) => facets.features.includes(f) || view.features.includes(f));
  const showCover = facets.mixedCover || view.cover !== "all";
  const hasFilters = Boolean(facets.price) || insurers.length > 0 || showCover || features.length > 0 || view.maxPrice !== null;

  const active = activeFilterCount(view);
  const slider = facets.price;
  const sliderValue = slider ? Math.min(Math.max(view.maxPrice ?? slider.max, slider.min), slider.max) : 0;
  const priceBased = view.sort === "price_asc" || view.sort === "price_desc" || view.maxPrice !== null;

  return (
    <Card className="!p-3 sm:!p-4" aria-label="Sort and filter quotes" role="region">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
        <label className="flex items-center gap-2 text-sm text-ink-soft">
          <span className="shrink-0">Sort by</span>
          <select
            value={view.sort}
            onChange={(e) => onChange({ ...view, sort: e.target.value as SortKey })}
            className="rounded-control border border-neutral-border bg-white px-3 py-2 text-sm text-ink"
          >
            {(Object.keys(SORT_LABELS) as SortKey[]).map((key) => (
              <option key={key} value={key}>
                {SORT_LABELS[key]}
              </option>
            ))}
          </select>
        </label>

        {hasFilters && (
          <button
            type="button"
            aria-expanded={open}
            aria-controls={panelId}
            onClick={() => setOpen(!open)}
            className="flex items-center gap-2 rounded-control border border-neutral-border bg-white px-3 py-2 text-sm font-medium text-ink hover:border-brand/60 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          >
            <SlidersHorizontal className="h-4 w-4" aria-hidden />
            Filters
            {active > 0 && (
              <span className="flex h-5 min-w-5 items-center justify-center rounded-full bg-brand px-1.5 text-xs font-semibold text-ink">{active}</span>
            )}
            <ChevronDown className={clsx("h-4 w-4 text-ink-soft transition-transform", open && "rotate-180")} aria-hidden />
          </button>
        )}

        <p className="text-sm text-ink-soft sm:ml-auto" role="status" aria-live="polite">
          Showing {shown} of {quotes.length} quotes
        </p>
        {active > 0 && (
          <button
            type="button"
            onClick={() => onChange(withoutFilters(view))}
            className="text-sm font-semibold text-status-info hover:underline focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
          >
            Clear filters
          </button>
        )}
      </div>

      {open && hasFilters && (
        <div id={panelId} className="mt-4 flex flex-col gap-5 border-t border-neutral-border pt-4">
          {slider && (
            <div>
              <div className="mb-2 flex items-baseline justify-between gap-3">
                <label htmlFor={`${panelId}-budget`} className="text-xs font-semibold uppercase tracking-wide text-ink-soft">
                  Budget
                </label>
                <span className="text-sm font-semibold text-ink">{view.maxPrice === null ? "Any price" : `Up to ${kes(sliderValue)}`}</span>
              </div>
              <input
                id={`${panelId}-budget`}
                type="range"
                min={slider.min}
                max={slider.max}
                step={slider.step}
                value={sliderValue}
                onChange={(e) => {
                  const v = Number(e.target.value);
                  onChange({ ...view, maxPrice: v >= slider.max ? null : v });
                }}
                className="w-full accent-brand-deep"
              />
              <div className="flex justify-between text-xs text-ink-soft">
                <span>{kes(slider.min)}</span>
                <span>{kes(slider.max)}</span>
              </div>
            </div>
          )}

          {insurers.length > 0 && (
            <Group label="Insurer">
              {insurers.map((name) => (
                <Chip key={name} title={name} active={view.insurers.includes(name)} onClick={() => onChange({ ...view, insurers: toggleIn(view.insurers, name) })}>
                  {name}
                </Chip>
              ))}
            </Group>
          )}

          {showCover && (
            <Group label="Cover type">
              {(
                [
                  ["all", "All"],
                  ["comprehensive", "Comprehensive"],
                  ["tpo", "Third party only"],
                ] as [CoverFilter, string][]
              ).map(([value, label]) => (
                <Chip key={value} active={view.cover === value} onClick={() => onChange({ ...view, cover: value })}>
                  {label}
                </Chip>
              ))}
            </Group>
          )}

          {features.length > 0 && (
            <Group label="Must have">
              {features.map((f) => (
                <Chip key={f} active={view.features.includes(f)} onClick={() => onChange({ ...view, features: toggleIn(view.features, f) })}>
                  {FEATURE_LABELS[f]}
                </Chip>
              ))}
            </Group>
          )}
        </div>
      )}

      {priceBased && (
        <p className="mt-3 text-xs text-ink-soft">
          Prices here are for the cover itself, before any add-ons you tick, so cards stay put while you choose.
        </p>
      )}
    </Card>
  );
}