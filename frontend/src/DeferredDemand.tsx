import { useState } from "react";
import { useTranslation } from "react-i18next";
import { orderInput, OrderStats } from "./OrderPriority";
import { shocksInput } from "./ForecastRevision";
import type { JointReport } from "./api/risk";

type Trial = JointReport["trials"][number];
type Audit = NonNullable<Trial["demand"]>;
type Policy = NonNullable<JointReport["experiment"]["demand"]>;
type Month = Audit["totals"];

const defaults = {wait_months:2, recovery_months:1, quiet_every:0, reserve_cost_bps:100};
const limits = {wait_months:12, recovery_months:6, quiet_every:12, reserve_cost_bps:10000};

export function demandInput(form: FormData): Policy {
  const waits = form.getAll("buyer_waits").map(Number);
  return {
    wait_months:Number(form.get("wait_months")),
    recovery_months:Number(form.get("recovery_months")),
    quiet_every:Number(form.get("quiet_every")),
    reserve_cost_bps:Number(form.get("reserve_cost_bps")),
    ...(form.has("urgent_lots") && {priority:orderInput(form)}),
    ...(form.has("shock_start") && {shocks:shocksInput(form)}),
    ...(waits.length && {buyer_waits:waits}),
  };
}

export function DemandFields({reset}:{reset:()=>void}) {
  const {t} = useTranslation();
  const [individual, setIndividual] = useState(false);
  const [example, setExample] = useState(false);
  const [version, setVersion] = useState(0);
  const values = example ? {...defaults, wait_months:0, recovery_months:3, quiet_every:4} : defaults;
  const [wait, setWait] = useState(defaults.wait_months);
  function preset(sample:boolean) {
    reset();
    setIndividual(false);
    setExample(sample);
    setWait(sample ? 0 : defaults.wait_months);
    setVersion(v=>v+1);
  }
  return (
    <section className="backlog-fields">
      <h3>{t("backlog.settings")}</h3>
      <p>{t("backlog.terms")}</p>
      <div className="premium-switch">
        <button type="button" onClick={()=>preset(true)}>{t("backlog.example")}</button>
        <button type="button" onClick={()=>preset(false)}>{t("backlog.reset")}</button>
      </div>
      <div className="liquidity-fields premium-budget" key={version}>
        {(Object.keys(defaults) as (keyof typeof defaults)[]).map(k=>(
          <label key={k}>{t("backlog."+k)}
            <input name={k} type="number" min={0} max={limits[k]} required defaultValue={values[k]}
              readOnly={k==="wait_months" && individual}
              onChange={k==="wait_months" ? e=>setWait(Number(e.target.value)) : undefined}/>
          </label>
        ))}
      </div>
      <label className="reserve-check">
        <input type="checkbox" checked={individual} onChange={e=>setIndividual(e.target.checked)}/>
        {t("backlog.individual")}
      </label>
      {individual && <div className="liquidity-fields premium-budget">
        {Array.from({length:12},(_,i)=><label key={i}>{t("backlog.buyer",{number:i+1})}
          <input required type="number" min={0} max={12} name="buyer_waits" defaultValue={wait}/>
        </label>)}
      </div>}
    </section>
  );
}

const outcomes = ["immediate","delayed","recovered","pending","recoverable","lost"] as const;
const buyerColumns = ["delayed","recovered","pending","recoverable","lost","max_wait"] as const;
const months = ["arrivals","deferred","delayed","expired","recovered","lost","pending","recoverable",
  "additional","max_wait","frozen","cost"] as const;

function useAmount() {
  const {i18n} = useTranslation();
  const format = new Intl.NumberFormat(i18n.language,{maximumFractionDigits:4});
  return (x:number|string)=>format.format(Number(x));
}

export function DemandResults({value,policy,mode}:{value:Audit;policy:Policy;mode:string}) {
  const {t} = useTranslation();
  const fmt=useAmount();
  const a=value.totals;
  const later=a.delayed+a.recovered;
  return (
    <section className="backlog-results">
      <h3>{t("backlog.title")} · {t("joint."+mode)}</h3>
      <p>{t("backlog.summary",{total:fmt(a.arrivals),filled:fmt(a.immediate+later)})}</p>
      <div aria-hidden="true" className="backlog-bar">
        {outcomes.map(k=><span key={k} className={k} style={{flex:a[k]}}/>)}
      </div>
      <ul className="backlog-legend">
        {outcomes.map(k=><li key={k}><span className={k}/>{t("backlog."+k)} <b>{fmt(a[k])}</b></li>)}
      </ul>
      <dl className="liquidity-stats">
        {(["deferred","expired","additional","waiting","max_wait"] as const).map(k=>(
          <div key={k}><dt>{t("backlog."+k)}</dt><dd>{fmt(a[k])}</dd></div>
        ))}
        <div><dt>{t("backlog.average")}</dt><dd>{later ? fmt(a.wait_sum/later) : "—"}</dd></div>
        <div><dt>{t("backlog.cost")}</dt><dd>{fmt(a.cost)}</dd></div>
        <div className={Number(value.net_margin)<0 ? "coord-down" : undefined}>
          <dt>{t("backlog.net")}</dt><dd>{fmt(value.net_margin)}</dd>
        </div>
      </dl>
      <p>{t("backlog.costNote",{frozen:fmt(a.frozen),rate:fmt(policy.reserve_cost_bps),cost:fmt(a.cost)})}</p>
      <details>
        <summary>{t("backlog.members")}</summary>
        <div className="coverage-scroll">
          <table>
            <thead><tr>
              <th>{t("reserve.member")}</th><th>{t("backlog.wait_months")}</th>
              {buyerColumns.map(k=><th key={k}>{t("backlog."+k)}</th>)}
            </tr></thead>
            <tbody>
              {value.buyers.map((buyer,i)=><tr key={i}>
                <th scope="row">{t("routing.BUYER",{number:i+1})}</th>
                <td data-title={t("backlog.wait_months")}>{policy.buyer_waits?.[i]??policy.wait_months}</td>
                {buyerColumns.map(k=><td key={k} data-title={t("backlog."+k)}>{fmt(buyer[k])}</td>)}
              </tr>)}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

export function DemandMonth({value,reference}:{value:Month;reference:string | undefined}) {
  const {t}=useTranslation();
  const fmt=useAmount();
  return <section className="backlog-month">
    {value.priority && reference && <><h3>{t("orders.month")}</h3><OrderStats impact={value.priority} reference={reference}/></>}
    <h3>{t("backlog.month")}</h3>
    <dl className="liquidity-stats">
      {months.map(k=><div key={k}><dt>{t("backlog."+k)}</dt><dd>{fmt(value[k])}</dd></div>)}
    </dl>
    <p>{t("backlog.monthNote",{regular:fmt(value.immediate+value.delayed+value.recovered-value.additional),
      extra:fmt(value.additional),total:fmt(value.immediate+value.delayed+value.recovered)})}</p>
  </section>;
}
