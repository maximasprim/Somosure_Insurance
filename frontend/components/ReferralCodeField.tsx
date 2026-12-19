"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { checkReferralCode, cleanReferralCode, forgetReferral, getStoredReferral, rememberReferral } from "@/lib/referral";

/** "Have a referral code?" - lets a customer type the code they were given instead of needing the link.
 *  A code applied here is stored exactly like one that arrives through a ?ref= link, so the quote request
 *  carries it and the referrer is credited and rewarded the same way. If a link already supplied a code,
 *  it shows here as applied, so the customer can see it was picked up. */
export function ReferralCodeField({ className = "" }: { className?: string }) {
  const [applied, setApplied] = useState<string | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const [value, setValue] = useState("");
  const [checking, setChecking] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Read after the page loads (the code lives in the browser's storage, which the server render can't see).
  useEffect(() => {
    setApplied(getStoredReferral());
  }, []);

  async function apply() {
    const code = cleanReferralCode(value);
    if (!code) {
      setError("Type the code you were given.");
      return;
    }
    setChecking(true);
    setError(null);
    const valid = await checkReferralCode(code);
    setChecking(false);
    if (valid === false) {
      setError("We don't recognise that code, or it has already been used. Please check it and try again.");
      return;
    }
    // valid, or couldn't be checked right now: keep it either way - the server makes the final call, as for a link.
    rememberReferral(code);
    setApplied(code);
    setValue("");
    setOpen(false);
  }

  function remove() {
    forgetReferral();
    setApplied(undefined);
    setOpen(true);
  }

  if (applied) {
    return (
      <div className={`flex flex-wrap items-center gap-x-3 gap-y-1 rounded-control border border-neutral-border bg-white px-4 py-3 text-sm ${className}`}>
        <span className="text-ink-soft">
          Referral code <span className="font-mono font-bold text-ink">{applied}</span> applied
        </span>
        <button type="button" onClick={remove} className="text-xs font-medium text-brand-deep underline-offset-2 hover:underline">
          Remove
        </button>
      </div>
    );
  }

  if (!open) {
    return (
      <div className={className}>
        <button type="button" onClick={() => setOpen(true)} className="text-sm font-medium text-brand-deep underline-offset-2 hover:underline">
          Have a referral code?
        </button>
      </div>
    );
  }

  return (
    <div className={`rounded-control border border-neutral-border bg-white p-4 ${className}`}>
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end">
        <div className="flex-1">
          <Input
            id="referral-code-field"
            label="Referral code"
            placeholder="e.g. SOM4K9X2A"
            value={value}
            autoComplete="off"
            autoCapitalize="characters"
            error={error ?? undefined}
            onChange={(e) => {
              setValue(e.target.value);
              setError(null);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                void apply();
              }
            }}
          />
        </div>
        <div className="flex gap-2">
          <Button type="button" onClick={() => void apply()} disabled={checking}>
            {checking ? "Checking…" : "Apply"}
          </Button>
          <Button type="button" variant="ghost" onClick={() => { setOpen(false); setError(null); }}>
            Cancel
          </Button>
        </div>
      </div>
    </div>
  );
}
