// Remembers which referral / affiliate link a visitor arrived through, so the
// referrer is credited even if the customer asks for a quote first and only
// buys days later (most customers never register an account).
//
// A link looks like  https://somosure.co.ke/?ref=AFF3K9X2A . The code is kept in
// this browser for 30 days and sent along with the quote request; the server
// decides whether it can be used (new customers only, once, never your own code).
//
// A code typed in by hand is treated exactly the same as a link's code: it is tidied the same way, kept in
// the same place for the same 30 days, and sent with the quote request - so a customer who types a code
// is credited (and the referrer rewarded) just as if they had followed the link.

import { api } from "@/lib/api";

const KEY = "somosure_ref";
const TTL_MS = 30 * 24 * 60 * 60 * 1000;

/** A code as typed, pasted or read out, tidied the way the server does: capitals only, letters and digits only. */
export function cleanReferralCode(code: string): string {
  return code.trim().toUpperCase().replace(/[^A-Z0-9]/g, "").slice(0, 20);
}

export function rememberReferral(code: string): void {
  const clean = cleanReferralCode(code);
  if (!clean) return;
  try {
    window.localStorage.setItem(KEY, JSON.stringify({ code: clean, savedAt: Date.now() }));
  } catch {
    /* storage blocked - the link simply won't be remembered */
  }
}

export function getStoredReferral(): string | undefined {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return undefined;
    const parsed = JSON.parse(raw) as { code?: string; savedAt?: number };
    if (!parsed.code || !parsed.savedAt || Date.now() - parsed.savedAt > TTL_MS) {
      window.localStorage.removeItem(KEY);
      return undefined;
    }
    return parsed.code;
  } catch {
    return undefined;
  }
}

/** Forgets the remembered code (the customer chose to remove it). */
export function forgetReferral(): void {
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    /* nothing to forget */
  }
}

/** Asks the server whether this code will be credited. true / false, or null when it couldn't be checked
 *  (offline, busy): the caller should then keep the code anyway, because the server decides again later. */
export async function checkReferralCode(code: string): Promise<boolean | null> {
  try {
    const res = await api.get<{ valid: boolean }>(`/api/v1/referrals/check?code=${encodeURIComponent(code)}`);
    return res.valid === true;
  } catch {
    return null;
  }
}

export function referralLink(code: string): string {
  const origin = typeof window !== "undefined" ? window.location.origin : "https://somosure.co.ke";
  return `${origin}/?ref=${encodeURIComponent(code)}`;
}
