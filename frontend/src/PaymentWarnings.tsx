import { useQuery } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { AlertTriangle, RefreshCw } from "lucide-react";
import type { Cooperative, Principal } from "./api/admin";
import { reviewPaymentDependencies, type ClearingPolicy, type PaymentScenario } from "./api/clearing";
import type { UnitOfMeasure } from "./api/inventory";
import { userErrorMessage } from "./shared/api-error";
import { formatLocalDateTime } from "./shared/date-time";
import { decimalIsPositive, formatDecimal } from "./shared/decimal";
import "./i18n";

export function canReviewPayments(principal: Principal, coop?: string) {
  return !principal.must_change_password && principal.roles.some((grant) =>
    (grant.role === "AUDITOR" && grant.cooperative_id === null)
    || (["RISK_ADMIN", "CLEARING_CONTROLLER", "COOPERATIVE_ADMIN"].includes(grant.role)
        && grant.cooperative_id !== null && (!coop || grant.cooperative_id === coop)));
}

type Props = {
  principal: Principal;
  policies: ClearingPolicy[];
  units: UnitOfMeasure[];
  cooperatives: Cooperative[];
  memberName: (id: string) => string;
};

export function PaymentWarnings(props: Props) {
  const { t } = useTranslation();
  const [id, setId] = useState("");
  const policy = props.policies.find((p) => p.id === id) ?? props.policies[0];
  if (!policy) return <p className="state">{t("payments.noPolicy")}</p>;

  return <section className="panel payment-warnings">
    <div className="panel-heading">
      <h2>{t("payments.title")}</h2>
      <label>{t("payments.scope")}
        <select value={policy.id} onChange={e => setId(e.target.value)}>
          {props.policies.map(p => <option key={p.id} value={p.id}>
            {props.cooperatives.find(c => c.id === p.cooperative_id)?.name ?? p.cooperative_id}
            {" · "}{props.units.find(u => u.id === p.valuation_unit_id)?.code ?? p.valuation_unit_id}
            {" · v"}{p.policy_version}
          </option>)}
        </select>
      </label>
    </div>
    <Review key={policy.id} policy={policy} principal={props.principal} memberName={props.memberName} />
  </section>;
}

function Review({ policy, principal, memberName }: Pick<Props, "principal" | "memberName"> & { policy: ClearingPolicy }) {
  const { t, i18n } = useTranslation();
  const [scenario, setScenario] = useState<PaymentScenario>({
    horizon_days: 14, buffer: "0", stop_largest: false, stop_member: null,
  });
  const [edited, setEdited] = useState(false);
  const result = useQuery({
    queryKey: ["clearing", "payment-review", principal.user_id, policy.id, policy.version, scenario],
    queryFn: () => reviewPaymentDependencies(policy.id, scenario),
    gcTime: 0, retry: false, refetchInterval: 60_000,
  });
  const data = result.isError ? undefined : result.data;
  const report = data?.report;
  const number = (value: string) => formatDecimal(value, i18n.language, { maximumFractionDigits: 12 });
  const [payers, setPayers] = useState<string[]>([]);
  const options = report ? report.members.filter(row => decimalIsPositive(row.due)).map(row => row.member_id) : payers;

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const stop = String(form.get("stop"));
    const next: PaymentScenario = {
      horizon_days: Number(form.get("days")), buffer: String(form.get("buffer")).replace(",", "."),
      stop_largest: stop === "largest", stop_member: stop === "largest" || !stop ? null : stop,
    };
    setPayers(options);
    setEdited(false);
    if (JSON.stringify(next) === JSON.stringify(scenario)) void result.refetch();
    else setScenario(next);
  }

  return <div className="payment-review">
    <p>{t("payments.explain")}</p>
    <form onSubmit={submit} onChange={() => setEdited(true)}>
      <label>{t("payments.horizon")}<input type="number" name="days" required min={0} max={90} defaultValue="14" /></label>
      <label>{t("payments.buffer")}<input name="buffer" required inputMode="decimal" defaultValue="0" pattern="[0-9]+([.,][0-9]+)?" /></label>
      <label>{t("payments.shock")}<select name="stop" defaultValue="">
        <option value="">{t("payments.lateOnly")}</option>
        <option value="largest">{t("payments.stopLargest")}</option>
        {options.map(id => <option key={id} value={id}>{memberName(id)}</option>)}
      </select></label>
      <button type="submit" disabled={result.isFetching}><RefreshCw size={15} />{t("payments.run")}</button>
    </form>
    {edited ? <p role="status">{t("payments.changed")}</p>
      : result.isError ? <p role="alert" className="form-error">{userErrorMessage(result.error)}</p>
      : !data || !report ? <p role="status">{t("common.loading")}</p>
      : <>
        <p className="payment-cutoff">{t("payments.cutoff", { time: formatLocalDateTime(data.as_of), through: data.through, unit: data.unit })}
          {report.stopped_member_id ? " · " + t("payments.stopped", { member: memberName(report.stopped_member_id) }) : null}</p>
        <dl className="payment-totals">
          <div><dt>{t("payments.due")}</dt><dd>{number(report.due)}</dd></div>
          <div><dt>{t("payments.delayed")}</dt><dd>{number(report.delayed)}</dd></div>
          <div><dt>{t("payments.direct")}</dt><dd>{number(report.direct)}</dd></div>
          <div><dt>{t("payments.secondary")}</dt><dd>{number(report.secondary)}</dd></div>
        </dl>
        <div className={report.affected ? "payment-signal attention" : "payment-signal"} role="status">
          {report.affected ? <><AlertTriangle size={18} />{t("payments.warning", { total: report.affected, date: report.members[0]?.first_shortfall })}</> : t("payments.none")}
        </div>
        {decimalIsPositive(report.indivisible) && <p>{t("payments.indivisible", { amount: number(report.indivisible) })}</p>}
        <p>{t("payments.excluded", { held: number(data.held), conditional: number(data.unconfirmed) })}</p>
        {report.members.length > 0 && <div className="table-wrap"><table className="payment-table">
          <thead><tr>{["member", "due", "opening", "direct", "missed", "source", "secondary", "first"].map((key) =>
            <th key={key}>{t("payments." + key)}</th>)}</tr></thead>
          <tbody>{report.members.map((row) => <tr key={row.member_id}>
            <td>{memberName(row.member_id)}</td><td>{number(row.due)}</td>
            <td>{number(row.opening_required)}</td><td>{number(row.direct)}</td>
            <td>{number(row.missing_receipts)}</td>
            <td>{row.largest_missing_from ? memberName(row.largest_missing_from) + " · " + number(row.largest_missing) : "—"}</td>
            <td>{number(row.secondary)}
              {decimalIsPositive(row.indivisible) && <div>{t("payments.fullOnly", { amount: number(row.indivisible) })}</div>}
            </td><td>{row.first_shortfall ?? "—"}</td>
          </tr>)}</tbody>
        </table></div>}
        <p>{t("payments.note")}</p>
      </>}
  </div>;
}
