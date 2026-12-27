import { useQuery } from "@tanstack/react-query";
import { RefreshCw } from "lucide-react";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import type { Cooperative, Principal } from "./api/admin";
import type { InventoryMember } from "./api/inventory";
import { getLiquidity, type RiskPolicy } from "./api/risk";
import { userErrorMessage } from "./shared/api-error";
import { decimalAdd, decimalIsPositive, decimalSubtract, formatDecimal } from "./shared/decimal";
import { formatLocalDateTime } from "./shared/date-time";

export function canSeeLiquidity(principal: Principal, coop?: string) {
  return !principal.must_change_password && principal.roles.some(grant =>
    (grant.role === "AUDITOR" && grant.cooperative_id === null)
    || (["COOPERATIVE_ADMIN", "RISK_ADMIN"].includes(grant.role)
      && grant.cooperative_id !== null && (!coop || grant.cooperative_id === coop)));
}

type Props = {
  principal: Principal;
  members: InventoryMember[];
  policies: RiskPolicy[];
  cooperatives: Cooperative[];
};

export function LiquidityPanel({ principal, policies, members, cooperatives }: Props) {
  const { t } = useTranslation();
  const [id, setId] = useState("");
  const choices = policies.filter(p => ["ACTIVE", "PROPOSED"].includes(p.status)
    && p.terms_payload?.trade_limits && canSeeLiquidity(principal, p.cooperative_id));
  const policy = choices.find(p => p.id === id) ?? choices[0];
  if (!policy) return <p className="state">{t("liquidity.noPolicy")}</p>;
  return <section className="panel liquidity-panel">
    <div className="panel-heading">
      <h2>{t("liquidity.title")}</h2>
      <label>{t("liquidity.scope")}
        <select value={policy.id} onChange={e => setId(e.target.value)}>
          {choices.map(p => <option key={p.id} value={p.id}>
            {cooperatives.find(c => c.id === p.cooperative_id)?.name ?? p.cooperative_id}
            {" · "}{p.denomination} · v{p.policy_version} · {t("liquidity." + p.status)}
          </option>)}
        </select>
      </label>
    </div>
    <Assessment key={policy.id} principal={principal} policy={policy}
      members={members.filter(m => m.cooperative_id === policy.cooperative_id)} />
  </section>;
}

function Assessment({ policy, principal, members }: Pick<Props, "principal" | "members"> & { policy: RiskPolicy }) {
  const { t, i18n } = useTranslation();
  const [settings, setSettings] = useState({ days: 14, weight: 2500, budget: "" });
  const [cash, setCash] = useState<Record<string, string>>({});
  const [changed, setChanged] = useState(false);
  const simulated = !policy.terms_payload.liquidity;
  const scenario = simulated ? settings : undefined;
  const query = useQuery({
    queryKey: ["risk", "liquidity", principal.user_id, policy.id, policy.version, scenario],
    queryFn: () => getLiquidity(policy.id, scenario),
    retry: false, gcTime: 0, refetchInterval: 60_000,
  });
  const data = query.data;
  const amount = (value: string) => formatDecimal(value, i18n.language, { maximumFractionDigits: 12 });
  // Available cash is a private, transient assumption. It never enters a
  // request, a query key, an approved budget or a persistent browser store.
  const gaps = new Map<string,string>();
  const invalid = new Set<string>();
  for (const row of data?.members ?? []) {
    const input = cash[row.member_id]?.trim().replace(",", ".");
    if (!input) continue;
    if (!/^[0-9]{1,26}(\.[0-9]{1,12})?$/.test(input) || (input.split(".")[1]?.length ?? 0) > (data?.scale ?? 0)) {
      invalid.add(row.member_id);
      continue;
    }
    const gap = decimalSubtract(row.stressed, input);
    gaps.set(row.member_id, decimalIsPositive(gap) ? gap : "0");
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const next = { days: Number(fields.get("days")), weight: Number(fields.get("weight")),
      budget: String(fields.get("budget") ?? "").replace(",", ".") };
    if (simulated && (next.days !== settings.days || next.weight !== settings.weight || next.budget !== settings.budget)) setSettings(next);
    else void query.refetch();
    setChanged(false);
  }
  return <div className="liquidity-review">
    <p className="liquidity-mode">{t(simulated ? "liquidity.simulation"
      : policy.status === "PROPOSED" ? "liquidity.proposal" : "liquidity.approved")}</p>
    <form onSubmit={submit} onChange={() => setChanged(true)}>
      {simulated && <>
        <label>{t("liquidity.days")}<input name="days" type="number" min={1} max={90} required defaultValue={14} /></label>
        <label>{t("liquidity.weight")}<input name="weight" type="number" min={1} max={10000} required defaultValue={2500} /></label>
        <label>{t("liquidity.trialBudget")}<input name="budget" inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" /></label>
      </>}
      <button type="submit" disabled={query.isFetching}><RefreshCw size={15} />{t("payments.run")}</button>
    </form>
    {changed ? <p role="status">{t("payments.changed")}</p>
      : query.isError ? <p role="alert" className="form-error">{userErrorMessage(query.error)}</p>
      : !data ? <p role="status">{t("common.loading")}</p>
      : <>
        <p>{t("liquidity.asOf", { time: formatLocalDateTime(data.as_of), days: data.horizon_days,
          weight: data.weight_bps, unit: data.unit })}
          {data.valid_until && " · " + t("liquidity.personal", { until: formatLocalDateTime(data.valid_until) })}</p>
        {data.valid_until && <p>{t("workout.policy", {bps:data.workout_bps ?? 0})} · {t("workout.explain")}</p>}
        <dl className="liquidity-stats">
          <div><dt>{t("liquidity.totalRequired")}</dt><dd>{amount(decimalAdd("0", ...data.members.map(r => r.required)))}</dd></div>
          <div><dt>{t("liquidity.totalExcess")}</dt><dd>{amount(decimalAdd("0", ...data.members.map(r => r.excess)))}</dd></div>
          <div><dt>{t("liquidity.overCount")}</dt><dd>{data.members.filter(r => decimalIsPositive(r.excess)).length}</dd></div>
          <div><dt>{t("liquidity.maxImpact")}</dt><dd>{amount(data.members[0]?.impact ?? "0")}</dd></div>
        </dl>
        <p>{t("liquidity.help")}</p>
        <section className="liquidity-cash">
          <h3>{t("liquidity.funding")}</h3>
          <p>{t("liquidity.enterCash")}</p>
          <strong role="status">{t("liquidity.covered", { filled: gaps.size, total: data.members.length,
            amount: amount(decimalAdd("0", ...gaps.values())), unit: data.unit })}</strong>
          {invalid.size > 0 && <p className="form-error" role="alert">{t("liquidity.precision", { scale: data.scale })}</p>}
          <button type="button" disabled={!Object.keys(cash).length} onClick={() => setCash({})}>{t("liquidity.clear")}</button>
        </section>
        <div className="table-wrap"><table className="risk-table liquidity-table">
          <thead><tr>{["member", "stressed", "cash", "gap", "gross", "required", "impact", "affected", "budget", "deduction",
            "ceiling", "available", "excess", "status"].map(k => <th key={k}>{t("liquidity." + k)}</th>)}</tr></thead>
          <tbody>{data.members.map(line => {
            const member = members.find(m => m.member_id === line.member_id);
            return <tr key={line.member_id}>
              <td><strong>{member?.display_name ?? line.member_id}</strong><small>{member?.member_number}</small></td>
              <td>{amount(line.stressed)}<small>{t("liquidity.opening", { amount: amount(line.opening) })}</small></td>
              <td><input inputMode="decimal" autoComplete="off" aria-invalid={invalid.has(line.member_id)}
                aria-label={t("liquidity.cashFor", { name: member?.display_name ?? line.member_id })}
                value={cash[line.member_id] ?? ""} maxLength={39}
                onChange={e => setCash({ ...cash, [line.member_id]: e.target.value })} /></td>
              <td className={decimalIsPositive(gaps.get(line.member_id) ?? "0") ? "liquidity-alert" : ""}>
                {gaps.has(line.member_id) ? amount(gaps.get(line.member_id)!) : "—"}</td>
              <td>{amount(line.gross)}<small>{t("liquidity.due", { amount: amount(line.due) })}</small></td>
              <td>{amount(line.required)}</td>
              <td>{amount(line.impact)}</td><td>{line.affected}</td>
              <td>{line.budget === null ? "—" : amount(line.budget)}</td><td>{amount(line.deduction)}</td>
              <td><strong>{amount(line.ceiling)}</strong></td><td>{amount(line.available)}</td>
              <td className={decimalIsPositive(line.excess) ? "liquidity-alert" : ""}>{amount(line.excess)}</td>
              <td>{t("liquidity." + line.reason)}
                {decimalIsPositive(line.delayed) && <small>{t("payments.delayed")} · {amount(line.delayed)}</small>}
              </td>
            </tr>;
          })}</tbody>
        </table></div>
        <p>{t("liquidity.held", { held: amount(data.held), conditional: amount(data.unconfirmed) })}</p>
        <p>{t("liquidity.note")}</p>
      </>}
  </div>;
}
