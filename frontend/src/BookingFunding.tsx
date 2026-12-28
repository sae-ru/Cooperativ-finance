import {useState} from "react";
import {useTranslation} from "react-i18next";
import type {components} from "./api/schema";
import {decimalAdd} from "./shared/decimal";
import {PoolFields, PoolMonth, poolInput} from "./BookingReserve";

type Policy = components["schemas"]["BookingFunding"];
type Month = components["schemas"]["FundingMonth"];
type Pledge = components["schemas"]["Pledge"];
type Amount = (v: string | number) => string;

export function fundingInput(form: FormData): Policy | undefined {
  if (!form.has("fund_lookback")) return;
  const number = (key: string) => Number(form.get("fund_" + key));
  const rows = (key: string) => form.getAll("pledge_" + key);
  const pool = poolInput(form);
  const pledges = rows("role").map((role, i) => ({
    role: role as Pledge["role"], line: Number(rows("line")[i]),
    monthly: Number(rows("monthly")[i]), limit: Number(rows("limit")[i]),
    start: Number(rows("start")[i]),
    ...(rows("through")[i] && {through: Number(rows("through")[i])}),
  }));
  return {
    lookback: number("lookback"), prior_bps: number("prior_bps"), prior_lots: number("prior_lots"),
    ...(pledges.length > 0 && {pledges}),
    ...(pool && {pool}),
  };
}

export function invalidPledges(policy: Policy, months: number) {
  const seen = new Set<string>();
  for (const p of [...(policy.pledges ?? []), ...(policy.pool?.contributors ?? [])]) {
    const key = p.role + p.line;
    if (seen.has(key) || (p.through ?? months) < p.start || (p.through ?? months) > months) return true;
    seen.add(key);
  }
  return false;
}

export function FundingFields({reset}: {reset: () => void}) {
  const {t} = useTranslation();
  const [enabled, setEnabled] = useState(false);
  const [donors, setDonors] = useState<number[]>([]);
  const resize = (rows: number[]) => { setDonors(rows); reset(); };
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => {
        setEnabled(e.target.checked);
        resize([]);
      }} />
      {t("fund.enable")}
    </label>
    {enabled && <section className="incident-calendar">
      <p>{t("fund.rule")}</p>
      <div className="liquidity-fields premium-budget">
        {([["lookback", 12, 1, 120], ["prior_bps", 2500, 0, 10000], ["prior_lots", 2, 1, 120]] as const)
          .map(([key, value, min, max]) => <label key={key}>{t("fund." + key)}
            <input type="number" name={"fund_" + key} defaultValue={value} min={min} max={max} required/>
          </label>)}
      </div>
      <h4>{t("fund.pledges")}</h4>
      <p>{t("fund.consent")}</p>
      {donors.map((id, i) => <fieldset key={id}>
        <legend>{t("fund.donor", {n:i+1})}</legend>
        <div className="liquidity-fields premium-budget">
          <label>{t("fund.role")}
            <select name="pledge_role" defaultValue="maker">
              <option value="maker">{t("fund.maker")}</option>
              <option value="buyer">{t("fund.buyer")}</option>
            </select>
          </label>
          {([["line", 12], ["monthly", 10000], ["limit", 1000000], ["start", 120], ["through", 120]] as const)
            .map(([key, max]) => <label key={key}>{t("fund." + key)}
              <input type="number" name={"pledge_" + key} min={1} max={max} required={key !== "through"}
                defaultValue={key === "start" ? 1 : ""}/>
            </label>)}
        </div>
        <button type="button" onClick={() => resize(donors.filter(n => n !== id))}>
          {t("fund.remove", {n:i+1})}
        </button>
      </fieldset>)}
      <button type="button" disabled={donors.length === 24}
        onClick={() => resize([...donors, (donors.at(-1) ?? 0)+1])}>{t("fund.add")}</button>
      <PoolFields reset={reset}/>
    </section>}
  </>;
}

export function FundingReview({month, fmt}: {month: Month; fmt: Amount}) {
  const {t} = useTranslation();
  const c = month.calibration;
  const keys = ["requested","reserved","buyer_room","buyer_charge","maker_room","maker_charge"] as const;
  const groups = new Map<string, {gift: Month["gifts"][number]; total:string}>();
  for (const gift of month.gifts) {
    const key = [gift.role,gift.line,gift.recipient,gift.target,gift.standby].join("-");
    groups.set(key, {gift, total:decimalAdd(groups.get(key)?.total ?? "0", gift.amount)});
  }
  return <>
    {month.pool && <PoolMonth pool={month.pool} fmt={fmt}/>}
    <details>
    <summary>{t("fund.review")}</summary>
    <p>{t("fund.history", {months:c.months, lots:c.lots, expected:fmt(c.expected),
      actual:fmt(c.realized), factor:fmt(c.factor)})}</p>
    <p>{t("fund.positive", {n:c.positive_months})} {c.limited && t("fund.limited")}</p>
    <p>{t("fund.skipped", {fees:month.declined_fees, work:month.declined_work, gap:fmt(month.unfunded)})}</p>
    <div className="coverage-scroll">
      <table aria-label={t("fund.review")}>
        <thead><tr><th scope="col">{t("fund.line")}</th>
          {keys.map(key => <th key={key} scope="col">{t("fund."+key)}</th>)}
        </tr></thead>
        <tbody>{month.lines.map((row,i) => <tr key={i}>
          <th scope="row">{i+1}</th>
          {keys.map(key => <td key={key} data-title={t("fund."+key)}
            className={key === "reserved" && row.reserved < row.requested ? "coord-down" : undefined}>
            {fmt(row[key])}
          </td>)}
        </tr>)}</tbody>
      </table>
    </div>
    <h5>{t("fund.paid")}</h5>
    {groups.size === 0 ? <p>{t("fund.none")}</p> : <ul>
      {Array.from(groups, ([key, {gift, total}]) => <li key={key}>
        {t("backup."+gift.role,{n:gift.line})} → {t("backup."+gift.recipient,{n:gift.target})}
        {" · "}{t(gift.standby ? "fund.backup" : "fund.primary")} · {fmt(total)}
      </li>)}
    </ul>}
    </details>
  </>;
}
