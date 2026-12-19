// Which screens of the quote flow the progress bar lets a customer jump to.
//
// The rule is "you can open a step once every step before it is complete":
//   Details       - complete once quotes have been fetched
//   Compare       - complete once a quote was chosen and an application opened
//   Documents     - complete once the documents are submitted (from then on the
//                   application is with our team, so earlier steps are locked)
//   Confirmation  - only ever reached by paying / financing, never by clicking
//
// Kept free of React so the rules can be read, and tested, in one place. Both
// quote flows (motor and the generic one) share it.

export type QuoteFlowStep = "form" | "compare" | "documents" | "awaiting_approval" | "payment" | "financed" | "done";

// The screen each progress-bar position opens. Confirmation (3) has none on purpose.
const SCREEN_FOR_INDEX: Array<QuoteFlowStep | null> = ["form", "compare", "documents", null];

export function screenForIndex(index: number): QuoteFlowStep | null {
  return SCREEN_FOR_INDEX[index] ?? null;
}

export interface QuoteNavState {
  /** The screen the customer is on right now. */
  step: QuoteFlowStep;
  /** Quotes have been fetched, so Details is complete. */
  hasQuotes: boolean;
  /** A quote was chosen and an application opened, so Compare is complete. */
  hasApplication: boolean;
  /** The form answers are still in memory, so Details can be re-opened pre-filled.
   *  (They are deliberately not kept in the saved-session cache, so a resumed quote
   *  has none.) */
  canEditDetails: boolean;
  /** A request is in flight - navigating now would race its result. */
  busy: boolean;
}

export function canNavigateTo(index: number, state: QuoteNavState): boolean {
  if (state.busy) return false;

  // Once the documents are submitted the application is with our team, and later
  // it is being paid for or already paid. Going back from there could open a second
  // application or a second payment form, so every step is locked from that point.
  if (state.step !== "form" && state.step !== "compare" && state.step !== "documents") return false;

  const screen = screenForIndex(index);
  if (!screen || screen === state.step) return false;

  switch (screen) {
    case "form":
      return state.canEditDetails;
    case "compare":
      return state.hasQuotes;
    case "documents":
      return state.hasQuotes && state.hasApplication;
    default:
      return false;
  }
}
