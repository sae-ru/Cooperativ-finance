import { useTranslation } from "react-i18next";
import { InsuranceChart } from "./InsuranceChart";
import { CostBreakdown, RevisionFields, revisionInput } from "./ForecastRevision";
import { SelectionResults } from "./ForecastSelection";
import { PhysicalStats } from "./ForecastStability";
import { IncidentReport } from "./ProductionIncidents";
import type { JointReport } from "./api/risk";

type Trial = JointReport["trials"][number];
type Month = Trial["timeline"][number];
type Policy = NonNullable<NonNullable<NonNullable<JointReport["experiment"]["demand"]>["priority"]>["forecast"]>;

const fields = [
  ["window", 1, 24, 8], ["season", 0, 12, 4], ["horizon", 1, 12, 3],
  ["buffer_bps", 0, 10000, 5000], ["max_extra", 0, 3, 2],
] as const;

export function forecastInput(form: FormData): Policy {
  const number = (key: keyof Policy) => Number(form.get("forecast_" + key));
  return {
    window: number("window"), season: number("season"), horizon: number("horizon"),
    buffer_bps: number("buffer_bps"), max_extra: number("max_extra"),
    ...(form.has("revision_trigger") && {revision: revisionInput(form)}),
  };
}

export function ForecastFields({reset}: {reset: () => void}) {
  const { t } = useTranslation();
  return (
    <section className="backlog-fields order-fields forecast-fields">
      <h3>{t("capacityPlan.settings")}</h3>
      <p>{t("capacityPlan.forecastNote")}</p>
      <div className="liquidity-fields premium-budget">
        {fields.map(([key, min, max, value]) => (
          <label key={key}>{t("capacityPlan." + key)}
            <input type="number" name={"forecast_" + key} min={min} max={max} defaultValue={value} required/>
          </label>
        ))}
      </div>
      <p>{t("capacityPlan.limits")}</p>
      <RevisionFields reset={reset} />
    </section>
  );
}

const lines = ["predicted", "error", "reserved", "shortfall", "quota", "used", "current", "received"] as const;

function Outlook({ values, month }: { values: number[]; month: number }) {
  const { t } = useTranslation();
  return <ol className="capacity-outlook">
    {values.map((value, i) => (
      <li key={i}>
        <span>{t("capacityPlan.month", { number: month + i + 1 })}</span>
        <b>{t("capacityPlan.lots", { amount:value })}</b>
        <meter min={0} max={36} value={value} aria-label={t("capacityPlan.month",{number:month+i+1})}/>
      </li>
    ))}
  </ol>;
}

export function ForecastResults({plan, reserved, index, select, selection}: {
  plan: Trial; reserved: Trial; index:number; select:(i:number)=>void;
  selection: NonNullable<JointReport["forecast_stress"]>["selection"];
}) {
  const { t, i18n } = useTranslation();
  const f = reserved.forecast;
  const demand = reserved.demand;
  if (!f || !demand?.priority || !plan.forecast) return null;
  const impact = demand.priority.totals;
  const fmt = (n: number) => n.toLocaleString(i18n.language, {maximumFractionDigits:2});
  const restored = demand.totals.recovered;
  const row = reserved.timeline[index]!;
  const figures = {
    observedTotal:demand.totals.arrivals, current: f.current, delayed:f.used - f.current - restored, recovered:restored,
    displaced:impact.displaced, urgent:impact.urgent_displaced, first:impact.first_displaced, local:impact.local_shortfall,
    errorMean:f.error/reserved.timeline.length, shortfall:f.shortfall,
    quota:f.quota, used:f.used,
  };
  return <section className="backlog-results capacity-results">
    <h3>{t("capacityPlan.title")}</h3>
    <p>{t("capacityPlan.pair",{before:fmt(plan.produced),after:fmt(reserved.produced),
      change:fmt(reserved.produced-plan.produced)})}</p>
    <dl className="liquidity-stats">
      {Object.entries(figures).map(([k,v]) => (
        <div key={k} className={v && ["displaced","urgent","first","local","shortfall"].includes(k) ? "coord-down":undefined}>
          <dt>{t("capacityPlan."+k)}</dt><dd>{fmt(v)}</dd>
        </div>
      ))}
    </dl>
    <p>{t("capacityPlan.accounting")}</p>
    <h4>{t("capacityPlan.chart")} · {t("joint.RESERVED")}</h4>
    <ul className="capacity-legend">
      <li>{t("capacityPlan.observed")} <b>{row.demand?.arrivals}</b></li>
      <li>{t("capacityPlan.predicted")} <b>{row.forecast?.predicted}</b></li>
      <li>{t("capacityPlan.used")} <b>{row.forecast?.used}</b></li>
    </ul>
    <InsuranceChart index={index} select={select} label={t("capacityPlan.chart")}
      sliderLabel={t("capacityPlan.select")}
      values={reserved.timeline.map(m => [m.demand!.arrivals, m.forecast!.used, m.forecast!.predicted])}/>
    {selection && <SelectionResults audit={selection} index={index} lines={row.forecast?.lines} />}
    <h4>{t("capacityPlan.outlook")}</h4>
    <Outlook values={f.outlook} month={reserved.timeline.length}/>
    <details>
      <summary>{t("capacityPlan.lines")}</summary>
      <p>{t("capacityPlan.lineNote")}</p>
      <div className="coverage-scroll">
        <table>
          <thead><tr><th>{t("capacityPlan.line")}</th>
            {lines.map(k => <th key={k}>{t("capacityPlan."+k)}</th>)}
            {f.line_costs && <><th>{t("revision.changes")}</th><th>{t("revision.total")}</th></>}
          </tr></thead>
          <tbody>{f.buyers.map((line,i) => (
            <tr key={i}><th scope="row">{i+1}</th>
              {lines.map(k => <td data-title={t("capacityPlan."+k)} key={k}>{fmt(line[k])}</td>)}
              {f.line_costs && <>
                <td data-title={t("revision.changes")}>{f.line_costs[i]?.changes}</td>
                <td data-title={t("revision.total")}>{Number(f.line_costs[i]?.total).toLocaleString(i18n.language, {maximumFractionDigits:4})}</td>
              </>}
            </tr>
          ))}</tbody>
        </table>
      </div>
    </details>
  </section>;
}

export function MonthlyCapacity({row}: { row: Month }) {
  const {t,i18n} = useTranslation();
  const f = row.forecast;
  if (!f || !row.demand) return null;
  return <section className="backlog-month capacity-month">
    <h3>{t("capacityPlan.monthTitle")}</h3>
    <p>{t("capacityPlan.actual",{predicted:f.predicted,actual:row.demand.arrivals,
      capacity:row.incident?.totals.installed ?? f.capacity})}</p>
    {row.incident && <IncidentReport incident={row.incident} month={row.month} />}
    <dl className="liquidity-stats">
      {(["reserved","protected","shortfall","quota","free_stock","eligible","affordable","used","current"] as const).map(k =>
        <div key={k}><dt>{t("capacityPlan."+k)}</dt><dd>{f[k].toLocaleString(i18n.language)}</dd></div>
      )}
    </dl>
    {f.physical && <PhysicalStats result={f.physical} />}
    <p>{t("capacityPlan.money",{spent:f.spent,wages:f.wages,gain:f.maker_surplus})}</p>
    {f.costs && <CostBreakdown costs={f.costs}/>}
    <h4>{t("capacityPlan.next")}</h4>
    <Outlook values={f.outlook} month={row.month}/>
  </section>;
}
