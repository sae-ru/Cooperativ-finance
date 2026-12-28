import {useState} from "react";
import {useTranslation} from "react-i18next";
import type {components} from "./api/schema";
import {decimalAdd, decimalIsPositive, decimalSubtract} from "./shared/decimal";

type Policy = components["schemas"]["BookingReserve"];
type Month = components["schemas"]["ReserveMonth"];
type Stress = components["schemas"]["ForecastStress"];
type Role = components["schemas"]["Pledge"]["role"];
type Format = {fmt: (v: number | string) => string};

const terms = [
  ["target", 12, 1, 10000], ["floor", 0, 0, 10000], ["payout_bps", 5000, 0, 10000],
  ["donor_bps", 1000, 0, 10000], ["max_share_bps", 2500, 0, 10000], ["max_streak", 2, 1, 120],
  ["min_lines", 3, 1, 12], ["horizon", 12, 1, 24], ["carry_bps", 8000, 0, 10000],
] as const;
const parties = (["maker","buyer"] as const).flatMap(role =>
  Array.from({length:12}, (_,i) => ({role, line:i+1, key:role+"_"+(i+1)})));

export function poolInput(form: FormData): Policy | undefined {
  if (!form.has("pool_target")) return;
  const read = (key: string) => Number(form.get("pool_"+key));
  const fields = Object.fromEntries(terms.map(([k]) => [k,read(k)]));
  const contributors = parties.filter(p => form.has("pool_"+p.key)).map(({key,role,line}) => {
    const through = read(key+"_through");
    return {role, line, monthly:read(key+"_monthly"), limit:read(key+"_limit"),
      start:read(key+"_start"), ...(through > 0 && {through})};
  });
  const list = (key: string) => form.getAll("hold_"+key).map(Number);
  const holds = list("start").map((start,i) => ({
    start, months:list("months")[i]!, blocked_bps:list("blocked_bps")[i]!,
  }));
  return {...fields, ...(contributors.length && {contributors}), ...(holds.length && {holds})} as Policy;
}

export function PoolFields({reset}: {reset:()=>void}) {
  const {t} = useTranslation();
  const [enabled, enable] = useState(false);
  const [selected, choose] = useState<string[]>([]);
  const [count, resize] = useState(0);
  const label = (role: Role, n: number) => t("backup."+role,{n});
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => {
        enable(e.target.checked); choose([]); resize(0); reset();
      }}/>
      {t("pool.enable")}
    </label>
    {enabled && <section className="incident-calendar">
      <p>{t("pool.rule")}</p>
      <div className="liquidity-fields premium-budget">
        {terms.map(([key,value,min,max]) => <label key={key}>{t("pool."+key)}
          <input name={"pool_"+key} type="number" min={min} max={max} defaultValue={value} required/>
        </label>)}
      </div>
      <h4>{t("pool.contributors")}</h4>
      <p>{t("pool.consent")}</p>
      <div className="backup-lines">
        {parties.map(({key,role,line}) => <label key={key} className="reserve-check">
          <input name={"pool_"+key} type="checkbox" checked={selected.includes(key)}
            onChange={e => {
              choose(e.target.checked ? [...selected,key] : selected.filter(p=>p!==key));
              reset();
            }}/>
          {label(role,line)}
        </label>)}
      </div>
      {parties.filter(p => selected.includes(p.key)).map(({key,role,line}) =>
        <fieldset key={key}><legend>{label(role,line)}</legend>
          <div className="liquidity-fields premium-budget">
            {([["monthly",1,10000], ["limit",4,1000000], ["start",1,120], ["through","",120]] as const)
              .map(([name,value,max]) => <label key={name}>{t("fund."+name)}
                <input name={"pool_"+key+"_"+name} type="number" min="1" max={max}
                  defaultValue={value} required={name !== "through"}/>
              </label>)}
          </div>
        </fieldset>)}
      <p>{t("pool.holdHint")}</p>
      {Array.from({length:count},(_,i) => <fieldset key={i}>
        <legend>{t("pool.hold",{n:i+1})}</legend>
        <div className="liquidity-fields premium-budget">
          {([["start",8,1,120],["months",3,1,120],["blocked_bps",10000,0,10000]] as const)
            .map(([k,value,min,max]) => <label key={k}>
              {t(k === "blocked_bps" ? "pool.blocked" : "incident."+k)}
              <input name={"hold_"+k} type="number" defaultValue={value} min={min} max={max} required/>
            </label>)}
        </div>
      </fieldset>)}
      <div className="premium-switch">
        <button type="button" disabled={count >= 12}
          onClick={() => {resize(count+1);reset();}}>{t("pool.add")}</button>
        {count > 0 && <button type="button"
          onClick={() => {resize(count-1);reset();}}>{t("pool.remove")}</button>}
      </div>
    </section>}
  </>;
}

export function PoolMonth({pool,fmt}: Format & {pool: Month}) {
  const {t} = useTranslation();
  const keys = ["free","allowed","deposit","cumulative","remaining","streak"] as const;
  return <details>
    <summary>{t("pool.statement")}</summary>
    <p>{t("pool.flow",{opening:fmt(pool.opening),spent:fmt(pool.spent),
      deposit:pool.deposited,closing:fmt(pool.closing)})}</p>
    <p>{t("pool.available",{blocked:pool.blocked_bps,affected:pool.affected,
      budget:fmt(pool.budget)})} {t(pool.common ? "pool.common" : "pool.local")}</p>
    {pool.common && <p>{t("pool.headroom",{
      protected:fmt(decimalSubtract(pool.opening,pool.budget)),
      left:fmt(decimalSubtract(pool.budget,pool.spent)),
    })}</p>}
    {pool.donors.length > 0 && <div className="coverage-scroll">
      <table aria-label={t("pool.contributors")}>
        <thead><tr><th scope="col">{t("pool.payer")}</th>
          {keys.map(k => <th scope="col" key={k}>{t("pool."+k)}</th>)}
        </tr></thead>
        <tbody>{pool.donors.map(d => <tr key={d.role+d.line}>
          <th scope="row">{t("backup."+d.role,{n:d.line})} {d.resting && t("pool.rest")}</th>
          {keys.map(k => <td key={k} data-title={t("pool."+k)}>{fmt(d[k])}</td>)}
        </tr>)}</tbody>
      </table>
    </div>}
    {pool.claims.length > 0 && <>
      <h5>{t("pool.order")}</h5>
      <ol>{pool.claims.map((q,i) => {
        const payment = decimalAdd(q.buyer_paid,q.maker_paid);
        return <li key={i}>
          <strong>{t(q.standby ? "fund.backup" : "fund.primary")} · {q.buyer} → {q.maker} ·
            {" "}{t(decimalIsPositive(payment) ? "pool.rescued" : "pool.cancelled")}</strong>
          {" "}{t("pool.claim",{lot:q.lot,need:fmt(q.shortfall),paid:fmt(payment),
            now:fmt(q.immediate),later:fmt(q.projected)})} {q.protected && t("pool.priority")}
        </li>;
      })}</ol>
    </>}
  </details>;
}

export function PoolComparison({stress,fmt}: Format & {stress: Stress}) {
  const {t} = useTranslation();
  const review = stress.pool;
  const a = stress.issued.economics?.funding?.pool;
  if (!a || !review) return null;
  const first = review.cancellation[0];
  const rotationGain = decimalSubtract(review.rotation.value,stress.issued.value);
  return <section className="backup-comparison">
    <h4>{t("pool.title")}</h4>
    <p>{t("pool.results",{in:fmt(a.deposited),out:fmt(a.spent),left:fmt(a.closing),
      rescued:a.rescued,cancelled:a.cancelled})}</p>
    <p>{t("pool.load",{n:a.shortage_months,empty:a.exhausted_months,rests:a.rests,
      most:fmt(a.largest_donor)})}</p>
    <div className="coverage-scroll">
      <table aria-label={t("pool.title")}>
        <thead><tr><th scope="col">{t("backup.variant")}</th>
          <th scope="col">{t("incident.produced")}</th><th scope="col">{t("incident.value")}</th>
          <th scope="col">{t("backup.delta")}</th></tr></thead>
        <tbody>{(["issued","no_pool","immediate","rotation"] as const).map(key => {
          const result = key === "issued" ? stress.issued : review[key];
          return <tr key={key}><th scope="row">{t(key === "issued" ? "backup.issued" : "pool."+key)}</th>
            <td data-title={t("incident.produced")}>{result.produced}</td>
            <td data-title={t("incident.value")}>{fmt(result.value)}</td>
            <td data-title={t("backup.delta")}>{key === "issued" ? "—" :
              fmt(decimalSubtract(stress.issued.value,result.value))}</td>
          </tr>;
        })}</tbody>
      </table>
    </div>
    {decimalIsPositive(rotationGain) &&
      <p>{t("pool.rotationGain",{gain:fmt(rotationGain)})}</p>}
    {first ? <details>
      <summary>{t("pool.pulse",{n:first.month})}</summary>
      <p>{t("pool.explain")}</p>
      <div className="coverage-scroll">
        <table aria-label={t("pool.pulse",{n:first.month})}>
          <thead><tr>{["months","estimated","realized","output","rush"].map(k =>
            <th scope="col" key={k}>{t("pool."+k)}</th>)}</tr></thead>
          <tbody>{review.cancellation.map(row => <tr key={row.months}>
            <th scope="row">{row.months}</th>
            {(["estimated","realized","output","rush"] as const).map(k =>
              <td key={k} data-title={t("pool."+k)}>{fmt(row[k])}</td>)}
          </tr>)}</tbody>
        </table>
      </div>
    </details> : <p>{t("pool.unused")}</p>}
  </section>;
}
