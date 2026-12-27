import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { Cooperative, Principal } from "./api/admin";
import { downloadEvidence, uploadEvidence, type InventoryMember } from "./api/inventory";
import {
  decideReserve, getReserve, proposeReserve, type ReserveProposal,
  type ReserveReport, type ReserveScenario, type RiskPolicy,
} from "./api/risk";
import { DebtSummary, DistressResults } from "./DistressResults";
import { PayoutLimits, ReserveForecast, SequenceResults } from "./ReserveForecast";
import { canSeeLiquidity } from "./LiquidityPanel";
import { userErrorMessage } from "./shared/api-error";
import { decimalIsPositive, decimalSubtract, formatDecimal } from "./shared/decimal";
import { formatLocalDateTime } from "./shared/date-time";

type Props = {
  principal: Principal;
  members: InventoryMember[];
  policies: RiskPolicy[];
  cooperatives: Cooperative[];
};
type Entry = ReserveReport["entries"][number];
type Request = Omit<ReserveProposal, "evidence_id"> | { entry: Entry; approve: boolean };
type Controls<T = Request> = {
  send: (request: T, file: File) => Promise<void>;
  busy: boolean;
};

export function ProofForm<T = Request>({ children, build, controls, label }: {
  children?: ReactNode;
  build: (data: FormData) => T;
  controls: Controls<T>;
  label: string;
}) {
  const { t } = useTranslation();
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const file = (form.elements.namedItem("proof") as HTMLInputElement).files?.[0];
    if (!file || controls.busy) return;
    setError("");
    try {
      await controls.send(build(new FormData(form)), file);
      form.reset();
    } catch (cause) {
      setError(userErrorMessage(cause));
    }
  }
  return <form onSubmit={submit} aria-label={label}>
    {children}
    <label>{t("reserve.proof")}
      <input type="file" name="proof" accept=".pdf,.png,.jpg,.jpeg,.webp,.txt" required />
    </label>
    <button className="primary-button" type="submit" disabled={controls.busy}>{label}</button>
    {error && <p role="alert" className="form-error">{error}</p>}
  </form>;
}

export function Proof({ id, label }: { id: string; label: string }) {
  const download = useMutation({ mutationFn: async () => {
    const blob = await downloadEvidence(id);
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    const extensions: Record<string,string> = {
      "application/pdf": ".pdf", "text/plain": ".txt", "image/jpeg": ".jpg",
      "image/png": ".png", "image/webp": ".webp",
    };
    link.download = id + (extensions[blob.type.split(";")[0] ?? ""] ?? "");
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }});
  return <>
    <button className="secondary-button" type="button" disabled={download.isPending} onClick={() => download.mutate()}>{label}</button>
    {download.isError && <span role="alert">{userErrorMessage(download.error)}</span>}
  </>;
}

export function ReservePanel({ principal, members, policies, cooperatives }: Props) {
  const { t } = useTranslation();
  const [selected, setSelected] = useState("");
  const choices = policies.filter(p => p.status === "ACTIVE" && canSeeLiquidity(principal, p.cooperative_id));
  const policy = choices.find(p => p.id === selected) ?? choices[0];
  if (!policy) return <p className="state">{t("reserve.noPolicy")}</p>;
  return <section className="panel liquidity-panel reserve-panel">
    <div className="panel-heading">
      <h2>{t("reserve.title")}</h2>
      <label>{t("liquidity.scope")}
        <select value={policy.id} onChange={e => setSelected(e.target.value)}>
          {choices.map(p => <option key={p.id} value={p.id}>
            {cooperatives.find(c => c.id === p.cooperative_id)?.name ?? p.cooperative_id}
            {" · "}{p.denomination} · v{p.policy_version}
          </option>)}
        </select>
      </label>
    </div>
    <Statement principal={principal} key={policy.id} policy={policy}
      members={members.filter(m => m.cooperative_id === policy.cooperative_id)} />
  </section>;
}

const money = (form: FormData, name: string) => String(form.get(name)).trim().replace(",", ".");
const input = { inputMode: "decimal" as const, pattern: "[0-9]+([.,][0-9]+)?", maxLength: 39, required: true };
const ruleFields = ["target", "protected_floor", "member_cap", "group_cap"] as const;

const ceilings = ["target_ceiling", "member_ceiling", "group_ceiling"] as const;
function RuleFields({ rules }: Pick<ReserveReport, "rules">) {
  const { t } = useTranslation();
  const [enabled, setEnabled] = useState(Boolean(rules?.adaptive));
  return <>
    {ruleFields.map(k => <label key={k}>{t(enabled ? "recovery.base_" + k : "reserve." + k)}
      <input {...input} name={k} defaultValue={rules?.[k]} />
    </label>)}
    <label>{t("liquidity.days")}<input type="number" name="days" min={1} max={90} required defaultValue={rules?.horizon_days} /></label>
    <fieldset className="reserve-rule-options">
      <label className="reserve-check">
        <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
        {t("recovery.enable")}
      </label>
      {enabled && <>
        <p>{t("recovery.rulesHelp")}</p>
        <div className="liquidity-fields">
          <label>{t("recovery.future_waves")}<input required name="future_waves" type="number"
            min={1} max={12} defaultValue={rules?.adaptive?.future_waves} /></label>
          {ceilings.map(k => <label key={k}>{t("recovery." + k)}
            <input {...input} name={k} defaultValue={rules?.adaptive?.[k]} />
          </label>)}
        </div>
      </>}
      {!enabled && rules?.adaptive && <p className="reserve-shortfall">{t("recovery.disable")}</p>}
    </fieldset>
  </>;
}

function Statement({ principal, members, policy }: Pick<Props, "principal" | "members"> & { policy: RiskPolicy }) {
  const { t, i18n } = useTranslation();
  const [stops, setStops] = useState<string[]>([]);
  const [selection, setSelection] = useState<string[]>([]);
  const [count, setCount] = useState("1");
  const [refill, setRefill] = useState("0");
  const [series, setSeries] = useState<ReserveScenario>();
  const [carry, setCarry] = useState(false);
  const [freeze, setFreeze] = useState(2);
  const [relapse, setRelapse] = useState(4);
  const [pause, setPause] = useState(false);
  const [installments, setInstallments] = useState(0);
  const [credit, setCredit] = useState(10000);
  const [demand, setDemand] = useState(false);
  function resetWorkout() {
    setPause(false);
    setInstallments(0);
    setCredit(10000);
    setDemand(false);
  }
  const [cashless, setCashless] = useState(false);
  const client = useQueryClient();
  const key = ["risk", "reserve", principal.user_id, policy.id];
  const query = useQuery({
    queryKey: [...key, stops, series], queryFn: () => series
      ? getReserve(policy.id, stops, series) : getReserve(policy.id, stops),
    retry: false, gcTime: 0, refetchInterval: 60_000,
  });
  const simulated = stops.length > 0;
  const write = useMutation({
    mutationFn: async ({ request, file }: { request: Request; file: File }) => {
      const evidence_id = await uploadEvidence(policy.cooperative_id, file, "RISK_RESERVE");
      if ("entry" in request) {
        await decideReserve(policy.id, request.entry.id, {
          evidence_id, proposal_hash: request.entry.proposal_hash, approve: request.approve,
        });
      } else {
        await proposeReserve(policy.id, { ...request, evidence_id });
      }
    },
    onSuccess: () => client.invalidateQueries({ queryKey: key }),
  });
  const controls: Controls = {
    send: (request, file) => write.mutateAsync({ request, file }),
    busy: simulated || write.isPending || query.isFetching,
  };
  const scoped = (role: string) => !simulated && principal.member_id && principal.roles.some(
    g => g.role === role && g.cooperative_id === policy.cooperative_id);
  const propose = scoped("COOPERATIVE_ADMIN");
  const review = scoped("RISK_ADMIN");
  const amount = (n: string) => formatDecimal(n, i18n.language, { maximumFractionDigits: 12 });
  const name = (id: string) => {
    const m = members.find(x => x.member_id === id);
    return m ? m.display_name + " · " + m.member_number : id;
  };
  function reset() {
    setSelection([]);
    setStops([]);
    setSeries(undefined);
    setCarry(false);
    setCashless(false);
    resetWorkout();
    setFreeze(2);
    setRelapse(4);
    setCount("1");
    setRefill("0");
    write.reset();
  }
  const data = query.data;
  if (query.isError) return <div className="liquidity-review">
    <p className="form-error" role="alert">{userErrorMessage(query.error)}</p>
    <button className="secondary-button" type="button" onClick={() => simulated ? reset() : void query.refetch()}>
      {t(simulated ? "reserve.back" : "payments.run")}</button>
  </div>;
  if (!data) return <p role="status">{t("common.loading")}</p>;
  const { rules, trial } = data;
  const value = refill.trim().replace(",", ".");
  const waves = Number(count);
  function changeLength(n: number, duration = freeze) {
    setCount(String(n));
    setFreeze(Math.min(n, duration));
    if (relapse > n || relapse < duration + 2) setRelapse(0);
  }
  const invalid = !!rules && (Number(count) > 1 && (!/^[0-9]{1,26}(\.[0-9]{1,12})?$/.test(value)
    || (value.split(".")[1]?.length ?? 0) > data.scale));
  function simulate() {
    write.reset();
    setSeries(rules && waves > 1 ? {
      waves, refill:value, ...(carry ? {freeze, relapse, pause_credit:pause, cashless,
        ...(installments ? {workout_periods:installments} : {}),
        ...(!pause && credit < 10000 ? {credit_bps:credit} : {}),
        ...(demand ? {counter_demand:true} : {}),
      } : {}),
    } : undefined);
    setStops([...selection].sort());
  }
  const changed = simulated && ([...selection].sort().join() !== stops.join()
    || (series?.waves ?? 1) !== waves || (series && value !== series.refill)
    || !!series?.freeze !== carry || (carry &&
      (freeze !== series?.freeze || relapse !== series.relapse ||
        installments !== (series.workout_periods ?? 0) || demand !== !!series.counter_demand ||
        (!pause && credit !== (series.credit_bps ?? 10000)) ||
        pause !== series.pause_credit || cashless !== series.cashless)));
  const ruleSummary = (r: NonNullable<typeof rules>) => <p>
    {ruleFields.map(k => t(r.adaptive ? "recovery.base_" + k : "reserve." + k) + " " + amount(r[k])).join(" · ")} · {t("reserve.days", {days:r.horizon_days})}
    {r.adaptive && <><br />{t("recovery.future_waves")} {r.adaptive.future_waves} · {" "}
      {ceilings.map(k => t("recovery." + k) + " " + amount(r.adaptive![k])).join(" · ")}</>}
  </p>;
  const reference = <label>{t("reserve.ref")}<input name="reference" autoComplete="off" minLength={3} maxLength={160} required /></label>;
  const pending = data.entries.filter(e => e.status === "PENDING");
  const renderEntry = (entry: Entry) => {
    const { terms } = entry;
    const outdated = terms.operation === "ALLOCATE" && terms.snapshot_hash !== data.snapshot_hash;
    return <article className="liquidity-cash" key={entry.id}>
      <h3>{t("reserve." + terms.operation)} · {t("reserve." + entry.status)}
        {terms.member_id && " · " + name(terms.member_id)}
        {terms.operation !== "RULES" && " · " + amount(terms.amount) + " " + data.unit}</h3>
      <p>{formatLocalDateTime(entry.proposed_at)} · {name(entry.proposer_id)}
        {entry.reviewer_id && " → " + name(entry.reviewer_id)}</p>
      {terms.rules && ruleSummary(terms.rules)}
      {terms.funding_target && <p>{t("recovery.effective_target")} · {amount(terms.funding_target)}</p>}
      {terms.adjustment && <PayoutLimits limits={terms.adjustment} />}
      {terms.grants?.map(g => <p key={g.member_id}>{name(g.member_id)} · {amount(g.amount)}
        {" · "}{Object.entries(g.sources).map(([id, n]) => id + " (" + amount(n) + ")").join(", ")}</p>)}
      <details><summary>{t("reserve.details")}</summary>
        <p>{entry.id} · {entry.proposal_hash}</p>
        {terms.allocation_id && <p>{t("reserve.ALLOCATE")} · {terms.allocation_id}</p>}
        {terms.reference_hash && <p>{t("reserve.refHash")} · {terms.reference_hash}</p>}
      </details>
      <div className="reserve-actions">
        <Proof id={entry.evidence_id} label={t("reserve.basis")} />
        {entry.decision_evidence_id && <Proof id={entry.decision_evidence_id} label={t("reserve.reviewDoc")} />}
      </div>
      {entry.status === "PENDING" && review && entry.proposer_id !== principal.member_id &&
        <ProofForm<Request> controls={controls} label={t("reserve.decide")} build={f => ({ entry, approve: f.get("decision") === "approve" })}>
          {outdated && <p className="form-error">{t("reserve.stale")}</p>}
          <label>{t("reserve.decision")}
            <select name="decision" required defaultValue="">
              <option value="">—</option>
              {!outdated && <option value="approve">{t("reserve.approve")}</option>}
              <option value="reject">{t("reserve.reject")}</option>
            </select>
          </label>
        </ProofForm>}
    </article>;
  };
  return <div className="liquidity-review">
    <p>{t("reserve.asOf", {time:formatLocalDateTime(data.as_of), days:data.horizon_days, unit:data.unit})}</p>
    <dl className="liquidity-stats">{(["contributed","paid","balance","held","available","missing"] as const).map(k =>
      <div key={k}><dt>{t("reserve." + k)}</dt><dd>{k === "missing" && !rules ? "—" : amount(data[k])}</dd></div>)}</dl>
    {rules ? ruleSummary(rules) : <p className="liquidity-mode">{t("reserve.noRules")}</p>}
    <ReserveForecast data={data} name={name} />
    {data.arrears && <DebtSummary debt={data.arrears} name={name} days={data.horizon_days} unit={data.unit} />}
    <section className="liquidity-cash">
      <h3>{t("reserve.stress")}</h3>
      <p>{t("reserve.stressHelp")}</p>
      <details><summary>{t("reserve.select", { total:selection.length })}</summary>
        <div className="liquidity-fields liquidity-budgets">
          {data.members.map(id => <label className="reserve-check" key={id}>
            <input type="checkbox" checked={selection.includes(id)}
              onChange={e => setSelection(e.target.checked ? [...selection,id] : selection.filter(x => x !== id))} />
            {name(id)}</label>)}
        </div>
      </details>
      {rules && <>
      <label className="reserve-check">
        <input type="checkbox" checked={carry} onChange={e => {
          setCarry(e.target.checked);
          setCashless(false);
          setCount(e.target.checked ? "5" : "1");
          setFreeze(2);
          setRelapse(4);
          resetWorkout();
        }} />
        {t("distress.carry")}
      </label>
      {carry && <p>{t("distress.how", {days:data.horizon_days+1})}</p>}
      <div className="liquidity-fields">
        <label>{t(carry ? "distress.count" : "recovery.count")}<select value={count} onChange={e => changeLength(Number(e.target.value))}>
          {Array.from({length:12}, (_,i) => i+1).filter(n => n>1 || !carry).map(n => <option key={n} value={n}>{n}</option>)}
        </select></label>
        {carry && <>
          <label>{t("distress.freeze")}<select value={freeze} onChange={e => changeLength(waves, Number(e.target.value))}>
            {Array.from({length:waves}, (_,i) => <option key={i} value={i+1}>{i+1}</option>)}
          </select></label>
          <label>{t("distress.relapse")}<select value={relapse} onChange={e => setRelapse(Number(e.target.value))}>
            <option value={0}>{t("distress.none")}</option>
            {Array.from({length:Math.max(0,waves-freeze-1)}, (_,i) =>
              <option key={i} value={i+freeze+2}>{t("distress.at", {period:i+freeze+2})}</option>)}
          </select></label>
        </>}
        {Number(count)>1 && <label>{t("recovery.refill")}
          <input inputMode="decimal" value={refill} aria-invalid={invalid} maxLength={39}
            onChange={e => setRefill(e.target.value)} /></label>}
      </div>
      {carry && <label className="reserve-check">
        <input type="checkbox" checked={cashless} onChange={e => setCashless(e.target.checked)} />
        {t("distress.cashless")}
      </label>}
      {carry && <label className="reserve-check">
        <input type="checkbox" checked={pause} onChange={e => setPause(e.target.checked)} />
        {t("distress.pause")}
      </label>}
      {carry && <fieldset className="liquidity-draft">
        <legend>{t("workout.experiment")}</legend>
        <div className="liquidity-fields">
          <label>{t("workout.length")}<select value={installments} onChange={e => setInstallments(Number(e.target.value))}>
            <option value={0}>{t("workout.off")}</option>
            {Array.from({length:11},(_,i) => <option key={i} value={i+2}>{i+2}</option>)}
          </select></label>
          <label>{t("workout.fraction")}<select value={pause ? 0 : credit} disabled={pause} onChange={e => setCredit(Number(e.target.value))}>
            {pause && <option value={0}>0%</option>}
            {[100,75,50,25,10].map(n => <option key={n} value={n*100}>{n}%</option>)}
          </select></label>
        </div>
        <label className="reserve-check">
          <input type="checkbox" checked={demand} onChange={e => setDemand(e.target.checked)} />
          {t("workout.demand")}
        </label>
        <p>{t("workout.hypothesis")}</p>
        {installments >= waves && <p className="reserve-shortfall">{t("workout.horizon")}</p>}
      </fieldset>}
      </>}
      {invalid && <p role="alert" className="form-error">{t("liquidity.precision",{scale:data.scale})}</p>}
      <div className="reserve-actions">
        <button className="primary-button" type="button" disabled={!selection.length || selection.length > 200 || write.isPending || invalid}
          onClick={simulate}>{t("reserve.simulate")}</button>
        {(selection.length > 0 || simulated) && <button className="secondary-button" type="button" onClick={reset}>{t("reserve.back")}</button>}
        <button className="secondary-button" type="button" onClick={() => void query.refetch()} disabled={query.isFetching || !!changed}>
          <RefreshCw size={15}/>{t("payments.run")}</button>
      </div>
      {changed && <p role="status" className="reserve-shortfall">{t("recovery.changed")}</p>}
      <p className="liquidity-mode">{simulated
        ? t("reserve.simulated", {members:trial.stopped.map(name).join(", ")})
        : t("reserve.actual")}</p>
      {data.distress && rules ? <DistressResults data={data.distress} unit={data.unit}
        floor={rules.protected_floor} name={name} days={data.horizon_days} relapse={series?.relapse ?? 0}
        pause={!!series?.pause_credit || series?.credit_bps !== undefined} /> : <>
      {data.sequence && rules && <><SequenceResults sequence={data.sequence} unit={data.unit} floor={rules.protected_floor} />
        <h3>{t("recovery.first")}</h3></>}
      {data.adjustment && <PayoutLimits limits={data.adjustment} />}
      <dl className="liquidity-stats">{(["direct","secondary_unfunded","secondary_paid","secondary_before","secondary_after","need","allocated"] as const).map(k =>
        <div key={k}><dt>{t("reserve." + k)}</dt><dd>{amount(trial[k])}</dd></div>)}
        <div><dt>{t("reserve.uncovered")}</dt><dd>{amount(decimalSubtract(trial.need,trial.allocated))}</dd></div>
      </dl>
      {decimalIsPositive(decimalSubtract(trial.need,trial.allocated)) && <p className="reserve-shortfall">
        {t("reserve.breakdown",{excluded:amount(trial.excluded_need),caps:amount(trial.cap_shortfall),
          budget:amount(trial.budget_shortfall),unit:data.unit})}
      </p>}
      <p>{t("reserve.affected",{before:trial.affected_before,after:trial.affected_after,held:amount(data.disputed_or_pending),unconfirmed:amount(data.unconfirmed)})}</p>
      {trial.grants.length > 0 && <div className="table-wrap"><table className="risk-table">
        <thead><tr>{["member","group","gap","covered","allocated","reason"].map(k => <th key={k}>{t("reserve."+k)}</th>)}</tr></thead>
        <tbody>{trial.grants.map(g => <tr key={g.member_id}>
          <td>{name(g.member_id)}</td><td>{name(g.group_id)}</td>
          <td>{amount(g.gap)}</td><td>{amount(g.covered)}</td><td>{amount(g.amount)}</td><td>{t("reserve." + g.reason)}</td>
        </tr>)}</tbody>
      </table></div>}
      {!simulated && !data.snapshot_hash && decimalIsPositive(trial.allocated) && <p className="form-error">{t("reserve.ineffective")}</p>}
      {propose && data.snapshot_hash && <ProofForm<Request> key={data.snapshot_hash} controls={controls}
        label={t("reserve.allocate")} build={() => ({operation:"ALLOCATE",snapshot_hash:data.snapshot_hash})} />}
      </>}
    </section>
    {!simulated && <>
      <p>{t("reserve.help")}</p>
      {write.isSuccess && <p role="status" className="liquidity-mode">{t("reserve.saved")}</p>}
      {pending.length > 0 && <><h3>{t("reserve.waiting")}</h3>{pending.map(renderEntry)}</>}
      {data.holds.map(h => <section key={h.allocation_id+h.member_id} className="liquidity-cash">
        <h3>{t("reserve.held")} · {name(h.member_id)} · {amount(h.amount)} {data.unit}</h3>
        <small>{h.allocation_id}</small>
        {propose && !pending.some(e => e.terms.allocation_id === h.allocation_id && e.terms.member_id === h.member_id) &&
          (["PAY","RELEASE"] as const).map(operation => <details key={operation}>
            <summary>{t("reserve." + operation)}</summary>
            <ProofForm<Request> label={t("reserve.submit" + operation)} controls={controls} build={f => ({
              operation, allocation_id:h.allocation_id, member_id:h.member_id,
              ...(operation === "PAY" ? {reference:String(f.get("reference"))} : {}),
            })}>{operation === "PAY" && reference}</ProofForm>
          </details>)}
      </section>)}
      {rules && <section className="liquidity-cash">
        <h3>{t("reserve.funding")}</h3>
        <p>{t("reserve.topup")}</p>
        <details><summary>{t("reserve.list")}</summary>
          <div className="table-wrap liquidity-budgets"><table>
            <thead><tr><th>{t("reserve.member")}</th><th>{t("reserve.contributed")}</th><th>{t("reserve.suggested")}</th></tr></thead>
            <tbody>{data.members.map(id => <tr key={id}><td>{name(id)}</td><td>{amount(data.contributions[id] ?? "0")}</td>
              <td>{amount(data.suggested[id] ?? "0")}</td></tr>)}</tbody>
          </table></div>
        </details>
        {propose && decimalIsPositive(data.missing) && <ProofForm<Request> controls={controls} label={t("reserve.submitFUND")}
          build={f => ({ operation:"FUND", member_id:String(f.get("member")), amount:money(f,"amount"), reference:String(f.get("reference")) })}>
          <label>{t("reserve.contributor")}<select name="member" defaultValue="" required>
            <option value="">—</option>
            {data.members.filter(id => id !== principal.member_id).map(id => <option key={id} value={id}>{name(id)}</option>)}
          </select></label>
          <label>{t("reserve.amount")}<input {...input} name="amount" /></label>
          {reference}
        </ProofForm>}
      </section>}
      {propose && <details className="liquidity-cash"><summary>{t("reserve.RULES")}</summary>
        <p>{t("reserve.rulesHelp")}</p>
        <ProofForm<Request> key={JSON.stringify(rules)} controls={controls} label={t("reserve.submitRULES")} build={f => ({operation:"RULES", rules:{
          target:money(f,"target"), protected_floor:money(f,"protected_floor"), member_cap:money(f,"member_cap"),
          group_cap:money(f,"group_cap"), horizon_days:Number(f.get("days")),
          ...(f.has("future_waves") ? {adaptive: {
            future_waves:Number(f.get("future_waves")),target_ceiling:money(f,"target_ceiling"),
            member_ceiling:money(f,"member_ceiling"),group_ceiling:money(f,"group_ceiling"),
          }} : {}),
        }})}>
          <RuleFields rules={rules} />
        </ProofForm>
      </details>}
      {data.entries.length > pending.length && <details><summary>{t("reserve.history")}</summary>
        {data.entries.filter(e => e.status !== "PENDING").map(renderEntry)}
      </details>}
    </>}
  </div>;
}
