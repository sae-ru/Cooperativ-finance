import { useTranslation } from "react-i18next";
import type { ReserveReport } from "./api/risk";
import { decimalAdd, decimalCompare, decimalIsPositive, formatDecimal } from "./shared/decimal";

type Common = { name: (id: string) => string; days: number; unit: string };
type Projection = NonNullable<ReserveReport["distress"]>;

export function DebtSummary({ debt, name, days, unit, projected }: Common & {
  debt: NonNullable<ReserveReport["arrears"]>; projected?: boolean;
}) {
  const { t, i18n } = useTranslation();
  const amount = (n: string) => formatDecimal(n, i18n.language, { maximumFractionDigits: 12 });
  const title = t(projected ? "distress.final" : "distress.current");
  return <section className="liquidity-cash debt-summary">
    <h3>{title}</h3>
    {debt.count === 0 ? <p>{t("distress.empty")}</p> : <>
      <dl className="liquidity-stats">
        <div><dt>{t("distress.arrears")} · {unit}</dt><dd>{amount(debt.total)}</dd></div>
        <div><dt>{t("distress.aged", {days})}</dt><dd>{amount(debt.over_horizon)}</dd></div>
        <div><dt>{t("distress.debtors")}</dt><dd>{debt.members.length}</dd></div>
        <div><dt>{t("distress.contracts")}</dt><dd>{debt.count}</dd></div>
      </dl>
      <details><summary>{t("distress.members")}</summary>
        <p>{t("distress.ageHelp")}</p>
        <div className="table-wrap liquidity-budgets"><table aria-label={title}>
          <thead><tr>
            <th>{t("reserve.member")}</th><th>{t("distress.contracts")}</th>
            <th>{t("distress.oldest_days")}</th><th>{t("distress.arrears")}</th>
            <th>{t("distress.aged",{days})}</th>
          </tr></thead>
          <tbody>{debt.members.map(m => <tr key={m.member_id}>
            <th scope="row">{name(m.member_id)}</th><td>{m.count}</td>
            <td>{m.oldest_days}</td><td>{amount(m.amount)}</td><td>{amount(m.over_horizon)}</td>
          </tr>)}</tbody>
        </table></div>
      </details>
    </>}
  </section>;
}

export function DistressResults({data, unit, name, days, floor, relapse, pause}: Common & {
  data: Projection; floor: string; relapse: number; pause: boolean;
}) {
  const { t, i18n } = useTranslation();
  const amount = (n: string) => formatDecimal(n, i18n.language, { maximumFractionDigits: 12 });
  const debt = ["opening_arrears", "old_paid", "old_unpaid", "new_due", "new_paid",
    "new_unpaid", "arrears", "persistent_debtors", "oldest_days"] as const;
  const cash = ["opening", "inflow", "settled_holds", "paid", "closing",
    "opening_cash", "closing_cash", "before_support", "deferred"] as const;
  const depleted = data.periods.findIndex(w => decimalCompare(w.closing, floor) <= 0);
  const table = (label: string, columns: typeof debt | typeof cash) =>
    <div className="table-wrap"><table aria-label={label}>
      <thead><tr><th>{t("distress.period")}</th>
        {columns.map(k => <th key={k}>{t("distress." + k)}</th>)}</tr></thead>
      <tbody>{data.periods.map((w, i) => <tr key={i}>
        <th scope="row">{i+1}{w.shock && <span className="distress-shock">{t("distress.shock")}</span>}</th>
        {columns.map(k => {
          const value = w[k];
          return <td key={k} className={k === "arrears" && decimalIsPositive(w.arrears) ? "remaining" : undefined}>
            {typeof value === "string" ? amount(value) : value}
          </td>;
        })}
      </tr>)}</tbody>
    </table></div>;
  return <section className="reserve-sequence">
    <h3>{t("distress.path")}</h3>
    {relapse > 0 && <p className={data.relapse_during_recovery ? "reserve-shortfall" : "liquidity-mode"} role="status">
      {t(data.relapse_during_recovery ? "distress.hit" : "distress.miss", {period:relapse})}
    </p>}
    <p>{t("distress.streak", {periods:data.longest_streak})}</p>
    {table(t("distress.path"), debt)}
    {pause && <p className="reserve-shortfall">{t("distress.paused", {
      amount:amount(decimalAdd(...data.periods.map(p => p.deferred))), unit,
    })}</p>}
    <h3>{t("distress.cash")}</h3>
    {table(t("distress.cash"), cash)}
    {depleted >= 0 && <p className="reserve-shortfall">{t("recovery.depleted", {
      wave:depleted+1, floor:amount(floor), unit,
    })}</p>}
    <p>{t("distress.gap", {target:amount(data.restoration_target), gap:amount(data.restoration_gap), unit})}</p>
    <p className={data.periods_to_restore === null ? "reserve-shortfall" : "liquidity-mode"}>
      {data.periods_to_restore === null ? t("recovery.never") :
        data.periods_to_restore === "0" ? t("recovery.restored") :
        t("recovery.time", { periods:data.periods_to_restore, amount:amount(data.refill), unit })}
    </p>
    {!decimalIsPositive(data.restoration_gap) && data.final_arrears.count > 0 &&
      <p className="reserve-shortfall">{t("distress.notCured")}</p>}
    <DebtSummary projected debt={data.final_arrears} name={name} days={days} unit={unit} />
  </section>;
}
