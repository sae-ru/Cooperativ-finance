import { useTranslation } from "react-i18next";
import type { CycleReport, CycleRequest } from "./api/risk";
import { decimal, integer, materialKey, normalized, NumberField, positive, type PlanForm } from "./ProductionPlan";
import { decimalAdd, decimalCompare } from "./shared/decimal";

type Stage = { member_id:string; days:string; capacity:string; external:string; upstream_price:string };
type Work = { member:string; rate:string };
type Draft = {
  sources:Record<string,Stage[]>;
  labour:Work[];
  event:string;
  period:string;
};
type Chain = NonNullable<CycleRequest["terms"]["chain"]>;
type Display = {name:(id:string)=>string; money:(v:string)=>string; amount:(v:string)=>string};
type Period = NonNullable<CycleReport["best"]>["periods"][number];

export const newChain=():Draft=>({sources:{},labour:[],event:"",period:"1"});

export function syncMaterials(draft:Draft,current:PlanForm,next:PlanForm):Draft {
  const sources={...draft.sources};
  current.materials.forEach((m,i)=>{
    if (m.lot!==next.materials[i]?.lot || m.unit!==next.materials[i]?.unit) delete sources[materialKey(i)];
  });
  return {...draft,sources,event:draft.event==="goods" || sources[draft.event]?.length ? draft.event : ""};
}

export function chainRequest(draft:Draft,members:string[],extra:string):
  {chain?:Chain;shock?:CycleRequest["shock"]}|null {
  const sources:NonNullable<Chain["sources"]>={};
  const wages:Record<string,string>={};
  const contracts=new Set<string>();
  for (const [code,stages] of Object.entries(draft.sources)) {
    if (!stages.length) continue;
    const path=[];
    for (const [i,s] of stages.entries()) {
      const next=i<stages.length-1;
      if (!members.includes(s.member_id) || contracts.has(s.member_id) ||
          !integer(s.days,84) || !decimal(s.capacity) || !decimal(s.external) ||
          (next && !positive(s.upstream_price))) return null;
      contracts.add(s.member_id);
      path.push({member_id:s.member_id,days:Number(s.days),capacity:normalized(s.capacity),
        external:normalized(s.external),...(next?{upstream_price:normalized(s.upstream_price)}:{})});
    }
    sources[code]=path;
  }
  for (const row of draft.labour) {
    if (!members.includes(row.member) || row.member in wages || !positive(row.rate)) return null;
    wages[row.member]=normalized(row.rate);
  }
  if (draft.labour.length && (!decimal(extra) ||
      decimalCompare(decimalAdd(...Object.values(wages)),normalized(extra))>0)) return null;
  const shock=draft.event ? {period:Number(draft.period),
    ...(draft.event==="goods"?{}:{material:draft.event})} : undefined;
  return {chain:contracts.size || draft.labour.length ? {sources,wages} : undefined,shock};
}

export function ChainInputs({draft,plan,members,name,change,invalid}:{
  draft:Draft;plan:PlanForm;members:string[];name:Display["name"];change:(draft:Draft)=>void;invalid:boolean;
}) {
  const {t}=useTranslation();
  const update=(patch:Partial<Draft>)=>change({...draft,...patch});
  const actor=(label:string,selected:string,choose:(id:string)=>void)=>
    <label>{label}<select required value={selected} onChange={e=>choose(e.target.value)}>
      <option value="">—</option>
      {members.map(k=><option key={k} value={k}>{name(k)}</option>)}
    </select></label>;
  const labour=draft.labour;
  return <section className="production-fields chain-inputs">
    <h3>{t("chain.title")}</h3>
    <p>{t("chain.help")}</p>
    {plan.materials.map((m,i)=>{
      const code=materialKey(i);
      const rows=draft.sources[code] ?? [];
      const save=(items:Stage[])=>update({sources:{...draft.sources,[code]:items},
        event:draft.event===code && !items.length?"":draft.event});
      return <div key={code} className="production-item">
        <strong>{code} · {m.unit || "—"} · {rows.length?t("chain.local"):t("chain.outside")}</strong>
        {rows.map((s,j)=>{
          const patch=(v:Partial<Stage>)=>save(rows.map((r,k)=>k===j?{...s,...v}:r));
          return <div key={j} className="liquidity-fields">
            {actor(t("chain.supplier",{code,n:j+1}),s.member_id,v=>patch({member_id:v}))}
            {(["capacity","external","days"] as const).map(k=><NumberField key={k}
              label={t("chain."+k,{unit:m.unit})} value={s[k]} onInput={v=>patch({[k]:v})}/>)}
            {j+1<rows.length && <NumberField label={t("chain.inputPrice",{n:j+2})}
              value={s.upstream_price} onInput={v=>patch({upstream_price:v})}/>}
          </div>;
        })}
        <div className="demand-row">
          {rows.length<3 && <button type="button" className="secondary-button"
            onClick={()=>save([...rows,{member_id:"",capacity:"",days:"",external:"",upstream_price:""}])}>
            {t("chain.add",{code})}</button>}
          {rows.length>0 && <button type="button" className="secondary-button"
            onClick={()=>save(rows.slice(0,-1).map((s,j)=>j===rows.length-2?{...s,upstream_price:""}:s))}>
            {t("production.removeLast")}</button>}
        </div>
      </div>;
    })}
    <h3>{t("chain.work")}</h3>
    <p>{t("chain.workHelp")}</p>
    {labour.map((w,i)=>{
      const patch=(v:Partial<Work>)=>update({labour:labour.map((r,j)=>i===j?{...r,...v}:r)});
      return <div className="liquidity-fields" key={i}>
        {actor(t("chain.worker"),w.member,v=>patch({member:v}))}
        <NumberField label={t("chain.wage")} value={w.rate} onInput={v=>patch({rate:v})}/>
        <button type="button" className="secondary-button" onClick={()=>update({labour:labour.filter((_,j)=>i!==j)})}>
          {t("chain.removeWorker")}
        </button>
      </div>;
    })}
    {labour.length<Math.min(24,members.length) && <div className="demand-row">
      <button type="button" className="secondary-button"
        onClick={()=>update({labour:[...labour,{member:"",rate:""}]})}>{t("chain.addWorker")}</button>
    </div>}
    <h3>{t("chain.stress")}</h3>
    <p>{t("chain.stressHelp")}</p>
    <div className="liquidity-fields">
      <label>{t("chain.fault")}<select value={draft.event} onChange={e=>update({event:e.target.value})}>
        <option value="">{t("chain.none")}</option>
        <option value="goods">{t("chain.goods")}</option>
        {Object.entries(draft.sources).filter(([,path])=>path.length).map(([code])=>
          <option key={code} value={code}>{t("chain.raw",{code})}</option>)}
      </select></label>
      {draft.event && <label>{t("chain.when")}<select value={draft.period} onChange={e=>update({period:e.target.value})}>
        {[1,2,3].map(n=><option key={n} value={n}>{t("cycle.period",{n})}</option>)}
      </select></label>}
    </div>
    {invalid && <p className="production-hint">{t("chain.invalid")}</p>}
  </section>;
}

export function LocalResults({period,name,money,amount}:Display & {period:Period}) {
  const {t}=useTranslation();
  const r=period.local;
  if (!r) return null;
  return <div className="chain-detail">
    <strong>{t("chain.flow",{inside:money(r.retained),out:money(r.external)})}</strong>
    {r.steps.map((s,i)=><div className="cycle-stock" key={i}>
      <b>{s.code} · {name(s.member_id)} → {name(s.payer)}</b>
      <p>{t(s.initial?"cycle.initial_cost":"cycle.restock_cost")} · {amount(s.quantity)} {period.materials.find(m=>m.code===s.code)?.unit}
        {" · "}<time>{s.ordered}</time> → <time>{s.arrival}</time></p>
      <p>{t("chain.step",{paid:money(s.paid),up:money(s.upstream),out:money(s.external),income:money(s.income)})}</p>
    </div>)}
    {Object.entries(r.wages).map(([key,v])=><p key={key}>{t("chain.wagePaid",{worker:name(key),value:money(v)})}</p>)}
    <strong>{t("chain.power")}</strong>
    {r.buyers.map(b=><div className="cycle-stock" key={b.buyer}>
      <b>{name(b.buyer)} · {money(b.opening)} → {money(b.closing)}</b>
      <p>{t("chain.powerLine",{spent:money(b.spent),earned:money(b.income),haul:money(b.freight_income),
        other:money(b.legacy_net),gap:money(b.shortfall)})}</p>
    </div>)}
  </div>;
}

export function ShockResults({report,name,money,amount}:Display & {report:CycleReport}) {
  const {t}=useTranslation();
  const s=report.interruption;
  const normal=report.best;
  if (!normal) return null;
  if (!s) return <p className="production-hint">{t("chain.notExposed")}</p>;
  const last=s.periods[s.periods.length-1]!;
  return <div className="production-item chain-failure">
    <div className="demand-row">
      <h3>{s.material?t("chain.raw",{code:s.material}):t("chain.goods")}</h3>
      <b>{t("cycle.period",{n:s.period})} · {s.failed_at}</b>
    </div>
    <p>{t("chain.stopped",{name:name(s.supplier),sales:money(s.sales),lost:money(s.lost_sales)})}</p>
    <div className="production-summary">
      <div><b>{t("chain.advance")}</b><strong>{money(s.prepaid)}</strong>
        <span>{t("chain.free",{value:money(s.released)})}</span></div>
      <div><b>{t("chain.return")}</b><strong>{money(s.refunded)}</strong>
        <span>{t("chain.remain",{value:money(s.refund_due)})}</span>
        <span>{t("chain.loan",{value:money(s.loan_due)})}</span></div>
      <div className="production-warning"><b>{t("chain.old")}</b>
        <strong>{money(last.old_arrears)}</strong>
        <span>{t("chain.delayed",{n:s.delayed,planned:money(normal.periods[2]!.arrears)})}</span></div>
    </div>
    {s.claims.map(c=><div className="cycle-stock" key={c.recipient}>
      <b>{t("chain.claim."+c.kind)} · {name(c.payer)} → {name(c.recipient)}</b>
      <p>{t("chain.claimLine",{day:c.due,value:money(c.amount),paid:money(c.paid),left:money(c.outstanding)})}</p>
    </div>)}
    <p>{t("chain.balances")} · {Object.entries(s.stock).map(([k,v])=>
      k+" · "+amount(v)+" "+(normal.periods[0]?.materials.find(m=>m.code===k)?.unit ?? "")).join(" / ")}</p>
    {Object.keys(s.shortage).length>0 && <p className="production-hint">
      {t("chain.shortage",{cost:money(s.replacement_cost)})} · {Object.entries(s.shortage).map(([k,v])=>
        k+" · "+amount(v)+" "+(normal.periods[0]?.materials.find(m=>m.code===k)?.unit ?? "")).join(" / ")}
    </p>}
    <p>{t("chain.effects",{out:money(s.external),missing:money(s.wear_gap)})}</p>
    {s.periods.map(row=><p key={row.through}><b>{row.through}</b>{" · "}
      {t("chain.timeline",{old:money(row.old_arrears),due:money(row.refund_due),loan:money(row.loan_due),gap:money(row.buyer_gap)})}</p>)}
  </div>;
}
