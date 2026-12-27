import { useMutation, useQuery } from "@tanstack/react-query";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { Cooperative, Principal } from "./api/admin";
import type { InventoryMember } from "./api/inventory";
import { evaluateDemand, getSupply, type DemandReport, type DemandRequest,
  type RiskPolicy, type SupplyCatalog } from "./api/risk";
import { newPair, newPlan, ProductionFields, ProductionResults, serializePlan, type PlanForm } from "./ProductionPlan";
import { CyclePanel } from "./CyclePanel";
import { canSeeLiquidity } from "./LiquidityPanel";
import { userErrorMessage } from "./shared/api-error";
import { formatLocalDateTime } from "./shared/date-time";
import { decimalIsPositive, decimalSubtract, formatDecimal } from "./shared/decimal";

type Props = {
  principal: Principal;
  cycleMode?: boolean;
  members: InventoryMember[];
  policies: RiskPolicy[];
  cooperatives: Cooperative[];
};
type Draft = { buyer_id:string; original:string; alternative:string; quantity:string; spare:string };
type Route = SupplyCatalog["routes"][number];
const blank = (): Draft => ({buyer_id:"", original:"", alternative:"", quantity:"", spare:""});
const clean = (s:string) => s.trim().replace(",",".");
const numeric = (s:string) => /^\d{1,26}(\.\d{1,12})?$/.test(clean(s));

export function DemandPanel({principal, policies, cooperatives, members, cycleMode=false}: Props) {
  const {t} = useTranslation();
  const [selected,setSelected] = useState("");
  const choices = policies.filter(p => p.status === "ACTIVE" && p.terms_payload?.trade_limits &&
    canSeeLiquidity(principal,p.cooperative_id));
  const policy = choices.find(p => p.id === selected) ?? choices[0];
  if (!policy) return <p className="state">{t("demand.noPolicy")}</p>;
  return <section className="panel liquidity-panel demand-panel">
    <div className="panel-heading">
      <h2>{t(cycleMode ? "cycle.tab" : "demand.title")}</h2>
      <label>{t("liquidity.scope")}
        <select value={policy.id} onChange={e => setSelected(e.target.value)}>
          {choices.map(p => <option value={p.id} key={p.id}>
            {cooperatives.find(c => c.id === p.cooperative_id)?.name ?? p.cooperative_id}
            {" · "}{p.denomination} · v{p.policy_version}
          </option>)}
        </select>
      </label>
    </div>
    <Planner cycleMode={cycleMode} key={principal.user_id+":"+policy.id+":"+cycleMode} policy={policy.id} user={principal.user_id}
      members={members.filter(m => m.cooperative_id === policy.cooperative_id)} />
  </section>;
}

function Planner({user,policy,members,cycleMode}: {user:string;policy:string;members:InventoryMember[];cycleMode:boolean}) {
  const {t,i18n} = useTranslation();
  const query = useQuery({
    queryKey:["risk","demand",user,policy], queryFn:() => getSupply(policy),
    gcTime:0, refetchOnWindowFocus:false, refetchOnReconnect:false,
  });
  const calc = useMutation({mutationFn:(body:DemandRequest) => evaluateDemand(policy,body),gcTime:0});
  const [lines,setLines] = useState<Draft[]>([blank()]);
  const [cash,setCash] = useState<Record<string,string>>({});
  const [threshold,setThreshold] = useState("");
  const [plan,setPlan] = useState<PlanForm|null>(null);
  const [includeProduction,setIncludeProduction] = useState(false);
  const data = query.data;
  const production = includeProduction && plan && data ? serializePlan(plan,data.as_of.slice(0,10)) : null;
  const end = data && includeProduction
    ? new Date(Date.parse(data.as_of)+83*86400000).toISOString().slice(0,10)
    : data?.through;
  const names = new Map(members.map(m => [m.member_id,m.display_name+" · "+m.member_number]));
  const name = (id:string) => names.get(id) ?? id;
  const amount = (n:string) => formatDecimal(n,i18n.language,{maximumFractionDigits:12});
  if (query.isPending) return <p className="state">{t("common.loading")}</p>;
  const refresh = () => {calc.reset();setPlan(null);setIncludeProduction(false);setLines([blank()]);void query.refetch();};
  if (cycleMode) {
    if (query.error || !data) return <div className="liquidity-review">
      <p role="alert" className="form-error">{userErrorMessage(query.error)}</p>
      <button type="button" className="secondary-button" disabled={query.isFetching} onClick={refresh}>{t("demand.refresh")}</button>
    </div>;
    return <CyclePanel key={query.dataUpdatedAt} data={data} policy={policy} refresh={refresh}
      fetching={query.isFetching} name={name} amount={amount}/>;
  }
  const pending = calc.isPending || query.isFetching;
  const routes = data?.routes ?? [];
  const find = (id:string) => routes.find(r => r.id === id);
  const compatible = (original:Route,other:Route) =>
    original.seller_id !== other.seller_id && other.equivalent === original.equivalent;
  const paired = routes.filter(r => routes.some(other => compatible(r,other)));
  const label = (r:Route) => [name(r.seller_id),r.product,r.grade,amount(r.free)+" "+r.unit,r.destination,r.delivery,r.id.slice(0,8)].join(" · ");
  const change = (index:number, patch:Partial<Draft>) => {
    calc.reset();
    if (plan && ("original" in patch || "alternative" in patch)) {
      setPlan({...plan,pairs:plan.pairs.map((pair,i)=>i===index ? newPair() : pair)});
    }
    setLines(old => old.map((r,i) => i === index ? {...r,...patch} : r));
  };
  const ready = (!includeProduction || !!production) && lines.every(r => r.buyer_id && find(r.original) && find(r.alternative) &&
    numeric(r.quantity) && decimalIsPositive(clean(r.quantity)) && numeric(r.spare)) &&
    Object.values(cash).every(s => !s || numeric(s)) && threshold !== "" &&
    Number.isInteger(Number(threshold)) && Number(threshold) >= 0 && Number(threshold) <= 10000;
  return <div className="liquidity-review">
    <p className="liquidity-mode">{t("demand.readOnly")}</p>
    <div className="demand-row">
      <span>{data && t("demand.window",{time:formatLocalDateTime(data.as_of),end,unit:data.unit})}</span>
      <button className="secondary-button" type="button" onClick={refresh} disabled={pending}>
        <RefreshCw size={15}/>{t("demand.refresh")}
      </button>
    </div>
    {query.error ? <p role="alert" className="form-error">{userErrorMessage(query.error)}</p> :
      !data || !paired.length ? <p>{t("demand.empty")}</p> :
      <form className="demand-form" aria-label={t("demand.title")} onSubmit={e => {
        e.preventDefault();
        if (!ready || pending) return;
        calc.mutate({
          orders:lines.map(r => ({...r,quantity:clean(r.quantity),spare:clean(r.spare)})),
          cash:Object.fromEntries(Object.entries(cash).filter(([id,s]) => s && data.members.includes(id)).map(([k,s]) => [k,clean(s)])),
          max_loss_bps:Number(threshold), ...(production ? {production} : {}),
        });
      }}>
        <fieldset disabled={pending} className="demand-inputs">
          <legend>{t("demand.basket")}</legend>
          <p>{t("demand.match")}</p>
          {lines.map((row,index) => {
            const source = find(row.original);
            const target = find(row.alternative);
            return <div key={index} className="demand-order">
              <div className="demand-row">
                <strong>{t("demand.order",{n:index+1})}</strong>
                {lines.length > 1 && <button type="button" className="secondary-button"
                  onClick={() => {calc.reset();if(plan) setPlan({...plan,pairs:plan.pairs.filter((_,i)=>i!==index)});setLines(lines.filter((_,i) => i !== index));}}>
                  <Trash2 size={14}/>{t("demand.remove")}
                </button>}
              </div>
              <div className="liquidity-fields">
                <label>{t("demand.buyer")}<select required value={row.buyer_id}
                  onChange={e => change(index,{...blank(),buyer_id:e.target.value})}>
                  <option value="">—</option>
                  {data.members.map(id => <option key={id} value={id}>{name(id)}</option>)}
                </select></label>
                <label>{t("demand.source")}<select required disabled={!row.buyer_id} value={row.original}
                  onChange={e => change(index,{original:e.target.value,alternative:"",spare:""})}>
                  <option value="">—</option>
                  {paired.filter(r => r.seller_id !== row.buyer_id && paired.some(other =>
                    compatible(r,other) && other.seller_id !== row.buyer_id)).map(r =>
                    <option key={r.id} value={r.id}>{label(r)}</option>)}
                </select></label>
                <label>{t("demand.target")}<select required disabled={!source} value={row.alternative}
                  onChange={e => change(index,{alternative:e.target.value,spare:""})}>
                  <option value="">—</option>
                  {source && paired.filter(r => compatible(source,r) && r.seller_id !== row.buyer_id)
                    .map(r => <option key={r.id} value={r.id}>{label(r)}</option>)}
                </select></label>
              </div>
              {source && <p>{t("demand.route",{item:source.product,grade:source.grade,unit:source.unit,
                price:amount(source.price),fees:amount(source.fees),currency:data.unit,
                destination:source.destination,delivery:source.delivery,due:source.due})}</p>}
              {source && target && <p>{t("demand.free",{unit:source.unit,source:amount(source.free),
                target:amount(target.free),minA:amount(source.minimum),minB:amount(target.minimum)})}
                {(!source.divisible || !target.divisible) && " "+t("demand.whole")}</p>}
              <div className="liquidity-fields">
                <label>{t("demand.quantity")}<input inputMode="decimal" required value={row.quantity}
                  onChange={e => change(index,{quantity:e.target.value})} /></label>
                <label>{t("demand.spare")}<input inputMode="decimal" required value={row.spare}
                  onChange={e => change(index,{spare:e.target.value})} /></label>
              </div>
            </div>;
          })}
          {lines.length < 6 && <button className="secondary-button" type="button"
            onClick={() => {calc.reset();if(plan) setPlan({...plan,pairs:[...plan.pairs,newPair()]});setLines([...lines,blank()]);}}><Plus size={15}/>{t("demand.add")}</button>}
          <p>{t("demand.capacityHelp")}</p>
          <label className="production-toggle">
            <input type="checkbox" checked={includeProduction} onChange={e=>{
              calc.reset();setIncludeProduction(e.target.checked);
              if (!plan && e.target.checked) setPlan(newPlan(lines.length));
            }}/>{t("production.enable")}
          </label>
          {includeProduction && plan && <ProductionFields plan={plan} data={data} setPlan={v=>{calc.reset();setPlan(v);}}
            labels={lines.map(r=>{
              const title=(id:string)=>{
                const route=find(id);
                return route ? name(route.seller_id)+" · "+route.product+" · "+route.unit+" · "+
                  t("production.by",{date:route.dispatch}) : "—";
              };
              return {original:title(r.original),alternative:title(r.alternative)};
            })}/>}

          <label>{t("demand.limit")}<input type="number" min={0} max={10000} required value={threshold}
            onChange={e => {calc.reset();setThreshold(e.target.value);}}/></label>
          <p>{t("demand.guard")}</p>
          <h3>{t("demand.cash",{unit:data.unit})}</h3>
          <p>{t("demand.cashHelp")}</p>
          <div className="liquidity-fields liquidity-budgets">
            {data.members.map(id => <label key={id}>{t("demand.balance")} · {name(id)}
              <input value={cash[id] ?? ""} placeholder="0" inputMode="decimal"
                aria-invalid={!!cash[id] && !numeric(cash[id]!)}
                onChange={e => {calc.reset();setCash({...cash,[id]:e.target.value});}}/>
            </label>)}
          </div>
          <button className="primary-button" disabled={!ready}>{t("demand.run")}</button>
        </fieldset>
      </form>}
    {calc.error && <p className="form-error" role="alert">{userErrorMessage(calc.error)}</p>}
    {calc.isPending && <p role="status">{t("common.loading")}</p>}
    {calc.data && <Results report={calc.data} lines={lines} name={name} amount={amount} find={find}/>}
  </div>;
}

function Results({report,lines,name,amount,find}:{
  report:DemandReport; lines:Draft[]; name:(id:string)=>string;
  amount:(n:string)=>string; find:(id:string)=>Route|undefined;
}) {
  const {t} = useTranslation();
  const {baseline,best,capacity_only:capacity,unit} = report;
  const rows = [["standard",baseline],["capacity",capacity],["protected",best]] as const;
  const money = (v:string) => amount(v)+" "+unit;
  return <section className="demand-results">
    <h3>{t("demand.compare")}</h3>
    <p role="status" className="liquidity-mode">{best.chosen.length
      ? t("demand.improved",{value:money(decimalSubtract(baseline.arrears,best.arrears)),n:best.chosen.length})
      : t("demand.keep")}</p>
    <div className="table-wrap"><table aria-label={t("demand.compare")}>
      <thead><tr>{["scenario","arrears","repaid","shifted","new","delays"].map(k =>
        <th key={k}>{t("demand."+k)}</th>)}</tr></thead>
      <tbody>{rows.map(([key,value]) => <tr key={key}>
        <th scope="row">{t("demand."+key)}</th>
        <td data-label={t("demand.arrears")}>{amount(value.arrears)}</td>
        <td data-label={t("demand.repaid")}>{amount(value.repaid)}</td>
        <td data-label={t("demand.shifted")}>{amount(value.shifted)}</td>
        <td data-label={t("demand.new")}>{value.new_debtors}</td>
        <td data-label={t("demand.delays")}>{value.delayed_payments}</td>
      </tr>)}</tbody>
    </table></div>
    <p>{t("demand.readTable",{unit})}</p>
    {Object.entries(capacity.impact).map(([member,impact]) =>
      <p key={member} className="demand-loss">{t("demand.impact",{
        member:name(member), extra:money(impact.extra_debt), late:impact.late,
      })}</p>)}
    {best.chosen.map(k => {
      const row = lines[Number(k)-1];
      const from = row && find(row.original);
      const to = row && find(row.alternative);
      if (!row || !from || !to) return <p key={k} role="alert">{t("demand.stale")}</p>;
      return <strong key={k}>{t("demand.order",{n:k})} · {row.quantity} {to.unit} · {from.product}
        {" · "}{name(from.seller_id)} → {name(to.seller_id)}</strong>;
    })}
    {Object.entries(best.lost).map(([member,loss]) =>
      <p key={member} className="demand-loss">{t("demand.loss",{member:name(member),loss:money(loss)})}</p>)}
    <ProductionResults report={report} name={name} amount={amount}/>
    <p>{t("demand.counts",{checked:report.checked,over:report.over_capacity,
      risky:report.unsafe,failed:report.failed_limits})}</p>
    <p>{t("demand.disclosure",{held:money(report.held),conditional:money(report.unconfirmed),
      time:formatLocalDateTime(report.as_of),expiry:formatLocalDateTime(report.valid_until)})}</p>
  </section>;
}
