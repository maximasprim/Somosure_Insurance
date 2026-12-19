import clsx from "clsx";

const STEPS = ["Details", "Compare", "Documents", "Confirmation"];

// `onNavigate` / `canNavigate` are optional: without them this is the same read-only
// progress bar as before. With them, every step `canNavigate` says yes to becomes a
// button; the rest stay plain text (see lib/quoteNav.ts for the rules).
export function QuoteFlowSteps({
  current,
  onNavigate,
  canNavigate,
}: {
  current: number;
  onNavigate?: (index: number) => void;
  canNavigate?: (index: number) => boolean;
}) {
  return (
    <ol className="mb-8 flex items-center gap-1 overflow-x-auto text-sm sm:gap-2">
      {STEPS.map((label, i) => {
        const circle = (
          <span
            className={clsx(
              "flex h-7 w-7 shrink-0 items-center justify-center rounded-full text-xs font-semibold",
              i === current
                ? "bg-brand text-ink"
                : i < current
                ? "bg-status-success/15 text-status-success"
                : "bg-neutral text-ink-soft"
            )}
          >
            {i + 1}
          </span>
        );
        const clickable = !!onNavigate && i !== current && (canNavigate ? canNavigate(i) : true);
        const text = (
          <span
            className={clsx(
              "whitespace-nowrap",
              i === current ? "inline font-semibold text-ink" : "hidden text-ink-soft sm:inline",
              clickable && "group-hover:text-ink group-hover:underline"
            )}
          >
            {label}
          </span>
        );
        // Only explain a step that is switched off, never one that is simply the current screen.
        const lockedHint = onNavigate && i !== current && !clickable
          ? i > current
            ? "Finish the earlier steps first"
            : "This step can't be reopened now"
          : undefined;

        return (
          <li
            key={label}
            aria-current={onNavigate && i === current ? "step" : undefined}
            className="flex shrink-0 items-center gap-1 sm:gap-2"
          >
            {clickable ? (
              <button
                type="button"
                onClick={() => onNavigate?.(i)}
                aria-label={`Go to step ${i + 1}: ${label}`}
                className="group flex items-center gap-1 rounded-full pr-1 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-brand sm:gap-2"
              >
                {circle}
                {text}
              </button>
            ) : lockedHint ? (
              <span title={lockedHint} className="flex items-center gap-1 sm:gap-2">
                {circle}
                {text}
              </span>
            ) : (
              <>
                {circle}
                {text}
              </>
            )}
            {i < STEPS.length - 1 && <span className="mx-0.5 h-px w-3 shrink-0 bg-neutral-border sm:mx-1 sm:w-6" />}
          </li>
        );
      })}
    </ol>
  );
}
