"use client";

import { useEffect, useState } from "react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { api } from "@/lib/api";
import {
  COVER_TYPES,
  PRESETS,
  VEHICLE_GROUPS,
  describe,
  everythingOpen,
  gridFromServer,
  openForFromGrid,
  sameGrid,
  tickedCount,
  type CoverTypeKey,
  type Grid,
  type OpenFor,
  type VehicleGroupKey,
} from "@/lib/quoteScope";

/**
 * "When this insurer opens": which kinds of motor request the insurer is asked to price. A table of tick boxes,
 * kind of vehicle by cover type. Everything ticked (the starting point for every insurer) means open for every
 * request; untick a case and the insurer is simply not asked for it, so customers do not see it. Nothing is
 * saved until "Save" is pressed.
 */
export function InsurerOpensFor({ providerId }: { providerId: string }) {
  const url = `/api/v1/admin/rate-cards/providers/${providerId}/quote-scope`;
  const [saved, setSaved] = useState<Grid | null>(null); // what is stored right now
  const [draft, setDraft] = useState<Grid>(everythingOpen());
  const [saving, setSaving] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api
      .get<{ open_for: OpenFor }>(url)
      .then((res) => {
        if (cancelled) return;
        const grid = gridFromServer(res.open_for);
        setSaved(grid);
        setDraft(grid);
      })
      .catch((e) => {
        if (!cancelled) setLoadError(e instanceof Error ? e.message : "Could not load this setting");
      });
    return () => {
      cancelled = true;
    };
  }, [url]);

  function toggle(group: VehicleGroupKey, cover: CoverTypeKey) {
    setMessage(null);
    setDraft({ ...draft, [group]: { ...draft[group], [cover]: !draft[group][cover] } });
  }

  async function save() {
    setError(null);
    setMessage(null);
    setSaving(true);
    try {
      const res = await api.put<{ open_for: OpenFor }>(url, { open_for: openForFromGrid(draft) });
      const grid = gridFromServer(res.open_for);
      setSaved(grid);
      setDraft(grid);
      setMessage("Saved. It applies from the next quote request.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save");
    } finally {
      setSaving(false);
    }
  }

  const restricted = saved !== null && tickedCount(saved) < VEHICLE_GROUPS.length * COVER_TYPES.length;
  const dirty = saved !== null && !sameGrid(draft, saved);
  const nothingTicked = tickedCount(draft) === 0;

  return (
    <Card className="mt-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="font-semibold">When this insurer opens</h2>
        {saved && <Badge tone={restricted ? "brand" : "success"}>{restricted ? "Restricted" : "Open for everything"}</Badge>}
      </div>
      <p className="mt-1 text-xs text-ink-soft">
        Choose which motor requests this insurer is asked to price. Leave everything ticked to quote every request, as
        happens today. For a case that is not ticked the insurer is not asked at all, so customers simply do not see it
        there. A change applies from the next quote request; quotes already given and applications already started are
        not touched. Other products are not affected.
      </p>

      {loadError && <p className="mt-3 text-sm text-status-error">{loadError}</p>}

      {saved && (
        <>
          <div className="mt-3 flex flex-wrap items-center gap-2">
            <span className="text-xs font-semibold uppercase tracking-wide text-ink-soft">Start from</span>
            {PRESETS.map((preset) => (
              <button
                key={preset.label}
                type="button"
                onClick={() => {
                  setMessage(null);
                  setDraft(preset.grid());
                }}
                className="rounded-full border border-neutral-border bg-white px-3 py-1.5 text-sm text-ink-soft transition-colors hover:border-brand/60 hover:text-ink focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand"
              >
                {preset.label}
              </button>
            ))}
          </div>

          <div className="mt-4 overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="text-xs uppercase text-ink-soft">
                <tr>
                  <th scope="col" className="py-2 pr-2 font-semibold sm:pr-4">
                    Kind of vehicle
                  </th>
                  {COVER_TYPES.map((c) => (
                    <th key={c.key} scope="col" className="px-1 py-2 text-center font-semibold sm:px-4">
                      {c.label}
                      {c.hint && <span className="block text-[11px] font-normal normal-case text-ink-soft">{c.hint}</span>}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {VEHICLE_GROUPS.map((g) => (
                  <tr key={g.key} className="border-t border-neutral-border">
                    <th scope="row" className="py-3 pr-2 font-medium text-ink sm:pr-4">
                      {g.label}
                      <span className="block text-xs font-normal text-ink-soft">{g.hint}</span>
                    </th>
                    {COVER_TYPES.map((c) => (
                      <td key={c.key} className="px-1 py-3 text-center sm:px-4">
                        <input
                          type="checkbox"
                          aria-label={`${g.label}: ${c.label}`}
                          checked={draft[g.key][c.key]}
                          onChange={() => toggle(g.key, c.key)}
                          className="h-5 w-5 accent-brand-deep"
                        />
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <p className="mt-3 text-sm text-ink" aria-live="polite">
            <span className="font-semibold">In short: </span>
            {describe(draft)}
          </p>
          {nothingTicked && (
            <p className="mt-1 text-xs text-status-error">
              Tick at least one case. To stop showing an insurer altogether, set it to inactive instead.
            </p>
          )}

          <div className="mt-3 flex flex-wrap items-center gap-3">
            <Button onClick={save} disabled={!dirty || nothingTicked || saving}>
              {saving ? "Saving…" : "Save"}
            </Button>
            {dirty && (
              <Button
                variant="ghost"
                onClick={() => {
                  setDraft(saved);
                  setError(null);
                }}
                disabled={saving}
              >
                Discard changes
              </Button>
            )}
            {dirty && <span className="text-xs text-ink-soft">Unsaved changes</span>}
          </div>
        </>
      )}

      {error && <p className="mt-2 text-sm text-status-error">{error}</p>}
      {message && <p className="mt-2 text-sm text-status-success">{message}</p>}
    </Card>
  );
}
