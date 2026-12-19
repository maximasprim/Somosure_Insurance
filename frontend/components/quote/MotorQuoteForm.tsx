"use client";

import { useEffect, useState } from "react";
import { zodResolver } from "@hookform/resolvers/zod";
import { useForm, useWatch } from "react-hook-form";
import { z } from "zod";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { api } from "@/lib/api";
import { COVER_TYPE_DESCRIPTIONS, MOTOR_EXCLUSIONS, extensionDescription } from "@/lib/coverDescriptions"; 
import type { ExtraBenefitCatalogItem } from "@/lib/types";
import { ALL_MAKES, OTHER_OPTION, makesGrouped, modelsFor } from "@/lib/vehicleData";

// Kept intentionally short for the initial quote - the platform should ask
// only what's needed to price the risk, not everything up front (spec §53:
// "insurance should feel simple", progressive disclosure). `vehicle_class`
// is an optional override for providers priced through the rate-card
// engine (AMACO, Pioneer Insurance Kenya - see docs/RATE_CARDS.md on the
// backend): left blank, the backend infers a sensible class from `usage`
// (and `psv_type` for PSV); set it explicitly to reach a specific class
// like a school bus or a motorcycle that a plain usage value can't express.
export const motorQuoteSchema = z.object({
  registration_number: z.string().min(4, "Enter a valid registration number"),
  make: z.string().min(2, "Enter the vehicle make"),
  model: z.string().min(1, "Enter the vehicle model"),
  year: z.coerce.number().min(1990).max(new Date().getFullYear() + 1),
  value: z.coerce.number().positive("Enter the estimated vehicle value"),
  usage: z.enum(["private", "commercial", "psv"]),
  cover_type: z.enum(["comprehensive", "third_party", "third_party_fire_theft"]),
  vehicle_class: z.string().optional(),
  psv_type: z.enum(["taxi_yellow", "taxi_chauffeur", "taxi_online", "tour_van", "matatu", "bus", "tuktuk"]).optional(),
  tonnage: z.coerce.number().positive().optional(),
  seating_capacity: z.coerce.number().int().positive().optional(),
  owner_name: z.string().min(2, "Enter the owner's full name"),
  owner_phone: z.string().min(10, "Enter a valid phone number"),
  // Optional: saved on the customer record. Blank is fine; anything else must look like an email.
  owner_email: z.union([z.literal(""), z.string().email("Enter a valid email address")]).optional(),
  extensions: z.array(z.string()).optional(),
});

export type MotorQuoteFormValues = z.infer<typeof motorQuoteSchema>;

// Canonical rate-card class codes a customer can pick directly instead of
// relying on the usage-based default - see docs/RATE_CARDS.md.
const VEHICLE_CLASS_OPTIONS = [
  { value: "", label: "Match automatically from usage above" },
  { value: "motor_private", label: "Private car" },
  { value: "motor_private_corporate", label: "Private car (company-owned, not a fleet)" },
  { value: "motor_private_fleet_individual", label: "Private fleet (3+ vehicles, individual)" },
  { value: "motor_private_fleet_corporate", label: "Private fleet (5+ vehicles, corporate)" },
  { value: "motor_commercial_own_goods", label: "Commercial - own goods only" },
  { value: "motor_commercial_general_cartage", label: "Commercial - general cartage / hire & reward" },
  { value: "motor_commercial_prime_mover_tanker", label: "Prime mover / tanker" },
  { value: "motor_commercial_prime_mover", label: "Prime mover (truck head - not a fuel tanker)" },
  { value: "motor_commercial_institutional", label: "Institutional vehicle" },
  { value: "merchant_commercial_hybrid", label: "Merchant commercial hybrid" },
  { value: "motor_commercial_asset", label: "Commercial asset (plant & machinery)" },
  { value: "institution_corporate_bus", label: "Institution/corporate bus or passenger van" },
  { value: "school_bus", label: "School bus" },
  { value: "ambulance_fire", label: "Ambulance or fire engine" },
  { value: "motorcycle_own_use", label: "Motorcycle (corporate-owned, own use)" },
  { value: "motorcycle_corporate_delivery", label: "Motorcycle (corporate & delivery)" },
  { value: "tuktuk_corporate_delivery", label: "Tuk tuk (corporate & delivery)" },
  { value: "farm_warehouses", label: "Farm or warehouse vehicle" },
  { value: "construction", label: "Construction vehicle" },
  { value: "asset_zero_mileage", label: "Zero-mileage asset (up to 3 years old)" },
  { value: "tractor_special_type", label: "Tractor / grader / caterpillar / bulldozer" },
  { value: "driving_school", label: "Driving school vehicle" },
  { value: "motor_trade", label: "Motor trade (road risk)" },
];

// Make / model dropdowns run on their own local choices (see below), so when the form is
// re-opened with earlier answers those choices have to be rebuilt from the stored text:
// a make or model that isn't in our lists goes under "Other" with what was typed.
function initialMakeModel(values?: Partial<MotorQuoteFormValues>) {
  const make = values?.make ?? "";
  const model = values?.model ?? "";
  const makeKnown = !!make && ALL_MAKES.includes(make);
  const makeChoice = makeKnown ? make : make ? OTHER_OPTION : "";
  const modelKnown = makeKnown && !!model && modelsFor(make).includes(model);
  return {
    makeChoice,
    makeOther: makeKnown ? "" : make,
    modelChoice: modelKnown ? model : model ? OTHER_OPTION : "",
    modelOther: modelKnown ? "" : model,
  };
}

export function MotorQuoteForm({
  onSubmit,
  submitting,
  initialValues,
}: {
  onSubmit: (v: MotorQuoteFormValues) => void;
  submitting: boolean;
  /** Earlier answers to pre-fill - used when the customer comes back to this step from a later one. */
  initialValues?: Partial<MotorQuoteFormValues>;
}) {
  const {
    register,
    handleSubmit,
    control,
    setValue,
    formState: { errors, isSubmitted },
  } = useForm<MotorQuoteFormValues>({
    resolver: zodResolver(motorQuoteSchema),
    defaultValues: { usage: "private", ...initialValues },
  });

  // Make -> Model dropdowns. The form still stores plain strings in
  // `make` and `model` (exactly what the backend already receives); these
  // local choices just drive which dropdown/typing box produced them. Every
  // list has an "Other" escape hatch so a make or model that isn't in our
  // list can always be typed in.
  const [initialChoices] = useState(() => initialMakeModel(initialValues));
  const [makeChoice, setMakeChoice] = useState(initialChoices.makeChoice);
  const [makeOther, setMakeOther] = useState(initialChoices.makeOther);
  const [modelChoice, setModelChoice] = useState(initialChoices.modelChoice);
  const [modelOther, setModelOther] = useState(initialChoices.modelOther);
  const { popular: popularMakes, others: otherMakes } = makesGrouped();
  const modelOptions = makeChoice && makeChoice !== OTHER_OPTION ? modelsFor(makeChoice) : [];

  function pickMake(choice: string, typed = makeOther) {
    setMakeChoice(choice);
    setMakeOther(typed);
    // A different make invalidates whatever model was chosen for the old one.
    setModelChoice("");
    setModelOther("");
    setValue("model", "", { shouldValidate: isSubmitted });
    setValue("make", choice === OTHER_OPTION ? typed : choice, { shouldValidate: isSubmitted });
  }

  function pickModel(choice: string, typed = modelOther) {
    setModelChoice(choice);
    setModelOther(typed);
    setValue("model", choice === OTHER_OPTION ? typed : choice, { shouldValidate: isSubmitted });
  }

  const usage = useWatch({ control, name: "usage" });
  const value = useWatch({ control, name: "value" });
  const year = useWatch({ control, name: "year" });
  const coverType = useWatch({ control, name: "cover_type" });

  const [extraBenefits, setExtraBenefits] = useState<ExtraBenefitCatalogItem[]>([]);
  useEffect(() => {
    api
      .get<{ extensions: ExtraBenefitCatalogItem[] }>("/api/v1/quotes/motor/extra-benefit-catalog")
      .then((res) => setExtraBenefits(res.extensions))
      .catch(() => {
        /* the extras step is a nice-to-have, not a blocker - the customer can still get a quote without it */
      });
  }, []);

  // A soft, client-side heads-up only - the real eligibility check runs
  // per-broker on the backend (each broker's own comprehensive minimum
  // and maximum vehicle age may differ), so this never blocks submission.
  const vehicleAge = year ? new Date().getFullYear() - Number(year) : null;
  const possiblyIneligible =
    coverType === "comprehensive" && ((vehicleAge !== null && vehicleAge > 15) || (value && Number(value) < 500000));

  return (
    <form
      onSubmit={handleSubmit((v) => onSubmit({ ...v, registration_number: v.registration_number.trim().toUpperCase() }))}
      className="grid gap-5 sm:grid-cols-2"
    >
      <Input label="Registration number" placeholder="KDA 123X" {...register("registration_number")} error={errors.registration_number?.message} />

      <input type="hidden" {...register("make")} />
      <input type="hidden" {...register("model")} />

      <div className="flex flex-col gap-1.5">
        <label htmlFor="make-select" className="text-sm font-medium text-ink">Make</label>
        <select
          id="make-select"
          value={makeChoice}
          onChange={(e) => pickMake(e.target.value)}
          className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm"
        >
          <option value="">Select make…</option>
          <optgroup label="Popular">
            {popularMakes.map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
          </optgroup>
          <optgroup label="All other makes">
            {otherMakes.map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
          </optgroup>
          <option value={OTHER_OPTION}>Other (not listed)</option>
        </select>
        {makeChoice === OTHER_OPTION && (
          <input
            type="text"
            autoFocus
            placeholder="Type the vehicle make"
            value={makeOther}
            onChange={(e) => pickMake(OTHER_OPTION, e.target.value)}
            className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm"
          />
        )}
        {errors.make?.message && <p className="text-xs text-status-error">Select or type the vehicle make</p>}
      </div>

      <div className="flex flex-col gap-1.5">
        <label htmlFor="model-select" className="text-sm font-medium text-ink">Model</label>
        {makeChoice === OTHER_OPTION || (makeChoice !== "" && modelOptions.length === 0) ? (
          <input
            id="model-select"
            type="text"
            placeholder="Type the vehicle model"
            value={modelOther}
            onChange={(e) => pickModel(OTHER_OPTION, e.target.value)}
            className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm"
          />
        ) : (
          <select
            id="model-select"
            value={modelChoice}
            disabled={!makeChoice}
            onChange={(e) => pickModel(e.target.value)}
            className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm disabled:bg-neutral/50"
          >
            <option value="">{makeChoice ? "Select model…" : "Select a make first"}</option>
            {modelOptions.map((m) => (
              <option key={m} value={m}>{m}</option>
            ))}
            {makeChoice && <option value={OTHER_OPTION}>Other (not listed)</option>}
          </select>
        )}
        {makeChoice !== OTHER_OPTION && modelChoice === OTHER_OPTION && (
          <input
            type="text"
            autoFocus
            placeholder="Type the vehicle model"
            value={modelOther}
            onChange={(e) => pickModel(OTHER_OPTION, e.target.value)}
            className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm"
          />
        )}
        {errors.model?.message && <p className="text-xs text-status-error">Select or type the vehicle model</p>}
      </div>
      <Input label="Year of Manufacture" type="number" {...register("year")} error={errors.year?.message} />
      <Input label="Estimated value (KES)" type="number" {...register("value")} error={errors.value?.message} />

      <div className="flex flex-col gap-1.5">
        <label className="text-sm font-medium text-ink">Usage</label>
        <select {...register("usage")} className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm">
          <option value="private">Private</option>
          <option value="commercial">Commercial</option>
          <option value="psv">PSV</option>
        </select>
      </div>

      <div className="flex flex-col gap-1.5">
        <label className="text-sm font-medium text-ink">Cover type required</label>
        <select {...register("cover_type")} className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm">
          <option value="comprehensive">Comprehensive</option>
          <option value="third_party">Third Party</option>
          <option value="third_party_fire_theft">Third Party, Fire &amp; Theft</option>
        </select>
        {coverType && COVER_TYPE_DESCRIPTIONS[coverType] && (
          <p className="text-xs text-ink-soft">{COVER_TYPE_DESCRIPTIONS[coverType]}</p>
        )}
        {possiblyIneligible && (
          <p className="text-xs text-amber-600">
            Comprehensive cover usually needs a vehicle value of at least KES 500,000 and an age of 15 years or
            under - this varies by insurer, so we'll still show you what's available.
          </p>
        )}
      </div>

      {usage === "psv" && (
        <div className="flex flex-col gap-1.5">
          <label className="text-sm font-medium text-ink">PSV type</label>
          <select {...register("psv_type")} className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm">
            <option value="taxi_online">Taxi - online (Uber-type)</option>
            <option value="taxi_yellow">Taxi - yellow line</option>
            <option value="taxi_chauffeur">Taxi - chauffeur driven</option>
            <option value="tour_van">Tour van</option>
            <option value="matatu">Matatu</option>
            <option value="bus">Bus</option>
            <option value="tuktuk">Tuktuk</option>
          </select>
        </div>
      )}

      {usage === "psv" && (
        <Input
          label="Seating capacity (excl. driver)"
          type="number"
          placeholder="14"
          {...register("seating_capacity")}
          error={errors.seating_capacity?.message}
        />
      )}

      {usage === "commercial" && (
        <Input
          label="Tonnage (for goods-carrying vehicles)"
          type="number"
          step="0.1"
          placeholder="7"
          {...register("tonnage")}
          error={errors.tonnage?.message}
        />
      )}

      <div className="flex flex-col gap-1.5 sm:col-span-2">
        <label className="text-sm font-medium text-ink">Specific vehicle class (optional)</label>
        <select {...register("vehicle_class")} className="rounded-control border border-neutral-border bg-white px-4 py-2.5 text-sm">
          {VEHICLE_CLASS_OPTIONS.map((opt) => (
            <option key={opt.value} value={opt.value}>
              {opt.label}
            </option>
          ))}
        </select>
        <p className="text-xs text-neutral-500">
          Only needed for a category that doesn&apos;t fit Private/Commercial/PSV neatly - e.g. a school bus or a
          driving-school car. Leave on &quot;match automatically&quot; otherwise.
        </p>
      </div>

      {extraBenefits.length > 0 && (
        <div className="flex flex-col gap-2 sm:col-span-2">
          <label className="text-sm font-medium text-ink">Optional extra benefits (adds to the premium)</label>
          <p className="text-xs text-neutral-500">
            Tick anything you'd like included - availability and price for each depends on the insurer, so you'll
            see exactly what's offered and at what cost on the comparison page.
          </p>
          <div className="grid gap-2 sm:grid-cols-2">
            {extraBenefits.map((item) => (
              <label key={item.code} className="flex items-start gap-2 text-sm text-ink">
                <input type="checkbox" value={item.code} {...register("extensions")} className="mt-0.5 h-4 w-4 rounded border-neutral-border" />
                <span>
                  {item.label}
                  {extensionDescription(item.code) && (
                    <span className="block text-xs text-ink-soft">{extensionDescription(item.code)}</span>
                  )}
                </span>
              </label>
            ))}
          </div>
        </div>
      )}

      <details className="text-sm text-ink-soft sm:col-span-2">
        <summary className="cursor-pointer font-medium text-ink">What motor insurance doesn&apos;t cover</summary>
        <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs">
          {MOTOR_EXCLUSIONS.map((item) => (
            <li key={item}>{item}</li>
          ))}
        </ul>
      </details>
      
      <Input label="Owner's full name" {...register("owner_name")} error={errors.owner_name?.message} />
      <Input label="Owner's phone" placeholder="07XX XXX XXX" {...register("owner_phone")} error={errors.owner_phone?.message} />
      <Input label="Owner's email (optional)" type="email" placeholder="you@gmail.com" {...register("owner_email")} error={errors.owner_email?.message} />

      <div className="sm:col-span-2">
        <Button type="submit" size="lg" disabled={submitting} className="w-full sm:w-auto">
          {submitting ? "Getting quotes…" : "Compare quotes"}
        </Button>
      </div>
    </form>
  );
}
