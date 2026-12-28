import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { JointReport } from "./api/risk";
import { SelectionFields, selectionInput } from "./ForecastSelection";
import { StabilityEffects } from "./ForecastStability";
import { ContingencyComparison } from "./ProductionIncidents";

type Stress = NonNullable<JointReport["forecast_stress"]>;
type Costs = Stress["issued"]["costs"];
type Shock = NonNullable<NonNullable<JointReport["experiment"]["demand"]>["shocks"]>[number];

const parameters = [
  ["trigger", 1, 3, 1], ["confirm", 0, 6, 2], ["bias", -3, 3, 0],
  ["booking_bps", 0, 10000, 5], ["rush_bps", 0, 10000, 100],
] as const;

export function revisionInput(form: FormData) {
  const n = (name: string) => Number(form.get("revision_" + name));
  return {
    trigger: n("trigger"), confirm: n("confirm"), bias: n("bias"),
    booking_bps: n("booking_bps"), rush_bps: n("rush_bps"),
    ...(form.has("selection_lookback") && {selection: selectionInput(form)}),
  };
}

export function shocksInput(form: FormData): Shock[] {
  const values = (key: keyof Shock) => form.getAll("shock_" + key).map(Number);
  const months = values("months"), lots = values("lots"), lines = values("lines");
  return values("start").map((start, i) => ({
    start, months: months[i]!, lots: lots[i]!, lines: lines[i]!,
  }));
}

export function validSchedule(shocks: Shock[], months: number) {
  const ordered = [...shocks].sort((a, b) => a.start - b.start);
  return ordered.every((shock, i) =>
    shock.start + shock.months <= (ordered[i+1]?.start ?? months + 1));
}

export function RevisionFields({reset}: {reset: () => void}) {
  const {t} = useTranslation();
  const [enabled, setEnabled] = useState(false);
  const [count, setCount] = useState(0);
  function resize(n: number) {
    reset();
    setCount(n);
  }
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
      {t("revision.enable")}
    </label>
    {enabled && <section className="forecast-revision">
      <p>{t("revision.rule")}</p>
      <div className="liquidity-fields premium-budget">
        {parameters.map(([key, min, max, value]) => (
          <label key={key}>{t("revision." + key)}
            <input type="number" name={"revision_" + key} min={min} max={max} defaultValue={value} required />
          </label>
        ))}
      </div>
      <p>{t("revision.pricing")}</p>
      <SelectionFields reset={reset} />
      <h4>{t("revision.shocks")}</h4>
      <p>{t("revision.shockHint")}</p>
      {Array.from({length: count}, (_, i) => (
        <fieldset key={i}>
          <legend>{t("revision.shock", {n:i+1})}</legend>
          <div className="liquidity-fields premium-budget">
            <label>{t("revision.start")}
              <input type="number" name="shock_start" min="1" max="120" defaultValue={5+i*4} required />
            </label>
            <label>{t("revision.duration")}
              <input type="number" name="shock_months" min="1" max="120" defaultValue="4" required />
            </label>
            <label>{t("revision.lots")}
              <input type="number" name="shock_lots" min="0" max="3" defaultValue={i%2 ? 3 : 0} required />
            </label>
            <label>{t("revision.lines")}
              <input type="number" name="shock_lines" min="1" max="12" defaultValue="12" required />
            </label>
          </div>
        </fieldset>
      ))}
      <div className="premium-switch">
        <button type="button" disabled={count >= 12} onClick={() => resize(count + 1)}>{t("revision.add")}</button>
        {count > 0 && <button type="button" onClick={() => resize(count - 1)}>{t("revision.remove")}</button>}
      </div>
    </section>}
  </>;
}

export function CostBreakdown({costs}: {costs: Costs}) {
  const {t, i18n} = useTranslation();
  return <dl className="liquidity-stats">
    {(["over", "under", "changes", "idle", "blocked", "booking", "unused", "rush", "total"] as const)
      .map(k => <div key={k}>
        <dt>{t("revision." + k)}</dt>
        <dd>{Number(costs[k]).toLocaleString(i18n.language, {maximumFractionDigits:4})}</dd>
      </div>)}
  </dl>;
}

export function ForecastComparison({stress}: {stress: Stress}) {
  const {t, i18n} = useTranslation();
  const format = (n: number | string) => Number(n).toLocaleString(i18n.language, {maximumFractionDigits:4});
  const issued = stress.issued;
  const rolling = stress.selection?.methods.find(m => m.method === "WINDOW")?.result;
  const plans = [
    {key:"static", row:stress.static},
    ...(stress.selection ? [{key:"manual", row:stress.selection.manual}] : []),
    {key:"issued", row:issued}, {key:"exact", row:stress.exact},
  ];
  const metrics = ["error", "shortfall", "idle", "total", "current", "additional", "recovered",
    "produced", "waiting", "lost", "net_margin", "value"] as const;
  return <section className="forecast-revision">
    <h4>{t("revision.results")}</h4>
    <p>{t(stress.selection ? "selection.benchmark" : "revision.benchmark")}</p>
    {stress.selection && <p>{t("selection.delta", {
      change: format(Number(issued.value) - Number(stress.selection.manual.value)),
    })}</p>}
    {rolling && <p className={Number(issued.value) < Number(rolling.value) ? "premium-warning" : "liquidity-mode"}>
      {t("selection.effects", {
        booking: format(Number(rolling.value) - Number(stress.static.value)),
        switching: format(Number(issued.value) - Number(rolling.value)),
      })}
      {Number(issued.value) < Number(rolling.value) && <strong> {t("selection.lower")}</strong>}
    </p>}
    <p><strong>{t("revision.delta", {
      fixed:format(Number(issued.value) - Number(stress.static.value)),
      exact:format(Number(issued.value) - Number(stress.exact.value)),
    })}</strong></p>
    <div className="coverage-scroll">
      <table aria-label={t("revision.results")}>
        <thead><tr>
          <th>{t("revision.metric")}</th>
          {plans.map(p => <th key={p.key} scope="col">{t("revision." + p.key)}</th>)}
        </tr></thead>
        <tbody>{metrics.map(key => <tr key={key}>
          <th scope="row">{t("revision." + key)}</th>
          {plans.map(({key: p, row}) => {
            const value = key === "idle" || key === "total" ? row.costs[key] : row[key];
            return <td data-title={t("revision." + p)} key={p}>
              {p === "issued" ? <strong>{format(value)}</strong> : format(value)}
            </td>;
          })}
        </tr>)}</tbody>
      </table>
    </div>
    <StabilityEffects stress={stress} />
    <ContingencyComparison stress={stress} />
    <h4>{t("revision.breakdown")}</h4>
    <CostBreakdown costs={issued.costs}/>
    <p>{t("revision.note")}</p>
  </section>;
}
