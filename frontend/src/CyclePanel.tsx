import { useMutation } from "@tanstack/react-query";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { evaluateCycle, type CycleReport, type CycleRequest, type SupplyCatalog } from "./api/risk";
import { decimal, integer, materialKey, newPlan, normalized, NumberField,
  positive, ProductionFields, serializePlan, type PlanForm } from "./ProductionPlan";
import { ChainInputs, chainRequest, LocalResults, newChain, ShockResults, syncMaterials } from "./ChainPlan";
import { FundingResults, newStages, RestartResults, StageInputs, stageRequest } from "./RestartPlan";
import { ContinuityInputs, continuityRequest, newContinuity } from "./ContinuityPlan";
import { newOutlook, OutlookInputs, outlookRequest, OutlookResults } from "./OutlookPlan";
import { userErrorMessage } from "./shared/api-error";
import { formatLocalDateTime } from "./shared/date-time";
import { decimalIsPositive, decimalSubtract } from "./shared/decimal";

type Display = { name:(id:string)=>string; amount:(n:string)=>string };
type Props = Display & {
  policy:string; data:SupplyCatalog; refresh:()=>void; fetching:boolean;
};
const bid = () => ({ buyer_id:"", quantity:"", budget:"" });
const supply = () => ({ price:"", limit:"", lead_days:"", return_bps:"0" });
const capital = {
  wear_per_minute:"0", own_limit:"0", advance_bps:"0", line_limit:"0", fee_bps:"0",
};
type Quote = ReturnType<typeof supply>;
type Funds = typeof capital;

function inputs(plan:PlanForm, start:string, quotes:Quote[], funds:Funds, capacity:string) {
  const spec = serializePlan(plan,start,true);
  const job = spec?.jobs["1"]?.original;
  const shift = spec?.machines[0];
  if (!spec || !job || !shift || !positive(capacity) ||
      Object.keys(job.parts).length !== spec.materials.length ||
      ![funds.wear_per_minute,funds.own_limit,funds.line_limit].every(decimal) ||
      !integer(funds.fee_bps,10000) || !integer(funds.advance_bps,10000)) return null;
  const restock:CycleRequest["terms"]["restock"] = {};
  for (const [i,m] of spec.materials.entries()) {
    const q = quotes[i];
    if (!q || !decimal(q.price) || !decimal(q.limit) || !integer(q.lead_days,84) ||
        !integer(q.return_bps,10000)) return null;
    restock[m.code] = {
      price:normalized(q.price), limit:normalized(q.limit),
      lead_days:Number(q.lead_days), return_bps:Number(q.return_bps),
    };
  }
  return {
    materials:spec.materials, shift, job, restock, repeat_capacity:normalized(capacity),
    wear_per_minute:normalized(funds.wear_per_minute), own_limit:normalized(funds.own_limit),
    advance_bps:Number(funds.advance_bps), line_limit:normalized(funds.line_limit),
    fee_bps:Number(funds.fee_bps),
  };
}

export function CyclePanel({policy,data,refresh,fetching,name,amount}:Props) {
  const {t}=useTranslation();
  const [routeId,setRoute]=useState("");
  const [capacity,setCapacity]=useState("");
  const [bids,setBids]=useState([bid()]);
  const [plan,setPlan]=useState(()=>newPlan(1));
  const [quotes,setQuotes]=useState([supply()]);
  const [funds,setFunds]=useState(capital);
  const [draft,setDraft]=useState(newChain);
  const [stages,setStages]=useState(newStages);
  const [continuity,setContinuity]=useState(newContinuity);
  const [outlook,setOutlook]=useState(newOutlook);
  const [buffer,setBuffer]=useState(false);
  const [lender,setLender]=useState("");
  const [cash,setCash]=useState<Record<string,string>>({});
  const calc=useMutation({mutationFn:(body:CycleRequest)=>evaluateCycle(policy,body),gcTime:0});
  const pending=calc.isPending || fetching;
  const start=data.as_of.slice(0,10);
  const end=new Date(Date.parse(data.as_of)+83*86400000).toISOString().slice(0,10);
  const routes=data.routes.filter(r=>r.dispatch>=start);
  const route=routes.find(r=>r.id===routeId);
  const members=data.members.filter(id=>id!==route?.seller_id);
  const used=new Set(bids.map(b=>b.buyer_id));
  const terms=inputs(plan,start,quotes,funds,capacity);
  const funded=positive(funds.line_limit);
  const localMembers=members.filter(id=>id!==lender);
  const extra=chainRequest(draft,localMembers,plan.pairs[0]!.original.extra);
  const parties=new Set([...used,...draft.labour.map(row=>row.member),
    ...Object.values(draft.sources).flat().map(stage=>stage.member_id)]);
  const sponsors=localMembers.filter(id=>!parties.has(id));
  const protection=stageRequest(stages,sponsors,draft.event,!!route?.divisible);
  const pledged=new Set(stages.pledges.map(p=>p.member));
  const context={
    chain:Object.fromEntries(Object.entries(draft.sources).map(([k,path])=>[k,path.map(step=>step.member_id)])),
    primary:Object.fromEntries(Object.entries(draft.sources).filter(([,path])=>path[0]?.member_id)
      .map(([code,path])=>[code,path[0]!.member_id])),
    members:localMembers.filter(id=>!pledged.has(id)),backers:sponsors.filter(id=>!pledged.has(id)),period:+draft.period,
  };
  const active=!!(stages.enabled && draft.event && stages.resume && context.period<3);
  const support=active?continuityRequest(continuity,context):undefined;
  const projection=outlookRequest(outlook,context);
  const ready=projection!==null && !!route && !!terms && !!extra && !!protection && support!==null && bids.every(b=>members.includes(b.buyer_id) &&
    positive(b.quantity) && decimal(b.budget)) && used.size===bids.length &&
    (funded ? members.includes(lender) && !used.has(lender) : terms.fee_bps===0) &&
    Object.values(cash).every(v=>!v || decimal(v));
  const updatePlan=(next:PlanForm)=>{
    calc.reset();
    setQuotes(next.materials.map((m,i)=>m.lot===plan.materials[i]?.lot ? quotes[i] ?? supply() : supply()));
    setDraft(syncMaterials(draft,plan,next));
    setPlan(next);
  };
  const updateBids=(next:typeof bids)=>{calc.reset();setBids(next);};
  return <div className="liquidity-review">
    <p className="liquidity-mode">{t("cycle.scope")}</p>
    <div className="demand-row">
      <span>{t("demand.window",{time:formatLocalDateTime(data.as_of),end,unit:data.unit})}</span>
      <button className="secondary-button" type="button" disabled={pending} onClick={()=>{calc.reset();refresh();}}>
        <RefreshCw size={15}/>{t("demand.refresh")}
      </button>
    </div>
    {!routes.length ? <p>{t("cycle.empty")}</p> :
      <form className="demand-form" aria-label={t("cycle.tab")} onChangeCapture={()=>calc.reset()}
        onSubmit={e=>{
          e.preventDefault();
          if (!ready || pending || !terms || !extra || !protection) return;
          calc.mutate({
            ...(projection?{outlook:projection}:{}),
            route:routeId,start,terms:{...terms,require_buffer:buffer,chain:extra.chain,stages:protection.stages},
            shock:extra.shock,recovery:support && protection.recovery?
              {...protection.recovery,continuity:support}:protection.recovery,...(funded ? {lender_id:lender} : {}),
            bids:bids.map(b=>({...b,quantity:normalized(b.quantity),budget:normalized(b.budget)})),
            cash:Object.fromEntries(Object.entries(cash).filter(([,v])=>v).map(([k,v])=>[k,normalized(v)])),
          });
        }}>
        <fieldset disabled={pending} className="demand-inputs">
          <legend>{t("cycle.orders")}</legend>
          <p>{t("cycle.ordersHelp")}</p>
          <div className="demand-order">
            <label>{t("cycle.maker")}
              <select required value={routeId} onChange={e=>{
                setRoute(e.target.value);setBids([bid()]);setLender("");setCapacity("");
                setPlan(newPlan(1));setDraft(newChain());setStages(newStages());setContinuity(newContinuity());setQuotes([supply()]);setFunds(capital);
              }}>
                <option value="">—</option>
                {routes.map(r=><option key={r.id} value={r.id}>{[name(r.seller_id),r.product,r.grade,
                  amount(r.free)+" "+r.unit,r.destination,r.delivery,r.id.slice(0,8)].join(" · ")}</option>)}
              </select>
            </label>
            {route && <>
              <p>{t("demand.route",{...route,item:route.product,currency:data.unit,
                price:amount(route.price),fees:amount(route.fees)})}</p>
              <p>{t("cycle.limit",{min:amount(route.minimum),free:amount(route.free),unit:route.unit,
                dispatch:route.dispatch,expiry:formatLocalDateTime(route.valid_until)})} {!route.divisible && t("demand.whole")}</p>
            </>}
            <NumberField label={t("cycle.capacity")} value={capacity} onInput={setCapacity}/>
          </div>
          {bids.map((b,i)=>{
            const update=(patch:Partial<typeof b>)=>updateBids(bids.map((r,j)=>i===j?{...b,...patch}:r));
            return <div className="demand-order" key={i}>
              <div className="demand-row">
                <strong>{t("demand.order",{n:i+1})}</strong>
                {bids.length>1 && <button type="button" className="secondary-button"
                  onClick={()=>updateBids(bids.filter((_,j)=>j!==i))}><Trash2 size={14}/>{t("demand.remove")}</button>}
              </div>
              <div className="liquidity-fields">
                <label>{t("demand.buyer")}<select required value={b.buyer_id} disabled={!route}
                  onChange={e=>update({buyer_id:e.target.value})}>
                  <option value="">—</option>
                  {members.filter(id=>id!==lender && (id===b.buyer_id || !used.has(id))).map(id=>
                    <option key={id} value={id}>{name(id)}</option>)}
                </select></label>
                {(["quantity","budget"] as const).map(k=><NumberField key={k}
                  label={t(k==="budget" && outlook.supply.enabled?"outlook.budget":"cycle."+k)} value={b[k]} onInput={v=>update({[k]:v})}/>)}
              </div>
            </div>;
          })}
          {bids.length<Math.min(6,members.length-(lender?1:0)) && <button type="button" className="secondary-button"
            onClick={()=>updateBids([...bids,bid()])}><Plus size={14}/>{t("demand.add")}</button>}
          <ProductionFields single plan={plan} setPlan={updatePlan} data={data}
            labels={[{original:route ? name(route.seller_id)+" · "+route.product+" · "+route.unit : "—",alternative:""}]}
            materialExtra={i=><div className="liquidity-fields">
              {(["price","limit","lead_days","return_bps"] as const).map(k=><NumberField key={k}
                label={t("cycle.restock."+k)} value={quotes[i]![k]}
                onInput={v=>setQuotes(quotes.map((q,j)=>i===j?{...q,[k]:v}:q))}/>)}
            </div>}/>
          <ChainInputs plan={plan} draft={draft} members={localMembers} name={name}
            change={v=>{
              calc.reset();
              if (v.period!==draft.period || v.event!==draft.event) setContinuity({...continuity,repeats:{}});
              setDraft(v);
            }} invalid={!extra}/>
          <h3>{t("cycle.capital")}</h3>
          <p>{t("cycle.fundingHelp",{unit:data.unit})}</p>
          <div className="liquidity-fields">
            {(Object.keys(funds) as (keyof Funds)[]).map(k=><NumberField key={k}
              label={t("cycle."+k)} value={funds[k]}
              onInput={v=>{
                setFunds({...funds,[k]:v});
                if (k==="line_limit" && !positive(v)) setLender("");
              }}/>)}
            <label>{t("cycle.lender")}<select value={lender} required={funded} disabled={!funded}
              onChange={e=>setLender(e.target.value)}>
              <option value="">—</option>
              {members.filter(id=>!used.has(id)).map(id=><option key={id} value={id}>{name(id)}</option>)}
            </select></label>
          </div>
          <StageInputs draft={stages} members={sponsors} event={draft.event} name={name}
            change={v=>{calc.reset();setStages(v);}} invalid={!protection} divisible={!!route?.divisible}/>
          {active && <ContinuityInputs draft={continuity} context={context} name={name} invalid={support===null}
            change={v=>{calc.reset();setContinuity(v);}}/>}
          <OutlookInputs draft={outlook} ctx={context} name={name} change={v=>{calc.reset();setOutlook(v);}}/>
          <h3>{t("demand.cash",{unit:data.unit})}</h3>
          <p>{t("demand.cashHelp")}</p>
          <div className="liquidity-fields liquidity-budgets">
            {data.members.map(id=><NumberField optional key={id} label={t("demand.balance")+" · "+name(id)}
              value={cash[id] ?? ""} onInput={v=>setCash({...cash,[id]:v})}/>)}
          </div>
          <label className="production-toggle">
            <input type="checkbox" checked={buffer} onChange={e=>setBuffer(e.target.checked)}/>
            {t("cycle.buffer")}
          </label>
          <p>{t("cycle.bufferHelp")}</p>
          {!ready && <p className="production-hint">{t("cycle.incomplete")}</p>}
          <button className="primary-button" disabled={!ready}>{t(outlook.supply.enabled?"outlook.run":"cycle.run")}</button>
        </fieldset>
      </form>}
    {calc.isPending && <p role="status">{t("common.loading")}</p>}
    {calc.error && <p className="form-error" role="alert">{userErrorMessage(calc.error)}</p>}
    {calc.data && <Results report={calc.data} shock={!!draft.event} amount={amount} name={name} plan={plan}/>}
  </div>;
}

function Results({report,name,amount,plan,shock}:Display & {report:CycleReport;plan:PlanForm;shock:boolean}) {
  const {t}=useTranslation();
  const {best,example,unit,product_unit}=report;
  const money=(v:string)=>amount(v)+" "+unit;
  const failure=()=>{
    if (!example) return null;
    const {period,resource,reason,shortage}=example;
    const index=plan.materials.findIndex((_,i)=>materialKey(i)===resource);
    const raw=["initial_stock","supply","precision","stage_capacity"].includes(reason);
    const measure=reason==="equipment" ? t("production.min") : ["lead_time","stage_lead"].includes(reason) ? t("cycle.days") :
      reason==="capacity" ? product_unit : raw ? plan.materials[index]?.unit : unit;
    const detail=[t("cycle.period",{n:period}),resource && name(resource),t("cycle.blocked."+reason),
      decimalIsPositive(shortage) && t("cycle.short",{value:amount(shortage)+" "+measure})];
    return <div className="production-hint">
      <b>{t("cycle.example",{buyers:example.buyers.map(name).join(", ")})}</b>
      <p>{detail.filter(Boolean).join(" · ")}</p>
    </div>;
  };
  return <section className="production-results cycle-results" aria-live="polite">
    <h3>{t(best?"cycle.ok":"cycle.none")}</h3>
    <p>{t("cycle.checked",{n:report.checked,failed:report.failed_limits,end:report.through})}</p>
    {best && <>
      <strong>{t("cycle.buyers",{buyers:best.buyers.map(name).join(", ")})}</strong>
      {report.outlook && <>
        <OutlookResults data={report.outlook} name={name} money={money} amount={amount}
          units={Object.fromEntries(best.periods[0]!.materials.map(m=>[m.code,m.unit]))}/>
        <p>{t("outlook.excluded",{held:money(report.outlook_held??"0"),unconfirmed:money(report.outlook_unconfirmed??"0")})}</p>
      </>}
      {report.restart ? <RestartResults fault={report.restart} product={product_unit}
        units={Object.fromEntries(best.periods[0]!.materials.map(m=>[m.code,m.unit]))}
        name={name} money={money} amount={amount}/> :
        shock && <ShockResults report={report} name={name} money={money} amount={amount}/>}
      {(report.interruption || report.restart || report.outlook) && <h3>{t("chain.normal")}</h3>}
      <div className="production-summary">
        <div><span>{t("cycle.volume")}</span><strong>{amount(best.volume)} {product_unit}</strong>
          <span>{t("cycle.sales",{value:money(best.sales)})}</span></div>
        <div><span>{t("cycle.peak")}</span><strong>{money(best.peak_draw)}</strong>
          <span>{t("cycle.fees",{value:money(best.financing_fees)})}</span></div>
        <div><span>{t("cycle.surplus")}</span>
          <strong>{money(decimalSubtract(best.margin,best.periods[0]!.initial_cost))}</strong>
          <span>{t("cycle.avoided",{value:money(best.avoided)})}</span></div>
      </div>
      <p className={decimalIsPositive(best.next_buyer_gap) || decimalIsPositive(best.next_start_gap)
        ? "production-hint" : "liquidity-mode"}>
        {t("cycle.gaps",{buyer:money(best.next_buyer_gap),start:money(best.next_start_gap)})}
      </p>
      {best.periods.map((p,i)=><div className="production-item" key={p.number}>
        <div className="demand-row">
          <strong>{t("cycle.period",{n:p.number})} · {t("production.on",{date:p.through})}</strong>
          <span>{t("cycle.dates",{day:p.production,sale:p.sale})}</span>
        </div>
        <div className="production-summary">
          <div><b>{t("cycle.funding")}</b>
            {(["advance","own","draw","repaid","fee"] as const).map(k=>
              <span key={k}>{t("cycle."+k)} · {money(p[k])}</span>)}</div>
          <div><b>{t("cycle.batch")}</b>
            {(["goods","freight","outlay","initial_cost","restock_cost","wear"] as const).map(k=>
              <span key={k}>{t("cycle."+k)} · {money(p[k])}</span>)}</div>
          <div><span>{t("production.margin")}</span><strong>{money(p.margin)}</strong>
            <span>{t("cycle.debt",{base:money(report.baseline[i]!),actual:money(p.arrears)})}</span>
            <span>{t("cycle.saved",{value:money(p.cumulative_wear)})}</span>
            <span>{t("cycle.cash",{value:money(p.funds)})}</span></div>
        </div>
        {p.funding && <FundingResults funding={p.funding} money={money}/>}
        <LocalResults period={p} name={name} money={money} amount={amount}/>
        {p.materials.map(r=><div className="cycle-stock" key={r.code}>
          <b>{r.code} · {r.unit}</b>
          <p>{t("cycle.stock",{start:amount(r.opening),build:amount(r.initial_purchase),use:amount(r.used),
            back:amount(r.returned),buy:amount(r.purchased),end:amount(r.closing)})}</p>
          {r.ordered && <p>{t("cycle.datesRaw",{from:r.ordered,to:r.arrival,value:money(r.cost)})}</p>}
        </div>)}
      </div>)}
    </>}
    {failure()}
    {Object.entries(report.blocked).map(([reason,count])=>
      <p className="demand-loss" key={reason}>{t("cycle.blocked."+reason)} — {count}</p>)}
    <p>{t("demand.disclosure",{time:formatLocalDateTime(report.as_of),expiry:formatLocalDateTime(report.valid_until),
      held:money(report.held),conditional:money(report.unconfirmed)})}</p>
    <p>{t("cycle.assumptions")}</p>
  </section>;
}
