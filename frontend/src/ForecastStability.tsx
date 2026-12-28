import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { components } from "./api/schema";
import type { JointReport } from "./api/risk";
import {ContingencyFields, contingencyInput, invalidCalendar} from "./ProductionIncidents";
import {invalidBackup} from "./BackupEconomics";
import {invalidPledges} from "./BookingFunding";

type Stress = NonNullable<JointReport["forecast_stress"]>;
type Result = components["schemas"]["CapacityResult"];
type Choice = components["schemas"]["ForecastChoice"];

const policy = [
  ["min_wins", 1, 24, 2], ["hold_months", 0, 24, 3],
  ["prior_slots", 0, 72, 4], ["rush_limit", 0, 3, 3],
] as const;

const event = [
  ["start", 1, 120, 9], ["months", 1, 120, 2], ["first_line", 1, 12, 1],
  ["lines", 1, 12, 6], ["available", 0, 3, 0],
] as const;

export function stabilityInput(form: FormData) {
  const n = (key: string) => Number(form.get("stability_" + key));
  const list = (key: string) => form.getAll("outage_" + key).map(Number);
  const months = list("months"), first = list("first_line");
  const lines = list("lines"), available = list("available");
  const outages = list("start").map((start, i) => ({
    start, months: months[i]!, first_line: first[i]!, lines: lines[i]!, available: available[i]!,
  }));
  return {
    min_wins: n("min_wins"), hold_months: n("hold_months"), prior_slots: n("prior_slots"),
    rush_limit: n("rush_limit"), window_only: form.has("stability_window_only"),
    ...(outages.length > 0 && {outages}),
    ...(form.has("incident_budget") && {contingency: contingencyInput(form)}),
  };
}

export function stabilityError(form: FormData) {
  if (!form.has("stability_min_wins")) return null;
  const rules = stabilityInput(form);
  if (rules.contingency && invalidCalendar(rules.contingency, Number(form.get("months")))) {
    return "incident.invalid";
  }
  if (rules.contingency?.economics && invalidBackup(rules.contingency.economics, Number(form.get("months")))) {
    return "backup.invalid";
  }
  const funding = rules.contingency?.economics?.funding;
  const pool = funding?.pool;
  if (pool && (pool.floor > pool.target ||
    pool.holds?.some(h => h.start + h.months - 1 > Number(form.get("months"))))) return "pool.invalid";
  if (funding && invalidPledges(funding, Number(form.get("months")))) return "fund.invalid";
  if (rules.min_wins > Number(form.get("selection_lookback"))) return "stability.winsError";
  const last = Array<number>(12).fill(0);
  for (const e of (rules.outages ?? []).sort((a, b) => a.start - b.start)) {
    const end = e.start + e.months - 1;
    if (end > Number(form.get("months")) || e.first_line + e.lines - 1 > 12 ||
      e.available > rules.rush_limit) return "stability.invalid";
    for (let i = e.first_line - 1; i < e.first_line - 1 + e.lines; i++) {
      if (last[i]! >= e.start) return "stability.overlap";
      last[i] = end;
    }
  }
  return null;
}

export function StabilityFields({reset}: {reset: () => void}) {
  const {t} = useTranslation();
  const [enabled, setEnabled] = useState(false);
  const [count, setCount] = useState(0);
  const resize = (n: number) => {reset(); setCount(n);};
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
      {t("stability.enable")}
    </label>
    {enabled && <section className="forecast-revision">
      <p>{t("stability.rule")}</p>
      <div className="liquidity-fields premium-budget">
        {policy.map(([key, min, max, value]) => <label key={key}>{t("stability." + key)}
          <input name={"stability_" + key} type="number" required min={min} max={max} defaultValue={value} />
        </label>)}
      </div>
      <label className="reserve-check">
        <input name="stability_window_only" type="checkbox" />
        {t("stability.window_only")}
      </label>
      <p>{t("stability.calendar")}</p>
      {Array.from({length: count}, (_, i) => <fieldset key={i}>
        <legend>{t("stability.event", {n:i + 1})}</legend>
        <div className="liquidity-fields premium-budget">
          {event.map(([key, min, max, value]) => <label key={key}>{t("stability." + key)}
            <input name={"outage_" + key} type="number" required min={min} max={max}
              defaultValue={key === "start" ? value + i * 2 : value} />
          </label>)}
        </div>
      </fieldset>)}
      <div className="premium-switch">
        <button type="button" disabled={count >= 12} onClick={() => resize(count + 1)}>{t("stability.add")}</button>
        {count > 0 && <button type="button" onClick={() => resize(count - 1)}>{t("stability.remove")}</button>}
      </div>
      <ContingencyFields reset={reset} />
    </section>}
  </>;
}

export function SwitchReason({choice}: {choice: Choice}) {
  const {t, i18n} = useTranslation();
  const review = choice.review;
  if (!review) return null;
  const fmt = (s: string) => Number(s).toLocaleString(i18n.language, {maximumFractionDigits: 4});
  return <>
    <p><strong>{t("stability." + review.reason)}</strong></p>
    <p>{t("stability.review", {
      months: review.months_held, wins: review.wins, lead: fmt(review.lead), hurdle: fmt(review.hurdle),
      robust: fmt(review.without_best), early: fmt(review.early_lead), late: fmt(review.late_lead),
    })}</p>
  </>;
}

export function PhysicalStats({result}: {result: Result}) {
  const {t} = useTranslation();
  return <dl className="liquidity-stats">
    {(["available", "granted", "denied", "rerouted", "unmet"] as const).map(k =>
      <div key={k} className={k === "unmet" && result.unmet ? "coord-down" : undefined}>
        <dt>{t("stability.actual_" + k)}</dt><dd>{result[k]}</dd>
      </div>
    )}
  </dl>;
}

export function StabilityEffects({stress}: {stress: Stress}) {
  const {t, i18n} = useTranslation();
  const audit = stress.selection;
  const checks = audit?.stability, physical = stress.issued.physical;
  if (!audit || !checks || !physical) return null;
  const value = Number(stress.issued.value);
  return <section className="forecast-selection">
    <h4>{t("stability.results")}</h4>
    <p>{t("stability.summary", {before:checks.unguarded_switches, after:audit.switches,
      prevented:checks.prevented, returns:checks.fallbacks})}</p>
    <PhysicalStats result={physical} />
    <p>{t("stability.effects")}</p>
    <dl className="liquidity-stats">
      {(["unguarded","pooled","unrestricted"] as const).map(k => {
        const delta = value - Number(checks[k].value);
        return <div key={k} className={delta < 0 ? "coord-down" : undefined}>
          <dt>{t(k === "unrestricted" && stress.contingency ? "incident.flexible" : "stability." + k)}</dt>
          <dd>{delta.toLocaleString(i18n.language, {maximumFractionDigits:4, signDisplay:"exceptZero"})}</dd>
        </div>;
      })}
    </dl>
    <p>{t(stress.contingency ? "incident.note" : "stability.note",
      {actual:stress.issued.produced, full:checks.unrestricted.produced})}</p>
  </section>;
}
