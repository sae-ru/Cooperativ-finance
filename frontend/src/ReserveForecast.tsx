import { useTranslation } from "react-i18next";
import type { ReserveReport } from "./api/risk";
import { decimalCompare, decimalIsPositive, formatDecimal } from "./shared/decimal";

export function ReserveForecast({ data, name }: {
  data: ReserveReport;
  name: (id: string) => string;
}) {
  const { t, i18n } = useTranslation();
  const amount = (n: string) => formatDecimal(n, i18n.language, { maximumFractionDigits: 12 });
  const a = data.adjustment;
  const peak = a?.peak ?? data.outlook;
  if (!peak) return null;
  return <section className="liquidity-cash reserve-forecast">
    <h3>{t(a ? "recovery.dynamic" : "recovery.outlook")}</h3>
    <p>{t("recovery.peak", { scenarios: peak.scenarios, amount: amount(peak.amount), unit: data.unit })}
      {peak.groups.length > 0 && " · " + t("recovery.groups", { names: peak.groups.map(name).join(", ") })}</p>
    {a && <>
      <dl className="liquidity-stats">
        {(["current_need", "future_buffer", "raw_target", "effective_target"] as const).map(k =>
          <div key={k}><dt>{t("recovery." + k)}</dt><dd>{amount(a[k])}</dd></div>)}
      </dl>
      <p>{t("recovery.formula", { waves: data.rules?.adaptive?.future_waves, held: amount(data.held) })}</p>
      {decimalIsPositive(a.above_ceiling) && <p className="reserve-shortfall" role="status">
        {t("recovery.ceiling", { amount: amount(a.above_ceiling), unit: data.unit })}
      </p>}
    </>}
  </section>;
}

type Limits = NonNullable<ReserveReport["adjustment"]>;

export function PayoutLimits({ limits }: { limits: Limits }) {
  const { t, i18n } = useTranslation();
  const amount = (n: string) => formatDecimal(n, i18n.language, { maximumFractionDigits: 12 });
  return <div className="reserve-limits">
    <strong>{t("recovery.limits", { member: amount(limits.member_cap), group: amount(limits.group_cap) })}</strong>
    <p>{t("recovery.extra", { base: amount(limits.base_allocation), extra: amount(limits.extra_allocation),
      cascade: amount(limits.base_secondary) })}</p>
    {limits.state === "NO_GAIN" && <p>{t("recovery.noGain")}</p>}
  </div>;
}

export function SequenceResults({ sequence, unit, floor }: {
  sequence: NonNullable<ReserveReport["sequence"]>;
  unit: string;
  floor: string;
}) {
  const { t, i18n } = useTranslation();
  const amount = (n: string) => formatDecimal(n, i18n.language, { maximumFractionDigits: 12 });
  const columns = ["opening", "inflow", "settled_holds", "paid", "closing",
    "member_cap", "group_cap", "secondary_before", "secondary_after"] as const;
  const depleted = sequence.waves.findIndex(w => decimalCompare(w.closing, floor) <= 0);
  return <section className="reserve-sequence">
    <h3>{t("recovery.sequence")}</h3>
    <p>{t("recovery.assumptions")}</p>
    <div className="table-wrap">
      <table aria-label={t("recovery.sequence")}>
        <thead><tr><th>{t("recovery.wave")}</th>{columns.map(k => <th key={k}>{t("recovery." + k)}</th>)}</tr></thead>
        <tbody>{sequence.waves.map((w, i) => <tr key={i}>
          <th scope="row">{i + 1}</th>
          {columns.map(k => <td key={k} className={
            (k === "secondary_after" && decimalIsPositive(w[k])) ||
            (k === "closing" && decimalCompare(w.closing, floor) <= 0) ? "remaining" : undefined}>
            {k === "closing" ? <strong>{amount(w[k])}</strong> : amount(w[k])}
          </td>)}
        </tr>)}</tbody>
      </table>
    </div>
    {depleted >= 0 && <p className="reserve-shortfall" role="status">
      {t("recovery.depleted", { wave: depleted + 1, floor: amount(floor), unit })}
    </p>}
    <p>{t("recovery.end", { target: amount(sequence.restoration_target),
      gap: amount(sequence.restoration_gap), unit })}</p>
    <p role="status" className={sequence.periods_to_restore === null ? "reserve-shortfall" : "liquidity-mode"}>
      {sequence.periods_to_restore === null ? t("recovery.never")
        : sequence.periods_to_restore === "0" ? t("recovery.restored")
        : t("recovery.time", { periods: sequence.periods_to_restore, amount: amount(sequence.refill), unit })}
    </p>
  </section>;
}
