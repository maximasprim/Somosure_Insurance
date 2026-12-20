import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import clsx from "clsx";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { QuoteTools } from "@/components/quote/QuoteTools";
import { differsFromPriced, livePrice, optionsOf } from "@/lib/quotePricing";
import { DEFAULT_VIEW, arrange, excessesOf, isTpo, lacksDetails, textOf, withoutFilters, type QuoteView } from "@/lib/quoteView";
import type { NormalizedQuote } from "@/lib/types";

function formatKES(amount: string) {
  return `KES ${Number(amount).toLocaleString("en-KE", { maximumFractionDigits: 0 })}`;
}

// Side by side (md and up) the cards in a row are all the same height - as tall as the tallest of them, but never
// taller than this ceiling. Whatever the insurer sends back, the name, price and "Continue" button stay put and the
// details in between scroll inside the card, so a long list can't stretch it. A row of short cards stays short.
// On a phone the cards are stacked one per row, so they keep their natural height and the page itself scrolls
// (no scroll box inside a scrolling page).
const CARD_MAX_HEIGHT = "md:max-h-[min(36rem,85vh)]";

/** Sort and filter controls appear from this many quotes. */
const MIN_QUOTES_FOR_TOOLS = 3;

/**
 * Where a quote's price sits against the other quotes on screen: a bar that grows to its share of the dearest one,
 * plus how far it is from the lowest. It animates in when the card first appears and glides whenever a tick of an
 * add-on moves the total, so the customer can watch an option change a quote's standing. Purely a picture of the
 * totals already shown - it prices nothing itself.
 */
function PriceMeter({ total, lowest, highest, lowestHidden = false }: { total: number; lowest: number; highest: number; lowestHidden?: boolean }) {
  const [ready, setReady] = useState(false);
  useEffect(() => {
    const frame = requestAnimationFrame(() => setReady(true));
    return () => cancelAnimationFrame(frame);
  }, []);

  const isLowest = Math.round(total * 100) <= Math.round(lowest * 100);
  const extra = Math.round((total - lowest) * 100) / 100;
  const share = Math.max(6, Math.min(100, (total / highest) * 100));

  return (
    <div>
      <div className="flex items-baseline justify-between gap-2">
        <p className="text-xs font-semibold uppercase tracking-wide text-ink-soft">Price compared</p>
        <p className={clsx("text-xs font-semibold", isLowest ? "text-status-success" : "text-ink")}>
          {isLowest ? "Lowest of these quotes" : `+ ${formatKES(String(extra))} vs the lowest${lowestHidden ? " overall" : ""}`}
        </p>
      </div>
      <div className="mt-1.5 h-2 w-full overflow-hidden rounded-full bg-neutral" aria-hidden="true">
        <div
          className={clsx(
            "h-full rounded-full transition-[width] duration-700 ease-out motion-reduce:transition-none",
            isLowest ? "bg-status-success" : "bg-brand"
          )}
          style={{ width: ready ? `${share}%` : "0%" }}
        />
      </div>
    </div>
  );
}

/** What each add-on code was already priced in, across every quote on screen. */
function pricedCodes(quotes: NormalizedQuote[]): Set<string> {
  const codes = new Set<string>();
  for (const q of quotes) {
    for (const o of optionsOf(q)) if (o.selected) codes.add(o.code);
  }
  return codes;
}

/** The monthly pay-as-you-go-with-a-sticker plan a TPO quote carries (first payment = first month's sticker). */
function monthlyPlanOf(q: NormalizedQuote) {
  return (q.payment_options.plans ?? []).find((p) => p.type === "installments" && p.sticker_months_per_payment === 1) ?? null;
}

function formatDay(iso: string | undefined): string | null {
  if (!iso) return null;
  const d = new Date(`${iso}T00:00:00`);
  return Number.isNaN(d.getTime()) ? null : d.toLocaleDateString("en-KE", { day: "numeric", month: "short", year: "numeric" });
}

// The engine adds this line for an add-on a particular insurer does not sell. The customise panel only
// offers what each insurer sells, so repeating it on every other card would just be noise.
const SKIPPED_EXTENSION = /^Requested extension '[^']*' is not configured for this provider - skipped\.\s*/;

/** One "label ... value" line. The value drops under the label when it is too long to sit beside it,
 *  and long words break, so nothing can push past the edge of the card on a narrow screen. */
function Line({ label, value }: { label: string; value?: string | null }) {
  return (
    <li className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-0.5 py-1.5">
      <span className="min-w-0 grow basis-40 break-words text-ink">{label}</span>
      {value ? <span className="ml-auto min-w-0 max-w-full break-words text-right text-ink-soft">{value}</span> : null}
    </li>
  );
}

/** A collapsible section with a divider above it and a chevron that turns when open. */
function Section({
  title,
  count,
  defaultOpen = false,
  children,
}: {
  title: string;
  count?: number;
  defaultOpen?: boolean;
  children: ReactNode;
}) {
  return (
    <details open={defaultOpen || undefined} className="group border-t border-neutral-border py-3">
      <summary className="flex cursor-pointer list-none items-center justify-between gap-3 text-sm font-semibold text-ink [&::-webkit-details-marker]:hidden">
        <span className="min-w-0">
          {title}
          {count ? <span className="ml-1.5 font-normal text-ink-soft">({count})</span> : null}
        </span>
        <ChevronDown className="h-4 w-4 shrink-0 text-ink-soft transition-transform group-open:rotate-180" aria-hidden />
      </summary>
      <div className="mt-2 text-sm">{children}</div>
    </details>
  );
}

export function QuoteComparison({
  quotes,
  note,
  onSelect,
  onCustomise,
  busy = false,
}: {
  quotes: NormalizedQuote[];
  note: string | null;
  onSelect: (quote: NormalizedQuote) => void;
  /**
   * When given, each quote shows its add-ons and excess protectors as tick boxes. Ticking one shows the new total at
   * once and re-prices with the chosen codes in the background. It resolves "ok" once the server's prices are in,
   * "failed" if they could not be fetched, or "superseded" if a newer tick took over.
   */
  onCustomise?: (extensions: string[]) => Promise<"ok" | "failed" | "superseded">;
  busy?: boolean;
}) {
  const applied = pricedCodes(quotes);
  const [picked, setPicked] = useState<Set<string>>(applied);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  // New prices came back (or a different set of quotes): the boxes follow what was actually priced - unless a
  // newer tick is still waiting to be sent, which those prices do not know about yet.
  useEffect(() => {
    if (!timer.current) setPicked(pricedCodes(quotes));
  }, [quotes]);
  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    []
  );
  // Ticking shows the new total at once. A short pause lets several quick ticks go out as ONE request to the server.
  function toggle(code: string) {
    const next = new Set(picked);
    if (next.has(code)) next.delete(code);
    else next.add(code);
    setPicked(next);
    if (!onCustomise) return;
    if (timer.current) {
      clearTimeout(timer.current);
      timer.current = null;
    }
    const unchanged = next.size === applied.size && [...next].every((c) => applied.has(c));
    if (unchanged && !busy) return; // back to what is already priced and nothing in flight: nothing to ask
    timer.current = setTimeout(async () => {
      timer.current = null;
      const outcome = await onCustomise([...next]);
      // The server could not confirm: go back to the prices that were confirmed rather than show an unconfirmed one.
      if (outcome === "failed") setPicked(applied);
    }, 200);
  }
  // The ticks and the server's prices agree, and nothing is being fetched: only then can a quote be chosen.
  const settled = !busy && !timer.current && picked.size === applied.size && [...picked].every((c) => applied.has(c));
  const [view, setView] = useState<QuoteView>(DEFAULT_VIEW);

  if (quotes.length === 0) {
    return (
      <Card className="text-center text-ink-soft">
        We couldn't reach any insurers just now. Your request was saved - we'll follow up shortly.
      </Card>
    );
  }

  // What each quote costs with what is ticked right now (the server's figure until a tick changes it).
  const shown = (q: NormalizedQuote) => (onCustomise && differsFromPriced(q, picked) ? livePrice(q, picked) : null) ?? q;
  const cheapest = quotes.reduce((min, q) => (Number(shown(q).total) < Number(shown(min).total) ? q : min), quotes[0]);
  // The price bars compare whole-quote totals. Shown only with 2+ quotes and clean numbers (a bar of one quote, or
  // of a total we can't read, would say nothing).
  const totals = quotes.map((q) => Number(shown(q).total));
  const lowestTotal = Math.min(...totals);
  const highestTotal = Math.max(...totals);
  const showMeter = quotes.length > 1 && totals.every((t) => Number.isFinite(t) && t > 0) && highestTotal > 0;

  // Sorting and filtering only earn their place once there are a few quotes to choose between; with fewer, the page
  // is exactly what it always was. "Best price" and the price bars above stay measured against ALL the quotes, so a
  // filter can never make another card look like the best price.
  const toolsOn = quotes.length >= MIN_QUOTES_FOR_TOOLS;
  const visible = toolsOn ? arrange(quotes, view) : quotes;
  const lowestHidden = toolsOn && !visible.some((q) => Math.round(Number(shown(q).total) * 100) <= Math.round(lowestTotal * 100));

  return (
    <div className="flex min-w-0 flex-col gap-4">
      {note && <div className="rounded-control bg-brand-tint px-4 py-3 text-sm text-ink">{note}</div>}
      {onCustomise && !settled && (
        <div
          className="rounded-control border border-brand/60 bg-brand-tint/60 px-4 py-2 text-sm text-ink"
          role="status"
        >
          Confirming your prices…
        </div>
      )}
      {toolsOn && <QuoteTools quotes={quotes} view={view} onChange={setView} shown={visible.length} canCustomise={Boolean(onCustomise)} />}
      {toolsOn && visible.length === 0 && (
        <Card className="text-center">
          <p className="text-ink">No quotes match these filters.</p>
          <Button variant="ghost" className="mt-3" onClick={() => setView(withoutFilters(view))}>
            Clear filters
          </Button>
        </Card>
      )}
      <div className="grid grid-cols-1 items-start gap-4 md:grid-cols-2 md:items-stretch xl:grid-cols-3">
        {visible.map((q) => {
          const tpo = isTpo(q);
          const monthly = tpo ? monthlyPlanOf(q) : null;
          const firstLeg = monthly?.schedule[0];
          const options = onCustomise && !tpo ? optionsOf(q) : []; // nothing to tick on Third Party Only
          const protectors = options.filter((o) => o.kind === "excess_protector");
          const extras = options.filter((o) => o.kind !== "excess_protector");
          const excesses = excessesOf(q);
          const freeBenefits = q.coverage.free_benefits ?? [];
          const includedExtras =
            (q.coverage as { extensions?: { code: string; label: string; amount: string; limit_label?: string }[] })
              .extensions ?? [];
          const notes = (q.coverage.assumptions ?? []).map((a) => a.replace(SKIPPED_EXTENSION, "").trim()).filter(Boolean);
          const summary = textOf(q.coverage, "summary");
          const confidenceNotice = textOf(q.coverage, "data_confidence_notice");
          const singleExcess = textOf(q.deductibles, "excess");
          const hasOptions = protectors.length > 0 || extras.length > 0;
          // Nothing to show about excess or included benefits: say so plainly instead of leaving a gap.
          const detailsMissing = lacksDetails(q);

          const hasScrollContent =
            showMeter ||
            Boolean(confidenceNotice) ||
            notes.length > 0 ||
            (!hasOptions && includedExtras.length > 0) ||
            hasOptions ||
            freeBenefits.length > 0 ||
            excesses.length > 0 ||
            detailsMissing;

          const optionGroups = [
            { title: "Excess protection", hint: "Pay a little more, pay less when you claim", items: protectors },
            { title: "Extra benefits", hint: null, items: extras },
          ].filter((group) => group.items.length > 0);

          return (
            <Card key={q.id} className={clsx("flex min-w-0 flex-col gap-4 !p-4 sm:!p-6", CARD_MAX_HEIGHT)}>
              <div className="flex shrink-0 flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <h3 className="break-words font-display text-lg font-bold">{q.provider_name}</h3>
                  {summary && <p className="mt-0.5 break-words text-xs text-ink-soft">{summary}</p>}
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {q.id === cheapest.id && <Badge tone="success">Best price</Badge>}
                  {q.underlying_provider_name && <Badge tone="brand">Via marketplace partner</Badge>}
                  {q.is_mock && <Badge tone="neutral">Demo quote</Badge>}
                </div>
              </div>

              {monthly && firstLeg ? (
                <div className="shrink-0">
                  <p className="font-display text-3xl font-extrabold text-ink">
                    {formatKES(monthly.due_now)}
                    <span className="ml-1 text-base font-semibold text-ink-soft">a month</span>
                  </p>
                  <p className="mt-0.5 text-sm text-ink">
                    Each payment gives you a one-month sticker
                    {formatDay(firstLeg.cover_from) && formatDay(firstLeg.cover_to)
                      ? ` (your first runs ${formatDay(firstLeg.cover_from)} to ${formatDay(firstLeg.cover_to)})`
                      : ""}
                    . Pay the same amount each month to stay covered.
                  </p>
                  <p className="mt-0.5 text-xs text-ink-soft">
                    Each month: premium {formatKES(shown(q).premium)} · taxes {formatKES(shown(q).taxes)} · stamp duty{" "}
                    {formatKES(shown(q).fees)}
                  </p>
                </div>
              ) : (
                <div className="shrink-0">
                  <p className="font-display text-3xl font-extrabold text-ink">{formatKES(shown(q).total)}</p>
                  <p className="mt-0.5 text-xs text-ink-soft">
                    Premium {formatKES(shown(q).premium)} · Taxes {formatKES(shown(q).taxes)} · Fees {formatKES(shown(q).fees)}
                  </p>
                  {singleExcess && <p className="mt-1.5 text-sm text-ink-soft">Excess: {singleExcess}</p>}
                </div>
              )}

              {hasScrollContent && (
                <div className="scroll-shadows flex flex-col gap-4 md:-mr-3 md:min-h-0 md:flex-1 md:overflow-y-auto md:pr-3">
                  {showMeter && <PriceMeter total={Number(shown(q).total)} lowest={lowestTotal} highest={highestTotal} lowestHidden={lowestHidden} />}
                  {confidenceNotice && (
                    <p className="rounded-control bg-brand-tint px-3 py-2 text-xs text-ink-soft">{confidenceNotice}</p>
                  )}
                  {notes.length > 0 && (
                    <p className="rounded-control bg-amber-50 px-3 py-2 text-xs text-amber-800">{notes.join(" ")}</p>
                  )}

                  {/* Add-ons already priced in, for a quote that is not offering tick boxes (e.g. a resumed quote). */}
                  {!hasOptions && includedExtras.length > 0 && (
                    <div className="border-t border-neutral-border pt-3 text-sm">
                      <p className="font-semibold text-ink">Extras included in this price</p>
                      <ul className="mt-1 divide-y divide-neutral-border">
                        {includedExtras.map((ext) => (
                          <Line
                            key={ext.code}
                            label={ext.limit_label ? `${ext.label} (${ext.limit_label})` : ext.label}
                            value={`+ ${formatKES(ext.amount)}`}
                          />
                        ))}
                      </ul>
                    </div>
                  )}

                  {hasOptions && (
                    <div className="border-t border-neutral-border pt-1">
                      <p className="text-sm font-semibold text-ink">Customise your cover</p>
                      {optionGroups.map((group) => (
                        <div key={group.title} className="mt-1">
                          <p className="text-xs font-semibold uppercase tracking-wide text-ink-soft">{group.title}</p>
                          {group.hint && <p className="text-xs text-ink-soft">{group.hint}</p>}
                          <ul className="mt-1 flex flex-col gap-1">
                            {group.items.map((o) => (
                              <li key={o.code}>
                                <label
                                  className={clsx(
                                    "flex cursor-pointer items-start gap-3 rounded-control px-2 py-2 transition-colors",
                                    picked.has(o.code) ? "bg-brand-tint/60" : "hover:bg-neutral"
                                  )}
                                >
                                  <input
                                    type="checkbox"
                                    className="mt-0.5 h-5 w-5 shrink-0 cursor-pointer rounded border-neutral-border accent-brand-deep"
                                    checked={picked.has(o.code)}
                                    onChange={() => toggle(o.code)}
                                  />
                                  <span className="min-w-0 flex-1 break-words text-sm text-ink">
                                    {o.label}
                                    {o.limit_label && <span className="block text-xs text-ink-soft">{o.limit_label}</span>}
                                  </span>
                                  <span className="shrink-0 whitespace-nowrap text-sm font-medium text-ink">
                                    + {formatKES(o.amount)}
                                  </span>
                                </label>
                              </li>
                            ))}
                          </ul>
                        </div>
                      ))}
                      <p className="mt-2 text-xs text-ink-soft">
                        Prices shown are before taxes. Your total updates as soon as you tick or untick an option.
                      </p>
                    </div>
                  )}

                  {freeBenefits.length > 0 && (
                    <Section title="Included free" count={freeBenefits.length}>
                      <ul className="divide-y divide-neutral-border">
                        {freeBenefits.map((b) => (
                          <Line key={b.code} label={b.label} value={b.limit_label ?? "Included"} />
                        ))}
                      </ul>
                    </Section>
                  )}

                  {excesses.length > 0 && (
                    <Section
                      title={tpo ? "Your excess (a fixed amount)" : "What you pay if you claim (excess)"}
                      count={tpo ? undefined : excesses.length}
                      defaultOpen={tpo}
                    >
                      <ul className="divide-y divide-neutral-border">
                        {excesses.map((e, i) => (
                          <Line key={`${e.peril ?? "excess"}-${i}`} label={e.label} />
                        ))}
                      </ul>
                      {tpo && (
                        <p className="mt-2 text-xs text-ink-soft">
                          This is the insurer&rsquo;s standard amount for your type of vehicle. It can&rsquo;t be changed or bought off.
                        </p>
                      )}
                      {protectors.length > 0 && (
                        <p className="mt-2 text-xs text-ink-soft">
                          Want to avoid these? Tick an excess protector under &ldquo;Customise your cover&rdquo;.
                        </p>
                      )}
                    </Section>
                  )}

                  {detailsMissing && (
                    <p className="border-t border-neutral-border pt-3 text-xs text-ink-soft">
                      Excess and included-benefit details for this insurer aren&rsquo;t listed here yet. Ask our team and
                      we&rsquo;ll share them before you decide.
                    </p>
                  )}

                </div>
              )}

              <div className="mt-1 flex shrink-0 flex-col gap-2 md:mt-auto md:border-t md:border-neutral-border md:pt-3">
                {q.payment_options.plans && q.payment_options.plans.length > 1 && (
                  <p className="text-xs text-status-info">
                    {q.payment_options.plans.length} ways to pay, including instalments. You choose on the next step.
                  </p>
                )}
                <Button onClick={() => onSelect(q)} disabled={busy || (Boolean(onCustomise) && !settled)} className="w-full">
                  Continue with this quote
                </Button>
              </div>
            </Card>
          );
        })}
      </div>
    </div>
  );
}