import { useTranslation } from "react-i18next";
import type { DemandReport, DemandRequest, SupplyCatalog } from "./api/risk";

type Plan = NonNullable<DemandRequest["production"]>;
type MaterialRow = { lot: string; unit: string; stock: string; booked: string; price: string };
type ShiftRow = { code: string; day: string; minutes: string; booked: string; rate: string };
type Work = {
  slot: number; minutes: string; setup: string; fixed: string; extra: string; parts: string[];
};
type Pair = { original: Work; alternative: Work };
type Names = { original: string; alternative: string };
export type PlanForm = { materials: MaterialRow[]; shifts: ShiftRow[]; pairs: Pair[] };

const roles = ["original", "alternative"] as const;
const material = (): MaterialRow => ({ lot:"", unit:"", stock:"", booked:"0", price:"" });
const shift = (index: number): ShiftRow =>
  ({ code:"E"+(index+1), day:"1", minutes:"", booked:"0", rate:"" });
const work = (): Work => ({ slot:0, minutes:"", setup:"0", fixed:"0", extra:"0", parts:[] });
export const newPair = (): Pair => ({ original:work(), alternative:work() });
export const newPlan = (size: number): PlanForm => ({
  materials:[material()], shifts:[shift(0)], pairs:Array.from({length:size},newPair),
});
export const materialKey = (index: number) => "M"+(index+1);
export const normalized = (value: string) => value.trim().replace(",",".");
export const decimal = (s:string) => /^\d{1,26}(\.\d{1,12})?$/.test(normalized(s));
export const positive = (s:string) => decimal(s) && /[1-9]/.test(s);
export const integer = (s:string,max:number) => /^\d+$/.test(s) && Number(s)<=max;
const changed = <T,>(items:T[],i:number,item:T) => items.map((old,j)=>j===i ? item : old);

export function serializePlan(draft:PlanForm, start:string, single=false): Plan | null {
  const {materials,shifts,pairs} = draft;
  if (materials.some(m=>!m.unit.trim() || ![m.stock,m.booked,m.price].every(decimal))) return null;
  if (shifts.some(s=>!s.code.trim() || !integer(s.day,28) || +s.day<1 ||
    !integer(s.minutes,1440) || !integer(s.booked,1440) || !decimal(s.rate))) return null;
  const jobs:Plan["jobs"] = {};
  for (const [i,pair] of pairs.entries()) {
    const values:Partial<Plan["jobs"][string]> = {};
    for (const role of roles) {
      const r = single ? pair.original : pair[role];
      const slot = shifts[r.slot];
      if (!slot || !positive(r.minutes) || !integer(r.setup,1440) || !decimal(r.fixed) || !decimal(r.extra))
        return null;
      const parts:Record<string,string> = {};
      for (const [j,rate] of r.parts.entries()) {
        if (!rate || !materials[j]) continue;
        if (!positive(rate)) return null;
        parts[materialKey(j)]=normalized(rate);
      }
      if (!Object.keys(parts).length) return null;
      values[role] = { machine:slot.code.trim(), day:Number(slot.day), minutes:normalized(r.minutes),
        setup:Number(r.setup), fixed:normalized(r.fixed), extra:normalized(r.extra), parts };
    }
    if (!values.original || !values.alternative) return null;
    jobs[String(i+1)] = {original:values.original, alternative:values.alternative};
  }
  return {
    start,jobs,
    materials:materials.map((m,i)=>({ code:materialKey(i), unit:m.unit.trim(), stock:normalized(m.stock),
      price:normalized(m.price), booked:normalized(m.booked), ...(m.lot ? {lot_id:m.lot} : {}) })),
    machines:shifts.map(s=>({ code:s.code.trim(), day:Number(s.day), minutes:Number(s.minutes),
      booked:Number(s.booked), rate:normalized(s.rate) })),
  };
}

type FieldProps = { label:string; value:string; onInput:(value:string)=>void; optional?:boolean };
export function NumberField({label,value,onInput,optional}:FieldProps) {
  return <label>{label}<input value={value} required={!optional} inputMode="decimal"
    onChange={e=>onInput(e.target.value)} /></label>;
}

export function ProductionFields({plan,setPlan,data,labels,single=false,materialExtra}:{
  single?:boolean; materialExtra?:(index:number)=>React.ReactNode;
  plan:PlanForm; setPlan:(draft:PlanForm)=>void; data:SupplyCatalog; labels:Names[];
}) {
  const {t}=useTranslation();
  const {materials,shifts,pairs}=plan;
  const dayLabel=(n:string) => {
    if (!integer(n,28) || !Number(n)) return "—";
    const d = new Date(data.as_of);
    d.setUTCDate(d.getUTCDate()+Number(n)-1);
    return d.toISOString().slice(0,10);
  };
  const removeLast=(kind:"materials"|"shifts")=>{
    const rows=plan[kind];
    const trim=(r:Work) => kind==="materials" ? {...r,parts:r.parts.slice(0,rows.length-1)} :
      {...r,slot:r.slot===rows.length-1 ? -1:r.slot};
    setPlan({...plan,[kind]:rows.slice(0,-1),pairs:pairs.map(p=>({
      original:trim(p.original),alternative:trim(p.alternative),
    }))});
  };
  return <section className="production-fields">
    <h3>{t("production.materials")}</h3>
    <p>{t("production.materialHelp",{unit:data.unit})}</p>
    {materials.map((row,i)=>{
      const update=(patch:Partial<MaterialRow>)=>setPlan({...plan,
        materials:changed(materials,i,{...row,...patch})});
      const lot=data.materials.find(l=>l.id===row.lot);
      return <div key={i} className="production-item">
        <strong>{materialKey(i)}</strong>
        <div className="liquidity-fields">
          <label>{t("production.source")}
            <select value={row.lot} onChange={e=>{
              const match=data.materials.find(l=>l.id===e.target.value);
              update(match ? {...material(),lot:match.id,unit:match.unit,stock:match.free} : material());
            }}>
              <option value="">{t("production.manual")}</option>
              {data.materials.map(l=><option key={l.id} value={l.id}
                disabled={materials.some((m,j)=>i!==j && m.lot===l.id)}>
                {l.sku} · {l.number} · {l.free} {l.unit}</option>)}
            </select>
          </label>
          <label>{t("production.unit")}<input required value={row.unit} readOnly={!!lot}
            maxLength={32} onChange={e=>update({unit:e.target.value})}/></label>
          {(["stock","booked","price"] as const).map(k=><NumberField key={k}
            label={t("production."+k)} value={row[k]} onInput={v=>update({[k]:v})}/>)}
        </div>
        {lot?.expires_at && <p>{t("production.expiry",{date:lot.expires_at.slice(0,10)})}</p>}
        {materialExtra?.(i)}
      </div>;
    })}
    <div className="demand-row">
      {materials.length<24 && <button type="button" className="secondary-button"
        onClick={()=>setPlan({...plan,materials:[...materials,material()]})}>{t("production.addMaterial")}</button>}
      {materials.length>1 && <button type="button" className="secondary-button"
        onClick={()=>removeLast("materials")}>{t("production.removeLast")}</button>}
    </div>
    <h3>{t("production.machines")}</h3>
    <p>{t("production.machineHelp",{start:dayLabel("1")})}</p>
    {shifts.map((s,i)=>{
      const update=(patch:Partial<ShiftRow>)=>setPlan({...plan,shifts:changed(shifts,i,{...s,...patch})});
      return <div className="production-item" key={i}>
        <strong>{s.code} · {dayLabel(s.day)}</strong>
        <div className="liquidity-fields">
          <label>{t("production.machine")}<input value={s.code} maxLength={32} required
            onChange={e=>update({code:e.target.value})}/></label>
          {(["day","minutes","booked","rate"] as const).map(k=><NumberField
            label={t("production.shift."+k)} key={k} value={s[k]} onInput={v=>update({[k]:v})}/>)}
        </div>
      </div>;
    })}
    <div className="demand-row">
      {!single && shifts.length<24 && <button type="button" className="secondary-button"
        onClick={()=>setPlan({...plan,shifts:[...shifts,shift(shifts.length)]})}>{t("production.addShift")}</button>}
      {shifts.length>1 && <button type="button" className="secondary-button"
        onClick={()=>removeLast("shifts")}>{t("production.removeLast")}</button>}
    </div>
    <h3>{t("production.recipes")}</h3>
    <p>{t(single?"cycle.recipeHelp":"production.recipeHelp")}</p>
    {pairs.map((pair,i)=><div className="production-item" key={i}>
      {!single && <strong>{t("demand.order",{n:i+1})}</strong>}
      {roles.filter(role=>!single || role==="original").map(role=>{
        const r=pair[role];
        const update=(patch:Partial<Work>)=>setPlan({...plan,
          pairs:changed(pairs,i,{...pair,[role]:{...r,...patch}})});
        return <div className="production-recipe" key={role}>
          <strong>{single?t("cycle.maker"):t("production."+role)} · {labels[i]?.[role]}</strong>
          <div className="liquidity-fields">
            <label>{t("production.slot")}<select value={r.slot} onChange={e=>update({slot:Number(e.target.value)})}>
              {r.slot<0 && <option value={-1}>—</option>}
              {shifts.map((s,n)=><option key={n} value={n}>{s.code} · {dayLabel(s.day)}</option>)}
            </select></label>
            {(["minutes","setup","extra","fixed"] as const).map(k=><NumberField key={k}
              label={t("production.job."+k)} value={r[k]} onInput={v=>update({[k]:v})}/>)}
            {materials.map((m,j)=><NumberField optional key={j}
              label={t("production.consume",{code:materialKey(j),unit:m.unit})}
              value={r.parts[j] ?? ""} onInput={v=>{
                const parts=[...r.parts];parts[j]=v;update({parts});
              }}/>)}
          </div>
        </div>;
      })}
    </div>)}
    {!single && !serializePlan(plan,dayLabel("1")) && <p className="production-hint">{t("production.incomplete")}</p>}
  </section>;
}

export function ProductionResults({report,name,amount}:{
  report:DemandReport; name:(id:string)=>string; amount:(v:string)=>string;
}) {
  const {t}=useTranslation();
  const {best,first_window:short,baseline,unit}=report;
  const selected=best.production;
  if (!selected || !short) return null;
  const money=(n:string)=>amount(n)+" "+unit;
  const paths=[["standard",baseline],["short",short],["protected",best]] as const;
  return <section className="production-results">
    <h3>{t("production.summary")}</h3>
    <p>{t("production.outlayHelp")}</p>
    <div className="production-summary">
      {(["total_cost","outlay","margin"] as const).map(k=><div key={k}>
        <span>{t("production."+k)}</span><strong>{money(selected[k])}</strong>
      </div>)}
    </div>
    {selected.batches.map(b=><div key={b.order} className="production-item">
      <strong>{t("demand.order",{n:b.order})} · {name(b.maker)} · {b.day}</strong>
      <p>{b.machine} · {t("production.batch",{n:b.minutes,qty:amount(b.quantity),cost:money(b.cost),
        raw:money(b.materials_cost),price:money(b.unit_cost),margin:money(b.margin)})}</p>
      <p>{Object.entries(b.parts).map(([k,v])=>k+" · "+amount(v)+" "+
        (selected.resources.find(r=>!r.day && r.code===k)?.unit ?? "")).join(" / ")}</p>
    </div>)}
    <h3>{t("production.load")}</h3>
    <div className="production-summary">
      {selected.resources.map(r=><div key={r.code+"-"+r.day}>
        <span>{r.code}{r.day && " · "+r.day}</span>
        <strong>{amount(r.used)} / {amount(r.available)} {r.day?t("production.min"):r.unit}</strong>
      </div>)}
    </div>
    <h3>{t("production.history")}</h3>
    <p>{t("production.compareHelp",{unit})}</p>
    <p>{t("production.shortOrders",{orders:short.chosen.join(", ")||"—"})}</p>
    <div className="production-summary">
      {paths.map(([key,path])=>path.production && <div key={key}>
        <b>{key==="short"?t("production.short"):t("demand."+key)}</b>
        <span>{t("production.total_cost")} · {money(path.production.total_cost)}</span>
        <span>{t("production.margin")} · {money(path.production.margin)}</span>
      </div>)}
    </div>
    {baseline.production?.periods?.map((period,i)=><div key={period.through} className="production-item">
      <strong>{t("production.on",{date:period.through})}</strong>
      <div className="production-summary">
        {paths.map(([key,path])=>{
          const p=path.production?.periods?.[i];
          if (!p) return null;
          return <div key={key} className={p.delayed_payments?"production-warning":""}>
            <b>{key==="short"?t("production.short"):t("demand."+key)}</b>
            <strong>{amount(p.arrears)}</strong>
            <span>{t("production.metrics",{shift:amount(p.shifted),late:p.delayed_payments,
              gain:amount(p.repaid),loss:amount(p.lost),realized:amount(p.realized_margin)})}</span>
          </div>;
        })}
      </div>
    </div>)}
    {Object.entries(short.impact).map(([id,v])=><p className="demand-loss" key={id}>
      {t("production.impact",{member:name(id),debt:money(v.extra_debt),late:v.late})}</p>)}
    {Object.keys(report.blocked).length>0 && <div className="production-hint">
      {Object.entries(report.blocked).map(([key,n])=><p key={key}>{t("production.blocked."+key)} — {n}</p>)}
    </div>}
  </section>;
}
