import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { CycleReport, CycleRequest } from "./api/risk";
import { integer, normalized, NumberField, positive } from "./ProductionPlan";
import { ContinuityInputs, continuityRequest, newContinuity, type Context } from "./ContinuityPlan";

type Config = NonNullable<CycleRequest["outlook"]>;
type Report = NonNullable<CycleReport["outlook"]>;
type Crisis = { month:string; material:string; supplier:string; accepted:string };
type Draft = {
  supply:ReturnType<typeof newContinuity>;
  months:string; monthly:string; target:string; premium:string;
  diversify:boolean; crises:Crisis[];
};
export const newOutlook = ():Draft => ({
  supply:newContinuity(),months:"12",monthly:"",target:"",premium:"0",diversify:false,crises:[],
});

const suppliers=(supply:Draft["supply"],ctx:Context,code:string)=>[
  ...(ctx.chain?.[code]??[ctx.primary[code]]),
  ...supply.alternatives.filter(a=>a.material===code).flatMap(a=>a.stages.map(s=>s.member)),
].filter((v):v is string=>!!v);

export function outlookRequest(d:Draft, ctx:Context):Config|null|undefined {
  if (!d.supply.enabled) return undefined;
  const terms=continuityRequest(d.supply,ctx);
  const funded=!!d.supply.fund.length;
  if (!terms || !integer(d.months,24) || +d.months<12 ||
      (funded && (!positive(d.target) || !positive(d.monthly))) ||
      (d.diversify && !integer(d.premium,10000))) return null;
  const crises:NonNullable<Config["crises"]>=[];
  for (const row of d.crises) {
    if (!integer(row.month,+d.months) || !+row.month || crises.some(c=>c.month===+row.month) ||
        !ctx.primary[row.material] || !integer(row.accepted,9999) ||
        (row.supplier && !suppliers(d.supply,ctx,row.material).includes(row.supplier))) return null;
    crises.push({month:+row.month,material:row.material,accepted_bps:+row.accepted,
      ...(row.supplier?{supplier:row.supplier}:{})});
  }
  return {months:+d.months,target:funded?normalized(d.target):"0",monthly:funded?normalized(d.monthly):"0",
    diversify:d.diversify,premium_bps:d.diversify?+d.premium:0,crises,
    alternatives:terms.alternatives,fund:terms.fund,limit:terms.limit,outage_days:terms.outage_days};
}

export function OutlookInputs({draft:d,ctx,name,change}:{
  draft:Draft; ctx:Context; name:(id:string)=>string; change:(value:Draft)=>void;
}) {
  const {t}=useTranslation();
  const edit=(patch:Partial<Draft>)=>change({...d,...patch});
  const codes=Object.keys(ctx.primary);
  const months=Array.from({length:+d.months},(_,i)=>String(i+1));
  const invalid=outlookRequest(d,ctx)===null;
  return <div className="outlook-plan">
    <ContinuityInputs draft={d.supply} context={ctx} name={name} change={supply=>edit({supply})}
      invalid={continuityRequest(d.supply,ctx)===null} monthly>
      <p>{t("outlook.help")}</p>
      <div className="liquidity-fields">
        <label>{t("outlook.months")}<select value={d.months} onChange={e=>edit({months:e.target.value})}>
          {Array.from({length:13},(_,i)=><option key={i}>{i+12}</option>)}
        </select></label>
        {!!d.supply.fund.length && <>
          <NumberField label={t("outlook.target")} value={d.target} onInput={target=>edit({target})}/>
          <NumberField label={t("outlook.monthly")} value={d.monthly} onInput={monthly=>edit({monthly})}/>
        </>}
      </div>
      <label className="production-toggle">
        <input type="checkbox" checked={d.diversify} onChange={e=>edit({diversify:e.target.checked})}/>
        {t("outlook.diversify")}
      </label>
      {d.diversify && <><p>{t("outlook.rotation")}</p>
        <NumberField label={t("outlook.premium")} value={d.premium} onInput={premium=>edit({premium})}/>
      </>}
    </ContinuityInputs>
    {d.supply.enabled && <section className="production-fields">
      <h3>{t("outlook.crises")}</h3>
      <p>{t(codes.length?"outlook.eventsHelp":"continuity.local")}</p>
      {d.crises.map((row,i)=>{
        const patch=(v:Partial<Crisis>)=>edit({crises:d.crises.map((c,j)=>i===j?{...c,...v}:c)});
        const n=i+1;
        return <div className="production-item" key={i}>
          <div className="liquidity-fields">
            <label>{t("outlook.when",{n})}<select value={row.month} onChange={e=>patch({month:e.target.value})}>
              {!months.includes(row.month) && <option value={row.month} disabled>{row.month}</option>}
              {months.map(m=><option key={m} disabled={d.crises.some((c,j)=>i!==j && c.month===m)}>{m}</option>)}
            </select></label>
            <label>{t("outlook.material",{n})}<select value={row.material}
              onChange={e=>patch({material:e.target.value,supplier:""})}>
              <option value="">—</option>{codes.map(k=><option key={k}>{k}</option>)}
            </select></label>
            <label>{t("outlook.supplier",{n})}<select value={row.supplier}
              onChange={e=>patch({supplier:e.target.value})}>
              <option value="">{t("continuity.any")}</option>
              {[...new Set(suppliers(d.supply,ctx,row.material))].map(k=><option key={k} value={k}>{name(k)}</option>)}
            </select></label>
            <NumberField label={t("outlook.accepted",{n})} value={row.accepted} onInput={accepted=>patch({accepted})}/>
          </div>
          <div className="demand-row"><button className="secondary-button" type="button"
            onClick={()=>edit({crises:d.crises.filter((_,j)=>i!==j)})}>{t("outlook.remove",{n})}</button></div>
        </div>;
      })}
      {!!codes.length && d.crises.length<months.length && <div className="demand-row">
        <button className="secondary-button" type="button" onClick={()=>edit({crises:[...d.crises,{
          month:months.find(m=>!d.crises.some(c=>c.month===m))!,material:codes[0]!,supplier:"",accepted:"0",
        }]})}>{t("outlook.add")}</button>
      </div>}
      {invalid && <p className="production-hint">{t("outlook.invalid")}</p>}
    </section>}
  </div>;
}

type Display={data:Report;units:Record<string,string>;name:(key:string)=>string;
  money:(v:string)=>string;amount:(v:string)=>string};
function ReserveHistory({data:s,money}:Pick<Display,"data"|"money">) {
  const {t}=useTranslation();
  const [index,select]=useState(0);
  const row=s.periods[index]??s.periods[0]!;
  const max=Math.max(...s.periods.map(p=>Number(p.reserve)));
  const label=(p:Report["periods"][number])=>t("outlook.show",{
    n:p.month,action:t("restart.action."+p.action),v:money(p.reserve),
  });
  return <section className="outlook-history">
    <b>{t("outlook.chart")}</b>
    <p>{t("outlook.legend")}</p>
    <div className="outlook-bars">
      {s.periods.map((p,i)=>{
        const failed=s.failures.some(f=>f.period===p.month);
        const title=label(p)+(failed?" · "+t("restart.action.incident"):"");
        return <button type="button" key={p.month} aria-label={title} title={title}
          aria-pressed={p.month===row.month} onClick={()=>select(i)}>
          <span className="outlook-bar">
            {failed && <span aria-hidden="true">!</span>}
            <i style={{height:(max?Number(p.reserve)/max*100:0)+"%"}}/>
          </span>
          {p.month}
        </button>;
      })}
    </div>
    <p aria-live="polite"><b>{label(row)}</b> · {t("outlook.flow",{plus:money(row.deposit),minus:money(row.grant)})}</p>
  </section>;
}

export function OutlookResults({data:s,units,name,money,amount}:Display) {
  const {t}=useTranslation();
  const last=s.periods.at(-1)!;
  const quantity=(code:string,v:string)=>amount(v)+" "+units[code];
  return <section className="outlook-results">
    <h3>{t("outlook.result",{end:s.through})}</h3>
    <div className="production-summary">
      <div><span>{t("outlook.active")}</span><strong>{s.running} / {s.periods.length}</strong>
        <span>{t("outlook.pause",{n:s.longest_pause})}</span></div>
      <div><span>{t("outlook.sales")}</span><strong>{money(s.sales)}</strong>
        <span>{t("outlook.lost",{v:money(s.lost_sales)})}</span></div>
      <div><span>{t("outlook.collected")}</span><strong>{money(s.deposited)}</strong>
        <span>{t("outlook.restored",{n:s.refills})}</span></div>
    </div>
    <p className={s.ready?"liquidity-mode":"production-hint"}>{s.ready?t("outlook.ready"):<>
      {t("outlook.notReady")} <strong>{t(s.readiness==="stock"?"continuity.stock":"restart.reason."+s.readiness)}</strong>
    </>}</p>
    {Object.entries(s.budgets).map(([k,v])=><p key={k}>{t("outlook.purchaser",{
      who:name(k),budget:money(v),cash:money(s.closing[k]!)})}</p>)}
    <ReserveHistory data={s} money={money}/>
    <p>{t("outlook.release",{used:money(s.spent),left:money(s.returned)})}</p>
    {Object.entries(s.deposits).map(([k,v])=><p key={k}>{t("continuity.share",
      {who:name(k),reserved:money(v),used:money(s.contributions[k]!)})}</p>)}
    <p>{t("outlook.claims",{n:s.failures.length,skipped:s.skipped.length,
      paid:money(s.refunded),due:money(s.refund_due),old:money(last.old_arrears),delayed:s.delayed})}</p>
    {Object.entries(s.sources).map(([code,mix])=><div key={code} className="cycle-stock">
      <b>{t("outlook.concentration",{code,pct:amount(String(mix.peak_bps/100))})}</b>
      <p>{t("outlook.direct")} · {Object.entries(mix.ordered??{}).map(([k,q])=>name(k)+" "+quantity(code,q)).join(" · ")}</p>
      <p>{t("outlook.links")} · {Object.entries(mix.links??{}).map(([k,q])=>name(k)+" "+quantity(code,q)).join(" · ")}</p>
    </div>)}
    <p>{t("outlook.detailHelp")}</p>
    {s.periods.map(p=>{
      const f=s.failures.find(x=>x.period===p.month);
      return <details className="outlook-month" key={p.month}>
        <summary><strong>{p.month} · {p.start} · {t("restart.action."+p.action)}</strong>
          {f && <strong className="production-hint">{t("restart.action.incident")}</strong>}
          <span>{t("outlook.balance",{v:money(p.reserve)})}</span></summary>
        {p.reason && <p className="production-hint">{t("restart.reason."+p.reason)}</p>}
        {f && <div className="production-hint">
          <b>{t("outlook.loss",{code:f.material,day:f.day,who:name(f.supplier)})}</b>
          {p.failed_link && p.failed_link!==f.supplier && <p>{t("outlook.upstream",{who:name(p.failed_link)})}</p>}
          <p>{t("restart.received",{name:name(f.order.recipient),q:amount(f.order.accepted),
            ordered:amount(f.order.ordered),unit:units[f.material]})}</p>
          <p>{t("continuity.debt",{free:money(f.order.unlocked),back:money(f.order.refunded),due:money(f.order.due)})}</p>
        </div>}
        {s.skipped.includes(p.month) && <p>{t("outlook.skipped")}</p>}
        <p>{t("outlook.cash",{plus:money(p.deposit),minus:money(p.grant),sales:money(p.sales),
          cost:money(p.cost),extra:money(p.premium)})}</p>
        {Object.entries(p.stock).map(([code,q])=><p key={code}>
          <b>{code}</b> · {p.paths[code]?.map(name).join(" ← ")} {t("outlook.stock",{
            bought:quantity(code,p.purchased[code]??"0"),stock:quantity(code,q),gap:quantity(code,p.shortage[code]??"0")})}</p>)}
        <p>{t("outlook.debts",{old:money(p.old_arrears),refund:money(p.refund_due),end:p.through})}</p>
      </details>;
    })}
  </section>;
}
