import { useTranslation } from "react-i18next";
import type { CycleReport, CycleRequest } from "./api/risk";
import { decimal, integer, normalized, NumberField, positive } from "./ProductionPlan";
import { ContinuityResults } from "./ContinuityPlan";
import { decimalSubtract } from "./shared/decimal";

type Pledge = {member:string;limit:string};
type Draft = {
  enabled:boolean; start:string; work:string; cover:string; pledges:Pledge[];
  accepted:string; immediate:boolean; resume:boolean; days:string; cost:string;
};
type Display = {name:(id:string)=>string; amount:(n:string)=>string; money:(n:string)=>string};
type Funding = NonNullable<NonNullable<CycleReport["best"]>["periods"][number]["funding"]>;
type Fault = NonNullable<CycleReport["restart"]>;

export const newStages=():Draft=>({
  enabled:false,start:"2500",work:"2500",cover:"5000",pledges:[],
  accepted:"0",immediate:false,resume:false,days:"0",cost:"0",
});

export function stageRequest(d:Draft,members:string[],event:string,divisible:boolean):
  {stages?:CycleRequest["terms"]["stages"]; recovery?:CycleRequest["recovery"]}|null {
  if (!d.enabled) return {};
  if (!integer(d.start,10000) || !integer(d.work,10000) || +d.start + +d.work>10000) return null;
  const pledges:Record<string,string>={};
  for (const p of d.pledges) {
    if (!members.includes(p.member) || p.member in pledges || !positive(p.limit)) return null;
    pledges[p.member]=normalized(p.limit);
  }
  if (d.pledges.length && (!integer(d.cover,10000) || +d.cover<1)) return null;
  const stages={start_bps:+d.start,work_bps:+d.work,cover_bps:d.pledges.length?+d.cover:0,pledges};
  if (!event) return {stages};
  if (!integer(d.accepted,9999) || !integer(d.days,365) || !decimal(d.cost) ||
      (event==="goods" && !divisible && +d.accepted)) return null;
  return {stages,recovery:{accepted_bps:+d.accepted,immediate_cover:!!d.pledges.length && d.immediate,
    resume:d.resume,repair_days:+d.days,repair_cost:normalized(d.cost)}};
}

export function StageInputs({draft:d,members,name,change,event,invalid,divisible}:{
  draft:Draft;members:string[];name:Display["name"];change:(value:Draft)=>void;
  event:string;invalid:boolean;divisible:boolean;
}) {
  const {t}=useTranslation();
  const edit=(patch:Partial<Draft>)=>change({...d,...patch});
  const number=(key:"start"|"work"|"accepted"|"days"|"cost"|"cover")=>
    <NumberField label={t("restart."+key)} value={d[key]} onInput={v=>edit({[key]:v})}/>;
  return <section className="production-fields">
    <label className="production-toggle">
      <input type="checkbox" checked={d.enabled} onChange={e=>edit({enabled:e.target.checked})}/>
      {t("restart.enable")}
    </label>
    {d.enabled && <>
      <p>{t("restart.help")}</p>
      <div className="liquidity-fields">{number("start")}{number("work")}</div>
      <h3>{t("restart.sharing")}</h3>
      <p>{t("restart.explain")}</p>
      {d.pledges.length>0 && <div className="liquidity-fields">{number("cover")}</div>}
      {d.pledges.map((row,i)=>{
        const update=(patch:Partial<Pledge>)=>edit({pledges:d.pledges.map((p,j)=>i===j?{...p,...patch}:p)});
        return <div className="liquidity-fields" key={i}>
          <label>{t("restart.sponsor",{n:i+1})}
            <select required value={row.member} onChange={e=>update({member:e.target.value})}>
              <option value="">—</option>
              {members.filter(k=>k===row.member || !d.pledges.some(p=>p.member===k)).map(k=>
                <option key={k} value={k}>{name(k)}</option>)}
            </select>
          </label>
          <NumberField label={t("restart.limit",{n:i+1})} value={row.limit} onInput={v=>update({limit:v})}/>
          <button type="button" className="secondary-button"
            onClick={()=>edit({pledges:d.pledges.filter((_,j)=>j!==i)})}>{t("restart.remove",{n:i+1})}</button>
        </div>;
      })}
      {d.pledges.length<Math.min(24,members.length) && <div className="demand-row">
        <button type="button" className="secondary-button"
          onClick={()=>edit({pledges:[...d.pledges,{member:"",limit:""}]})}>{t("restart.add")}</button>
      </div>}
      {event && <>
        {d.pledges.length>0 && <label className="production-toggle">
          <input type="checkbox" checked={d.immediate} onChange={e=>edit({immediate:e.target.checked})}/>
          {t("restart.immediate")}
        </label>}
        <h3>{t("restart.outcome")}</h3>
        <p>{t(event==="goods"?(divisible?"restart.goods":"restart.whole"):"restart.raw")}</p>
        <div className="liquidity-fields">{number("accepted")}{number("days")}{number("cost")}</div>
        <label className="production-toggle">
          <input type="checkbox" checked={d.resume} onChange={e=>edit({resume:e.target.checked})}/>
          {t("restart.resume")}
        </label>
        <p>{t("restart.rules")}</p>
      </>}
      {invalid && <p className="production-hint">{t("restart.invalid")}</p>}
    </>}
  </section>;
}

export function FundingResults({funding:f,money}:{funding:Funding;money:Display["money"]}) {
  const {t}=useTranslation();
  return <div className="production-summary">
    {(["start","work"] as const).map(k=><div key={k}>
      <b>{t("restart.phase."+k)}</b>
      <span>{t("cycle.advance")} · {money(f[k])}</span>
      <span>{t("cycle.own")} · {money(f[`own_${k}`])}</span>
      <span>{t("cycle.draw")} · {money(f[`draw_${k}`])}</span>
    </div>)}
    <div><b>{t("restart.held")}</b><strong>{money(f.held)}</strong></div>
  </div>;
}

export function RestartResults({fault:s,name,money,amount,units,product}:Display & {
  fault:Fault;units:Record<string,string>;product:string;
}) {
  const {t}=useTranslation();
  const last=s.periods[s.periods.length-1]!;
  const unit=s.material?units[s.material]:product;
  return <div className="production-item chain-failure">
    <div className="demand-row">
      <h3>{t(s.restarted?"restart.started":"restart.stopped",{n:s.restarted})}</h3>
      <b>{s.material?t("chain.raw",{code:s.material}):t("chain.goods")} · {s.failed_at}</b>
    </div>
    <p>{t("restart.timeline",{who:name(s.supplier),day:s.ready_at})}</p>
    <div className="production-summary">
      <div><b>{t("restart.sales")}</b><strong>{money(s.sales)}</strong>
        <span>{t("restart.extra",{value:money(decimalSubtract(s.sales,s.stopped_sales)),lost:money(s.lost_sales)})}</span></div>
      <div><b>{t("restart.exposed")}</b><strong>{money(s.exposed)}</strong>
        <span>{t("restart.covered",{paid:money(s.covered),back:money(s.refunded)})}</span>
        <span>{t("chain.remain",{value:money(s.refund_due)})}</span></div>
      <div><b>{t("chain.old")}</b><strong>{money(last.old_arrears)}</strong>
        <span>{t("restart.old",{value:money(s.stopped_arrears),n:s.delayed})}</span></div>
    </div>
    {s.orders.map(o=><div className="cycle-stock" key={o.recipient}>
      <b>{t("restart.received",{name:name(o.recipient),q:amount(o.accepted),ordered:amount(o.ordered),unit})}</b>
      <p>{t("restart.order",{earned:money(o.earned),invoice:money(o.invoice),paid:money(o.prepaid),
        held:money(o.held),free:money(o.unlocked)})}</p>
      <p>{t("restart.claim",{value:money(o.exposed),paid:money(o.covered),back:money(o.refunded),due:money(o.due)})}</p>
    </div>)}
    {s.covered_at && <b>{t("restart.coverDate",{day:s.covered_at})}</b>}
    {Object.entries(s.contributions).map(([id,v])=>
      <p key={id}>{t("restart.share",{who:name(id),value:money(v)})}</p>)}
    <p>{t("restart.costs",{stock:money(s.replacement_cost),repair:money(s.repair_spent),
      wear:money(s.wear_gap),paid:money(s.loan_paid),due:money(s.loan_due)})}</p>
    {s.continuity && <ContinuityResults data={s.continuity} money={money} name={name} amount={amount} units={units}/>}
    {s.periods.map(p=><div key={p.number} className="cycle-stock">
      <b>{t("cycle.period",{n:p.number})} · {p.through} · {t("restart.action."+p.action)}</b>
      {p.reason && <p className="production-hint">{t("restart.reason."+p.reason)}</p>}
      <p>{t("restart.flows",{sales:money(p.sales),cost:money(p.repair_spent),draw:money(p.draw),gap:money(p.buyer_gap)})}</p>
      <p>{t("restart.gaps",{repair:money(p.repair_gap),start:money(p.start_gap)})}</p>
      <p>{t("restart.dues",{old:money(p.old_arrears),refund:money(p.refund_due),loan:money(p.loan_due)})}</p>
      {Object.entries(p.stock).map(([code,q])=>
        <p key={code}>{t("restart.stock",{code,q:amount(q),gap:amount(p.shortage[code]??"0"),unit:units[code]})}</p>)}
    </div>)}
  </div>;
}
