import { useState } from "react";
import { useTranslation } from "react-i18next";
import { forecastInput } from "./DemandForecast";
import type { JointReport } from "./api/risk";

type Trial = JointReport["trials"][number];
type Audit = NonNullable<NonNullable<Trial["demand"]>["priority"]>;
type Impact = Audit["totals"];
type Policy = NonNullable<NonNullable<JointReport["experiment"]["demand"]>["priority"]>;

export function orderInput(form: FormData): Policy {
  return {
    ...(form.has("forecast_window") && {forecast:forecastInput(form)}),
    urgent_lots: Number(form.get("urgent_lots")),
    new_bps: Number(form.get("new_bps")),
    wait_cost_bps: Number(form.get("wait_cost_bps")),
    ...(form.has("first_months") && {
      first_months: form.getAll("first_months").map(Number),
      urgent_by_buyer: form.getAll("urgent_by_buyer").map(Number),
    }),
  };
}

export function OrderFields() {
  const { t } = useTranslation();
  const [individual, toggle] = useState(false);
  const [urgent, setUrgent] = useState(1);
  return (
    <section className="backlog-fields order-fields">
      <h3>{t("orders.settings")}</h3>
      <p>{t("orders.terms")}</p>
      <div className="liquidity-fields premium-budget">
        <label>{t("orders.urgent_lots")}
          <input type="number" name="urgent_lots" required min={0} max={3} defaultValue={1}
            readOnly={individual} onChange={e => setUrgent(Number(e.target.value))}/>
        </label>
        <label>{t("orders.new_bps")}
          <input type="number" name="new_bps" required min={0} max={10000} defaultValue={5000}/>
        </label>
        <label>{t("orders.wait_cost_bps")}
          <input type="number" name="wait_cost_bps" required min={0} max={10000} defaultValue={750}/>
        </label>
      </div>
      <p>{t("orders.price")}</p>
      <label className="reserve-check">
        <input type="checkbox" checked={individual} onChange={e => toggle(e.target.checked)}/>
        {t("orders.individual")}
      </label>
      {individual && <>
        <p>{t("orders.stagger")}</p>
        <div className="order-buyers">
          {[1,1,1,1,1,1,1,1,1,3,5,9].map((start,i) => (
            <div key={i}>
              <label>{t("orders.start",{number:i+1})}
                <input name="first_months" type="number" required defaultValue={start} min={1} max={120}/>
              </label>
              <label>{t("orders.rush",{number:i+1})}
                <input name="urgent_by_buyer" type="number" required defaultValue={urgent} min={0} max={3}/>
              </label>
            </div>
          ))}
        </div>
      </>}
    </section>
  );
}

function useAmount() {
  const { i18n } = useTranslation();
  const format = new Intl.NumberFormat(i18n.language, {maximumFractionDigits:4});
  return (value:number | string) => format.format(Number(value));
}

const filled = {urgent:"urgent_filled", first:"first_filled", protected:"protected_filled"} as const;
const groups = ["urgent", "first", "protected"] as const;
const losses = ["displaced", "urgent_displaced", "first_displaced", "local_shortfall"] as const;
const values = ["late_value", "wait_loss"] as const;
const columns = [...groups, ...losses, ...values] as const;
type Metric = (typeof columns)[number];

function metrics(reference:string) {
  return reference.startsWith("LOCAL") ? columns.filter(k => k !== "local_shortfall") : columns;
}

function metric(row:Impact, key:Metric, fmt:ReturnType<typeof useAmount>) {
  if (key === "first" || key === "urgent" || key === "protected") {
    return fmt(row[filled[key]]) + " / " + fmt(row[key]);
  }
  return fmt(row[key]);
}

export function OrderComparison({recovery, guarded}:{recovery:Trial; guarded:Trial}) {
  const { t } = useTranslation();
  const fmt = useAmount();
  return <section className="order-comparison">
    <h3>{t("orders.pairs")}</h3>
    <p>{t("orders.pairNote")}</p>
    <div className="coverage-scroll">
      <table>
        <thead><tr>
          <th>{t("orders.rule")}</th><th>{t("backlog.recovered")}</th>
          {losses.map(k => <th key={k}>{t("orders."+k)}</th>)}
          <th>{t("orders.value")}</th>
        </tr></thead>
        <tbody>
          {[recovery,guarded].map(row => {
            const a = row.demand?.priority;
            return row.demand && a && <tr key={row.mode}>
              <th scope="row">{t(row === recovery ? "orders.fifo" : "orders.guarded")}</th>
              <td data-title={t("backlog.recovered")}>{fmt(row.demand.totals.recovered)}</td>
              {losses.map(k => <td data-title={t("orders."+k)} key={k}>
                {fmt(a.totals[k])}
              </td>)}
              <td data-title={t("orders.value")}>{fmt(a.value)}</td>
            </tr>;
          })}
        </tbody>
      </table>
    </div>
  </section>;
}

export function OrderStats({impact,reference}:{impact:Impact;reference:string}) {
  const { t } = useTranslation();
  const fmt = useAmount();
  return <dl className="liquidity-stats">
    {metrics(reference).map(k => (
      <div key={k} className={losses.some(l => l === k && impact[l] > 0) ? "coord-down" : undefined}>
        <dt>{t("orders."+k)}</dt><dd>{metric(impact,k,fmt)}</dd>
      </div>
    ))}
  </dl>;
}

export function OrderResults({audit, policy, mode}:{audit:Audit; policy:Policy; mode:string}) {
  const { t } = useTranslation();
  const fmt = useAmount();
  return <section className="backlog-results order-results">
    <h3>{t("orders.title")} · {t("joint."+mode)}</h3>
    <p>{t("orders.reference",{name:t("joint."+audit.reference)})}</p>
    <OrderStats impact={audit.totals} reference={audit.reference}/>
    <dl className="liquidity-stats">
      {(["value","difference"] as const).map(k => (
        <div key={k} className={Number(audit[k]) < 0 ? "coord-down" : undefined}>
          <dt>{t("orders."+k)}</dt><dd>{fmt(audit[k])}</dd>
        </div>
      ))}
    </dl>
    <p>{t("orders.economy",{rate:fmt(policy.wait_cost_bps)})}</p>
    <details>
      <summary>{t("orders.members")}</summary>
      <div className="coverage-scroll">
        <table>
          <thead><tr>
            <th>{t("reserve.member")}</th><th>{t("orders.firstMonth")}</th>
            {metrics(audit.reference).map(k => <th key={k}>{t("orders."+k)}</th>)}
          </tr></thead>
          <tbody>
            {audit.buyers.map((b,i) => <tr key={i}>
              <th scope="row">{t("routing.BUYER",{number:i+1})}</th>
              <td data-title={t("orders.firstMonth")}>{policy.first_months?.[i] ?? 1}</td>
              {metrics(audit.reference).map(k => <td key={k} data-title={t("orders."+k)}>{metric(b,k,fmt)}</td>)}
            </tr>)}
          </tbody>
        </table>
      </div>
    </details>
  </section>;
}
