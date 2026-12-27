import { useTranslation } from "react-i18next";
import type { CycleReport, CycleRequest } from "./api/risk";
import { decimal, integer, normalized, NumberField, positive } from "./ProductionPlan";
import { decimalAdd } from "./shared/decimal";

type Config=NonNullable<NonNullable<CycleRequest["recovery"]>["continuity"]>;
type Report=NonNullable<NonNullable<CycleReport["restart"]>["continuity"]>;
export type Context={chain?:Record<string,string[]>;primary:Record<string,string>;members:string[];backers:string[];period:number};
type Source={member:string;capacity:string;days:string;external:string;upstream:string};
type Alternative={material:string;price:string;days:string;stages:Source[]};
type Failure={material:string;accepted:string;supplier:string};
type Input={
  enabled:boolean;outage:string;limit:string;
  fund:{member:string;cap:string}[];
  alternatives:Alternative[];repeats:Record<number,Failure>;
};
type Display={name:(key:string)=>string;amount:(value:string)=>string;money:(value:string)=>string};
const stage=():Source=>({member:"",capacity:"",days:"1",external:"0",upstream:""});
export const newContinuity=():Input=>({enabled:false,outage:"84",limit:"",fund:[],alternatives:[],repeats:{}});
const suppliers=(d:Input,c:Context,code:string)=>[c.primary[code],
  ...d.alternatives.filter(a=>a.material===code).map(a=>a.stages[0]?.member)].filter((v):v is string=>!!v);

export function continuityRequest(d:Input,c:Context):Config|null|undefined {
  if (!d.enabled) return undefined;
  if (!integer(d.outage,365) || (d.fund.length && !positive(d.limit))) return null;
  const fund:Config["fund"]={};
  for (const p of d.fund) {
    if (!c.backers.includes(p.member) || p.member in fund || !positive(p.cap)) return null;
    fund[p.member]=normalized(p.cap);
  }
  const alternatives:Config["alternatives"]=[];
  for (const a of d.alternatives) {
    const actors=a.stages.map(s=>s.member);
    const direct=suppliers(d,c,a.material);
    if (!c.primary[a.material] || !positive(a.price) || !integer(a.days,84) ||
        new Set(actors).size!==actors.length || new Set(direct).size!==direct.length) return null;
    const stages=[];
    for (const [i,s] of a.stages.entries()) {
      const next=i<a.stages.length-1;
      if (!c.members.includes(s.member) || s.member in fund || !positive(s.capacity) ||
          !integer(s.days,84) || !decimal(s.external) || (next && !positive(s.upstream))) return null;
      stages.push({member_id:s.member,capacity:normalized(s.capacity),days:+s.days,external:normalized(s.external),
        ...(next?{upstream_price:normalized(s.upstream)}:{})});
    }
    alternatives.push({material:a.material,price:normalized(a.price),lead_days:+a.days,stages});
  }
  const repeats=[];
  for (const [n,f] of Object.entries(d.repeats)) {
    if (+n<=c.period || !c.primary[f.material] || !integer(f.accepted,9999) ||
        (f.supplier && !suppliers(d,c,f.material).includes(f.supplier))) return null;
    repeats.push({period:+n,material:f.material,accepted_bps:+f.accepted,...(f.supplier?{supplier:f.supplier}:{})});
  }
  return {fund,limit:d.fund.length?normalized(d.limit):"0",outage_days:+d.outage,alternatives,repeats};
}

export function ContinuityInputs({draft:d,context:c,change,name,invalid,monthly=false,children}:{
  monthly?:boolean;children?:React.ReactNode;
  draft:Input;context:Context;change:(d:Input)=>void;name:Display["name"];invalid:boolean;
}) {
  const {t}=useTranslation();
  const edit=(patch:Partial<Input>)=>change({...d,...patch});
  const codes=Object.keys(c.primary);
  const contributors=d.fund.map(p=>p.member);
  const select=(label:string,value:string,options:string[],update:(id:string)=>void,empty="—",material=false)=>
    <label>{label}<select value={value} onChange={e=>update(e.target.value)}>
      <option value="">{empty}</option>
      {options.map(k=><option key={k} value={k}>{material?k:name(k)}</option>)}
    </select></label>;
  const remove=(label:string,run:()=>void)=>
    <button type="button" className="secondary-button" onClick={run}>{label}</button>;
  return <section className="production-fields">
    <label className="production-toggle">
      <input type="checkbox" checked={d.enabled} onChange={e=>edit({enabled:e.target.checked})}/>
      {t(monthly?"outlook.enable":"continuity.enable")}
    </label>
    {d.enabled && <>
      {children}
      <h3>{t("continuity.fund")}</h3>
      <p>{t(monthly?"outlook.fundHelp":"continuity.fundHelp")}</p>
      {d.fund.map((row,i)=>{
        const update=(patch:Partial<typeof row>)=>edit({fund:d.fund.map((r,j)=>i===j?{...r,...patch}:r)});
        return <div className="liquidity-fields" key={i}>
          {select(t("continuity.backer",{n:i+1}),row.member,c.backers.filter(k=>
            !contributors.includes(k) || k===row.member),member=>update({member}))}
          <NumberField label={t("continuity.cap",{n:i+1})} value={row.cap} onInput={cap=>update({cap})}/>
          {remove(t("restart.remove",{n:i+1}),()=>edit({fund:d.fund.filter((_,j)=>j!==i)}))}
        </div>;
      })}
      {!!d.fund.length && <div className="liquidity-fields">
        <NumberField label={t("continuity.limit")} value={d.limit} onInput={limit=>edit({limit})}/>
      </div>}
      {d.fund.length<Math.min(24,c.backers.length) && <div className="demand-row">
        <button type="button" className="secondary-button" onClick={()=>edit({fund:[...d.fund,{member:"",cap:""}]})}>
          {t("continuity.addBacker")}</button>
      </div>}
      {!c.backers.length && <p>{t("continuity.noBackers")}</p>}
      <h3>{t("continuity.routes")}</h3>
      <p>{t("continuity.help")}</p>
      <div className="liquidity-fields">
        <NumberField label={t("continuity.outage")} value={d.outage} onInput={outage=>edit({outage})}/>
      </div>
      {d.alternatives.map((a,i)=>{
        const update=(v:Partial<Alternative>)=>edit({alternatives:d.alternatives.map((r,j)=>i===j?{...r,...v}:r)});
        return <div key={i} className="production-item">
          <div className="demand-row"><b>{t("continuity.path",{n:i+1})}</b>
            {remove(t("continuity.dropPath"),()=>edit({alternatives:d.alternatives.filter((_,j)=>i!==j)}))}
          </div>
          <div className="liquidity-fields">
            {select(t("continuity.raw"),a.material,codes,material=>update({material}),"—",true)}
            <NumberField label={t("continuity.price")} value={a.price} onInput={price=>update({price})}/>
            <NumberField label={t("continuity.lead")} value={a.days} onInput={days=>update({days})}/>
          </div>
          {a.stages.map((s,j)=>{
            const patch=(v:Partial<Source>)=>update({stages:a.stages.map((r,k)=>j===k?{...r,...v}:r)});
            return <div className="liquidity-fields" key={j}>
              {select(t("continuity.actor",{n:i+1,j:j+1}),s.member,c.members.filter(k=>!contributors.includes(k)
                && (j>0 || k!==c.primary[a.material])),member=>patch({member}))}
              {(["capacity","days","external"] as const).map(key=><NumberField key={key}
                label={t(key==="capacity"?"continuity.capacity":"chain."+key)} value={s[key]} onInput={v=>patch({[key]:v})}/>)}
              {j+1<a.stages.length && <NumberField label={t("chain.inputPrice",{n:j+2})}
                value={s.upstream} onInput={upstream=>patch({upstream})}/>}
            </div>;
          })}
          <div className="demand-row">
            {a.stages.length<3 && <button type="button" className="secondary-button"
              onClick={()=>update({stages:[...a.stages,stage()]})}>{t("continuity.extend")}</button>}
            {a.stages.length>1 && remove(t("continuity.shorten"),()=>update({stages:a.stages.slice(0,-1)}))}
          </div>
        </div>;
      })}
      {!codes.length && <p>{t("continuity.local")}</p>}
      {!!codes.length && d.alternatives.length<4 && <div className="demand-row">
        <button type="button" className="secondary-button"
          onClick={()=>edit({alternatives:[...d.alternatives,{material:codes[0]!,price:"",days:"",stages:[stage()]}]})}>
          {t("continuity.addPath")}</button>
      </div>}
      {!monthly && !!codes.length && <><h3>{t("continuity.repeat")}</h3><p>{t("continuity.repeatHelp")}</p></>}
      {!monthly && [2,3].filter(n=>n>c.period && codes.length).map(n=>{
        const row=d.repeats[n];
        const patch=(v:Partial<Failure>)=>edit({repeats:{...d.repeats,
          [n]:{material:codes[0]!,accepted:"0",supplier:"",...row,...v}}});
        return <div key={n}>
          <label className="production-toggle">
            <input type="checkbox" checked={!!row} onChange={e=>{
              if (e.target.checked) patch({});
              else {const repeats={...d.repeats};delete repeats[n];edit({repeats});}
            }}/>{t("continuity.when",{n})}
          </label>
          {row && <div className="liquidity-fields">
            {select(t("continuity.raw"),row.material,codes,material=>patch({material,supplier:""}),"—",true)}
            {select(t("continuity.target"),row.supplier,[...new Set(suppliers(d,c,row.material))],
              supplier=>patch({supplier}),t("continuity.any"))}
            <NumberField label={t("continuity.accepted")} value={row.accepted} onInput={accepted=>patch({accepted})}/>
          </div>}
        </div>;
      })}
      {invalid && <p className="production-hint">{t("continuity.invalid")}</p>}
    </>}
  </section>;
}

export function ContinuityResults({data:s,money,name,amount,units}:Display & {data:Report;units:Record<string,string>}) {
  const {t}=useTranslation();
  return <section>
    <h3>{t("continuity.fund")}</h3>
    <div className="production-summary">
      <div><b>{t("continuity.locked")}</b><strong>{money(decimalAdd("0",...Object.values(s.locked)))}</strong></div>
      <div><b>{t("continuity.spent")}</b><strong>{money(s.spent)}</strong></div>
      <div><b>{t("continuity.returned")}</b><strong>{money(s.remaining)}</strong></div>
    </div>
    {Object.entries(s.locked).map(([key,n])=><p key={key}>{t("continuity.share",
      {who:name(key),reserved:money(n),used:money(s.contributions?.[key]??"0")})}</p>)}
    <p className={s.readiness==="ready"?"liquidity-mode":"production-hint"}>
      <b>{t("continuity.block")}</b> · {t("continuity."+(s.readiness==="outage"?"outageEnd":s.readiness))}
    </p>
    <h3>{t("continuity.history")}</h3>
    {s.windows?.map(w=><div className="cycle-stock" key={w.period}>
      <b>{t("cycle.period",{n:w.period})} · {t("continuity.check",{n:w.checked})}</b>
      {Object.entries(w.paths).map(([code,steps])=><p key={code}>
        {code} · {w.switched.includes(code) && <strong>{t("continuity.changed")} · </strong>}
        {steps.map(name).join(" ← ")} · {money(w.charges[code]!)}</p>)}
      <p>{t("continuity.grant",{paid:money(w.grant),left:money(w.remaining)})}</p>
      {Object.entries(w.rejected).map(([reason,count])=><p key={reason}>
        {t("continuity.veto",{n:count})} · {t("restart.reason."+reason)}</p>)}
      {s.skipped?.includes(w.period) && <p>{t("continuity.skipped")}</p>}
      {s.failures?.filter(f=>f.period===w.period).map(f=><div className="production-hint" key={f.material}>
        <b>{t("continuity.failed",{code:f.material,day:f.day,who:name(f.supplier)})}</b>
        <p>{t("restart.received",{name:name(f.order.recipient),q:amount(f.order.accepted),
          ordered:amount(f.order.ordered),unit:units[f.material]})}</p>
        <p>{t("continuity.debt",{free:money(f.order.unlocked),back:money(f.order.refunded),due:money(f.order.due)})}</p>
      </div>)}
    </div>)}
  </section>;
}
