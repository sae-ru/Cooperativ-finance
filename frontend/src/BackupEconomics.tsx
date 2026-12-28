import {useState} from "react";
import {useTranslation} from "react-i18next";
import type {components} from "./api/schema";
import {FundingFields, FundingReview, fundingInput} from "./BookingFunding";
import {PoolComparison} from "./BookingReserve";
import {decimalAdd, decimalIsNegative, decimalIsPositive, decimalSubtract, formatDecimal} from "./shared/decimal";

type Policy = components["schemas"]["BackupPolicy"];
type Month = components["schemas"]["EconomicMonth"];
type Stress = components["schemas"]["ForecastStress"];
type Reset = { reset: () => void };
type Calendar = "warnings" | "incidents";

const inputs = [
  ["buyer_bps", 5000, 0, 10000], ["refund_every", 3, 0, 120], ["advance_units", 1, 1, 10000],
  ["minimum_bps", 50, 0, 10000], ["signal_bps", 8000, 0, 10000],
  ["memory_bps", 3000, 0, 10000], ["reactive_bps", 5000, 0, 10000],
] as const;
const numbers = Array.from({length:12}, (_, i) => i+1);

export function backupInput(form: FormData): Policy {
  const read = (key: string) => form.getAll("eco_" + key).map(Number);
  const groups = read("risk").map((risk_bps, i) => ({risk_bps, lines: read("lines_" + i)}));
  const rates = read("standby");
  const events = (kind: Calendar) => {
    const list = (key: string) => read(kind + "_" + key);
    const starts = list("start"), durations = list("months"), limits = list("remaining");
    return list("group").map((group, i) => ({
      group, start:starts[i]!, months:durations[i]!, remaining:limits[i]!,
    }));
  };
  const warnings = events("warnings"), incidents = events("incidents");
  const funding = fundingInput(form);
  const values = Object.fromEntries(inputs.map(([key]) => [key, read(key)[0]]));
  return {
    ...values,
    ...(funding && {funding}),
    ...(rates.length > 0 && {standby_bps:rates}),
    ...(groups.length > 0 && {groups}),
    ...(warnings.length > 0 && {warnings}),
    ...(incidents.length > 0 && {incidents}),
  } as Policy;
}

export function invalidBackup(policy: Policy, months: number) {
  const groups = policy.groups ?? [];
  return groups.some(group => group.lines.length < 2)
    || [...(policy.warnings ?? []), ...(policy.incidents ?? [])].some(event =>
      event.group < 1 || event.group > groups.length || event.start + event.months - 1 > months);
}

function GroupEvents({kind, count, reset}: Reset & {kind: Calendar; count: number}) {
  const {t} = useTranslation();
  const [size, setSize] = useState(0);
  const resize = (n: number) => {reset(); setSize(n);};
  return <div className="incident-calendar">
    {Array.from({length:size}, (_, i) => <fieldset key={i}>
      <legend>{t("backup." + kind, {n:i+1})}</legend>
      <div className="liquidity-fields premium-budget">
        <label>{t("backup.object")}
          <input type="number" name={"eco_" + kind + "_group"} min="1" max={count} defaultValue="1" required/>
        </label>
        {(["start", "months", "remaining"] as const).map(key => <label key={key}>
          {t("incident." + key)}
          <input type="number" required min={key === "remaining" ? 0 : 1}
            max={key === "remaining" ? 3 : 120} name={"eco_" + kind + "_" + key}
            defaultValue={key === "start" ? 12 : key === "remaining" ? 0 : 1}/>
        </label>)}
      </div>
    </fieldset>)}
    <div className="premium-switch">
      <button type="button" disabled={size === 12} onClick={() => resize(size+1)}>
        {t("backup." + kind + "Add")}
      </button>
      {size > 0 && <button type="button" onClick={() => resize(size-1)}>
        {t("backup." + kind + "Remove")}
      </button>}
    </div>
  </div>;
}

export function BackupFields({reset}: Reset) {
  const {t} = useTranslation();
  const [enabled, setEnabled] = useState(false);
  const [quotes, setQuotes] = useState(false);
  const [count, setCount] = useState(0);
  const resize = (n: number) => {reset(); setCount(n);};
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
      {t("backup.enable")}
    </label>
    {enabled && <section className="incident-calendar">
      <p>{t("backup.rule")}</p>
      <div className="liquidity-fields premium-budget">
        {inputs.map(([key, value, min, max]) => <label key={key}>
          {t("backup." + key)}
          <input type="number" required name={"eco_" + key} defaultValue={value} min={min} max={max}/>
        </label>)}
      </div>
      <p>{t("backup.settlement")}</p>
      <FundingFields reset={reset} />
      <label className="reserve-check">
        <input type="checkbox" checked={quotes} onChange={e => setQuotes(e.target.checked)} />
        {t("backup.quotes")}
      </label>
      {quotes && <div className="liquidity-fields premium-budget">
        {numbers.map(n => <label key={n}>{t("backup.quote", {n})}
          <input type="number" name="eco_standby" defaultValue={5} min="0" max="10000" required/>
        </label>)}
      </div>}
      <h4>{t("backup.groups")}</h4>
      <p>{t("backup.dependency")}</p>
      {numbers.slice(0,count).map((n, i) => <fieldset key={n}>
        <legend>{t("backup.group", {n})}</legend>
        <div className="liquidity-fields premium-budget">
          <label>{t("backup.risk")}
            <input type="number" name="eco_risk" required min="0" max="10000" defaultValue={8000}/>
          </label>
        </div>
        <div className="backup-lines">
          {numbers.map(line => <label key={line} className="reserve-check">
            <input type="checkbox" name={"eco_lines_" + i} value={line} />
            {t("incident.line", {n:line})}
          </label>)}
        </div>
      </fieldset>)}
      <div className="premium-switch">
        <button type="button" disabled={count === 12} onClick={() => resize(count+1)}>
          {t("backup.add")}
        </button>
        {count > 0 && <button type="button" onClick={() => resize(count-1)}>
          {t("backup.remove")}
        </button>}
      </div>
      {count > 0 && <>
        <GroupEvents kind="warnings" count={count} reset={reset} />
        <GroupEvents kind="incidents" count={count} reset={reset} />
      </>}
    </section>}
  </>;
}

function useAmounts() {
  const {i18n} = useTranslation();
  return (value: number | string) => formatDecimal(String(value), i18n.language, {maximumFractionDigits:8});
}

export function BookingReport({month}: {month: Month}) {
  const {t} = useTranslation();
  const fmt = useAmounts();
  const p = month.decision;
  const rejected = p.best_rejected;
  const accountKeys = ["fee", "draw", "paid", "due", "change"] as const;
  return <>
    <p>{t("backup.active", {warnings:month.warnings.join(", ") || "—",
      incidents:month.incidents.join(", ") || "—"})}</p>
    {month.funding && <FundingReview month={month.funding} fmt={fmt} />}
    <details>
      <summary>{t("backup.review")}</summary>
      <p>{t("backup.counts", {months:p.samples, candidates:p.candidates,
        shared:p.shared, rejected:p.rejected, made:p.selected.length})}</p>
      {rejected && <p>{t("backup.rejected", {buyer:rejected.buyer, maker:rejected.maker,
        net:fmt(rejected.net)})}</p>}
      <ul>{p.selected.map((q,i) => <li key={i}>
        <strong>{t("backup.selected", {buyer:q.buyer, lot:q.lot, maker:q.maker, net:fmt(q.net)})}</strong>
        {q.raw_net != null && <> {t("fund.raw", {amount:fmt(q.raw_net)})}</>}
        {" "}{t("backup.factors", {groups:q.groups.join(", ") || "—", signal:fmt(q.signal),
          unmet:fmt(q.unmet), ready:fmt(q.ready), survival:fmt(q.survival),
          opportunity:fmt(q.opportunity), fee:fmt(q.fee)})}
      </li>)}</ul>
    </details>
    <details>
      <summary>{t("backup.ledger")}</summary>
      <p>{t("backup.released", {refund:fmt(month.totals.refunded),
        cash:fmt(month.totals.cash_back), used:fmt(month.totals.rush_change)})}</p>
      <div className="coverage-scroll">
        <table aria-label={t("backup.ledger")}>
          <thead><tr><th scope="col">{t("backup.party")}</th>
            {accountKeys.map(k => <th scope="col" key={k}>{t("backup."+k)}</th>)}
            <th scope="col">{t("backup.rushChange")}</th>
            <th scope="col">{t("backup.refund")}</th><th scope="col">{t("backup.cash")}</th>
          </tr></thead>
          <tbody>{month.lines.map((line,i) => (["buyer","maker"] as const).map(role =>
            <tr key={i+role}>
              <th scope="row">{t("backup."+role,{n:i+1})}</th>
              {accountKeys.map(k => <td key={k} data-title={t("backup."+k)}>{fmt(line[role][k])}</td>)}
              <td data-title={t("backup.rushChange")}>{role === "maker" ? fmt(line.rush_change) : "—"}</td>
              <td data-title={t("backup.refund")}>{role === "maker" ? fmt(line.refunded) : "—"}</td>
              <td data-title={t("backup.cash")}>{role === "maker" ? line.cash_back : "—"}</td>
            </tr>
          ))}</tbody>
        </table>
      </div>
    </details>
  </>;
}

export function BackupComparison({stress}: {stress: Stress}) {
  const {t} = useTranslation();
  const fmt = useAmounts();
  const a = stress.issued.economics, c = stress.contingency;
  if (!a || !c) return null;
  const b = a.totals;
  const due = decimalAdd(b.maker.due, b.buyer.due);
  const modes = ["issued", "uncalibrated", "prior_only", "self_funded", "invoiced",
    "unfiltered", "blind", "reactive", "retained", "producer_only"] as const;
  const funding = a.funding;
  return <section className="backup-comparison">
    <PoolComparison stress={stress} fmt={fmt}/>
    <h4>{t("backup.effect")}</h4>
    {funding && <>
      <p>{t("fund.summary", {requested:funding.requested, reserved:funding.reserved,
        skipped:funding.declined_fees + funding.declined_work, paid:fmt(funding.donated),
        raw:fmt(funding.raw_net)})}</p>
      <p>{t("fund.warning")}</p>
    </>}
    <p>{t("backup.expected", {value:fmt(a.expected_net), shared:a.selected_shared,
      actual:fmt(decimalSubtract(stress.issued.value, c.reactive.value))})}</p>
    <p>{t("backup.amounts", {buyer:fmt(b.buyer.fee), maker:fmt(b.maker.fee),
      refund:fmt(b.refunded), cash:fmt(b.cash_back)})}</p>
    {decimalIsPositive(due) && <p className="premium-warning">{t("backup.debt",{amount:fmt(due)})}</p>}
    <div className="coverage-scroll">
      <table aria-label={t("backup.effect")}>
        <thead><tr><th>{t("backup.variant")}</th>
          {["standby","standby_lost","made","produced","value"].map(k =>
            <th scope="col" key={k}>{t("incident."+k)}</th>)}
          <th scope="col">{t("backup.delta")}</th>
          {funding && <><th scope="col">{t("fund.paid")}</th>
            <th scope="col">{t("backup.due")}</th></>}
        </tr></thead>
        <tbody>{modes.map(k => {
          const result = k === "issued" ? stress.issued : c[k];
          if (!result?.emergency) return null;
          const delta = decimalSubtract(stress.issued.value, result.value);
          return <tr key={k} aria-current={k === "issued" || undefined}>
            <th scope="row">{t("backup."+k)}</th>
            {(["standby","standby_lost","made"] as const).map(key =>
              <td key={key} data-title={t("incident."+key)}>{result.emergency![key]}</td>)}
            <td data-title={t("incident.produced")}>{result.produced}</td>
            <td data-title={t("incident.value")}>{fmt(result.value)}</td>
            <td data-title={t("backup.delta")} className={decimalIsNegative(delta) ? "coord-down" : undefined}>
              {k === "issued" ? "—" : fmt(delta)}
            </td>
            {funding && <><td data-title={t("fund.paid")}>{fmt(result.economics?.funding?.donated ?? 0)}</td>
              <td data-title={t("backup.due")}>{fmt(decimalAdd(result.economics?.totals.buyer.due ?? "0",
                result.economics?.totals.maker.due ?? "0"))}</td></>}
          </tr>;
        })}</tbody>
      </table>
    </div>
  </section>;
}
