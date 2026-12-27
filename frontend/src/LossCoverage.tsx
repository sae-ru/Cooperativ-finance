import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";

import {
  type CoverageBook,
  type CoveragePlan,
  type LiabilityCase,
  type LossStressRequest,
  type RiskPolicy,
  stressLoss,
} from "./api/risk";
import { userErrorMessage } from "./shared/api-error";
import { formatDecimal } from "./shared/decimal";

const example = {
  loss: "120", returned: "20", role: "90", role_loss: "60",
  debtor: "30", first: "50", second: "30",
};

function Comparison({ plan, unit }: {plan: CoveragePlan; unit: string}) {
  const { t, i18n } = useTranslation();
  const fmt = (amount: string) => formatDecimal(amount, i18n.language);
  return (
    <div className="coverage-results" aria-live="polite">
      <strong>{t("coverage.net")} · {fmt(plan.net)} {unit}</strong>
      {plan.waiting ? <p>{t("coverage.wait")}</p> : (
        <div className="coverage-scroll">
          <table>
            <thead><tr>
              {["order", "ROLE", "DEBTOR", "SURETY", "gap"].map(key =>
                <th key={key}>{t("coverage." + key)}</th>)}
            </tr></thead>
            <tbody>
              {plan.scenarios.map(row =>
                <tr key={row.order}>
                  <th scope="row">{t("coverage." + row.order)}</th>
                  <td data-title={t("coverage.ROLE")}>{fmt(row.role)}</td>
                  <td data-title={t("coverage.DEBTOR")}>{fmt(row.debtor)}</td>
                  <td data-title={t("coverage.SURETY")}>{fmt(row.surety)}</td>
                  <td data-title={t("coverage.gap")}><strong>{fmt(row.uncovered)}</strong></td>
                </tr>)}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function LossStress({ policies }: {policies: RiskPolicy[]}) {
  const { t, i18n } = useTranslation();
  const active = policies.filter(p => p.status === "ACTIVE");
  const [policyId, setPolicyId] = useState("");
  const policy = active.find(p => p.id === policyId) ?? active[0];
  const [fields, setFields] = useState(example);
  const [fault, setFault] = useState<LossStressRequest["fault"]>("NEGLIGENCE");
  const [appeal, setAppeal] = useState(false);
  const trial = useMutation({
    mutationFn: ({id, draft}: {id: string; draft: LossStressRequest}) => stressLoss(id, draft),
  });
  if (!policy) return null;
  return (
    <details className="panel loss-stress">
      <summary>{t("coverage.title")}</summary>
      <p>{t("coverage.intro")}</p>
      <form className="risk-form" onChange={() => trial.reset()} onSubmit={event => {
        event.preventDefault();
        const {first, second, ...amounts} = fields;
        trial.mutate({id: policy.id, draft: {
          ...amounts, fault, appeal_pending: appeal, scale: 2, sureties: [first, second],
        }});
      }}>
        <label>{t("coverage.policy")}
          <select value={policy.id} onChange={e => setPolicyId(e.target.value)}>
            {active.map(p =>
              <option value={p.id} key={p.id}>{p.denomination} · v{p.policy_version}</option>)}
          </select>
        </label>
        {(Object.keys(example) as Array<keyof typeof example>).map(key => (
          <label key={key}>{t("coverage." + key)}
            <input required inputMode="decimal" pattern="[0-9]+([.][0-9]{1,2})?"
              value={fields[key]} onChange={e =>
                setFields({...fields, [key]: e.target.value.replace(",", ".")})} />
          </label>
        ))}
        <label>{t("coverage.fault")}
          <select value={fault} onChange={e => setFault(e.target.value as typeof fault)}>
            {["NEGLIGENCE", "GOOD_FAITH_ERROR", "FORCE_MAJEURE"].map(key =>
              <option value={key} key={key}>{t("coverage.fault." + key)}</option>)}
          </select>
        </label>
        <label className="coverage-appeal">
          <input type="checkbox" checked={appeal} onChange={e => setAppeal(e.target.checked)} />
          {t("coverage.appeal")}
        </label>
        <button className="primary-button" disabled={trial.isPending}>{t("coverage.action")}</button>
      </form>
      {trial.isError && <p role="alert">{userErrorMessage(trial.error, i18n.language)}</p>}
      {trial.data && <Comparison plan={trial.data} unit={policy.denomination} />}
    </details>
  );
}

type BookProps = { book: CoverageBook; selected: string; cases: LiabilityCase[] };

export function PaymentQueue({book, selected, cases}: BookProps) {
  const {t, i18n} = useTranslation();
  const fmt = (v?: string) => v === undefined ? "—" : formatDecimal(v, i18n.language);
  const plan = book.plan;
  const allocation = plan.scenarios.find(row => row.order === "ROLE_FIRST_V1");
  if (!allocation) return null;
  return (
    <div className="coverage-results" aria-live="polite">
      <strong>{t("coverage.book")} · {fmt(plan.net)} {book.denomination}</strong>
      <div className="coverage-scroll">
        <table>
          <thead><tr>
            {["order", "limit", "due", "pending", "paid", "now"].map(key =>
              <th key={key}>{t("coverage." + key)}</th>)}
          </tr></thead>
          <tbody>
            {Object.keys(allocation.amounts).map(key =>
              <tr key={key} aria-current={key === selected ? "true" : undefined}>
                <th scope="row">{t("coverage." + plan.layers[key])}
                  <small>{cases.find(c => c.id === key)?.incident_reference ?? key.slice(0, 8)}</small>
                </th>
                <td data-title={t("coverage.limit")}>{fmt(plan.limits[key])}</td>
                <td data-title={t("coverage.due")}>{fmt(allocation.amounts[key])}</td>
                <td data-title={t("coverage.pending")}>{fmt(book.pending[key])}</td>
                <td data-title={t("coverage.paid")}>{fmt(book.settled[key])}</td>
                <td data-title={t("coverage.now")}><strong>{fmt(book.available[key])}</strong></td>
              </tr>)}
          </tbody>
        </table>
      </div>
      <p>{t("coverage.gap")} · {fmt(allocation.uncovered)} {book.denomination}</p>
      {!book.available[selected] && <p>{t("coverage.blocked")}</p>}
    </div>
  );
}
