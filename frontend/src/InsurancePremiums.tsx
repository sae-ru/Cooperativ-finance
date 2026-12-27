import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { InsuranceReport, PremiumReport } from "./api/risk";
import { ProductionBudget } from "./ProductionBudget";
import { CashForecast } from "./CashForecast";
import { InsuranceChart } from "./InsuranceChart";

type PlanProps = {
  policy: string;
  plan: NonNullable<InsuranceReport["funding"]>;
  fmt: (number: string) => string;
  name: (id: string) => string;
  unit: string;
};

const totals = ["outstanding", "shock", "required", "shortfall", "above_target", "pending", "proposed", "unfunded"] as const;
const columns = ["weight", "spare", "committed", "capacity", "amount"] as const;

export function FundingAdvice({ plan, fmt, name, unit, policy }: PlanProps) {
  const { t } = useTranslation();
  return (
    <section className="liquidity-cash premium-plan">
      <h3>{t("premium.advice")} · {unit}</h3>
      <p className={plan.state === "SUFFICIENT" ? "liquidity-mode" : "premium-warning"}>
        <strong>{t("premium." + plan.state)}</strong>{" "}
        {t("premium.basis")}
      </p>
      {plan.exhausted_groups > 0 && <p>{t("premium.limited", { number: plan.exhausted_groups })}</p>}
      <dl className="insurance-limits">
        {totals.map((k) => (
          <div key={k}>
            <dt>{t("premium." + k)}</dt>
            <dd>{fmt(plan[k])}</dd>
          </div>
        ))}
      </dl>
      <p>{t("premium.recommend", { percent: plan.cap_bps / 100 })}</p>
      {plan.members.length > 0 && plan.members.every(m => m.blocked === "NO_PLAN") && (
        <p className="premium-warning">{t("premium.missing")}</p>
      )}
      {plan.forecast && plan.forecast.members.length > 0 && (
        <CashForecast
          key={[policy, plan.forecast.as_of, ...plan.forecast.members.map((m) => m.member_id)].join("/")}
          policy={policy} plan={plan} fmt={fmt} name={name} unit={unit}
        />
      )}
      {plan.forecast && plan.members.length > 1 && (
        <ProductionBudget
          key={[policy, plan.forecast.as_of, ...plan.members.map((m) => m.member_id)].join("/")}
          policy={policy} plan={plan} fmt={fmt} name={name} unit={unit}
        />
      )}
      <details>
        <summary>{t("premium.members")}</summary>
        <p>{t("premium.weights")}</p>
        <div className="coverage-scroll">
          <table>
            <thead>
              <tr>
                <th>{t("reserve.member")}</th>
                {columns.map((k) => <th key={k}>{t("premium." + k)}</th>)}
              </tr>
            </thead>
            <tbody>
              {plan.members.map((r) => (
                <tr key={r.member_id}>
                  <th scope="row">
                    {name(r.member_id)}
                    {r.blocked && <small>{t(r.blocked === "NO_PLAN" ? "premium.noPlan" : "liquidity." + r.blocked)}</small>}
                  </th>
                  {columns.map((k) => (
                    <td key={k} data-title={t("premium." + k)}>{fmt(r[k])}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}

const compare = ["premium", "rebuilt", "uncovered", "direct", "extra", "defaults", "short_months"] as const;
const monthly = [
  "income", "premium", "rebuilt", "cash", "missed", "extra", "arrears",
  "balance", "required", "outstanding", "indemnity", "uncovered",
] as const;

type Trial = PremiumReport["trials"][number];

export function PremiumResults({ report }: { report: PremiumReport }) {
  const { t, i18n } = useTranslation();
  const [mode, choose] = useState<Trial["mode"]>("PROTECTED");
  const selected = report.trials.find((r) => r.mode === mode)!;
  const { timeline, first } = selected;
  const [index, select] = useState(timeline.length - 1);
  const row = timeline[index]!;
  const fmt = (n: number) => n.toLocaleString(i18n.language);
  return (
    <section className="insurance-results premium-results" aria-live="polite">
      <h3>{t("premium.comparison")}</h3>
      <p>{t("insurance.overview", {
        months: timeline.length, cases: report.cases, loss: fmt(selected.loss), last: report.last_incident,
      })}</p>
      <p>{t("premium.explain")}</p>
      <div className="coverage-scroll">
        <table>
          <thead>
            <tr>
              <th>{t("premium.method")}</th>
              {compare.map((key) => <th key={key}>{t("premium." + key)}</th>)}
            </tr>
          </thead>
          <tbody>
            {report.trials.map((trial) => (
              <tr key={trial.mode} className={trial.mode === mode ? "insurance-highlight" : undefined}>
                <th scope="row">
                  <button
                    type="button"
                    aria-pressed={trial.mode === mode}
                    onClick={() => {
                      choose(trial.mode);
                      select((trial.first?.month ?? trial.timeline.length) - 1);
                    }}
                  >
                    {t("premium." + trial.mode)}
                  </button>
                </th>
                {compare.map((key) => (
                  <td key={key} data-title={t("premium." + key)}>{fmt(trial[key])}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>{t("premium.definitions")}</p>
      <h3>{t("premium." + mode)} · {t("premium.monthly")}</h3>
      <p>{t("premium.summary", {
        above: selected.above_target_months, peak: fmt(selected.peak_arrears),
        end: fmt(selected.arrears), eligible: fmt(selected.outstanding),
      })}</p>
      {first ? (
        <p className="premium-warning">{t("premium.first", first)}</p>
      ) : (
        <p className="liquidity-mode">{t("premium.noExtra")}</p>
      )}
      <p>{t("premium.legend")}</p>
      <InsuranceChart
        index={index} select={select} label={t("premium.chart")}
        values={timeline.map((m) => [m.balance, m.required, m.arrears])}
      />
      {row.exhausted_groups > 0 && <p>{t("premium.limited", { number: row.exhausted_groups })}</p>}
      <dl className="liquidity-stats">
        {monthly.map((k) => (
          <div key={k}>
            <dt>{t(k === "income" ? "premium.earned" : k === "cash" ? "premium.cashLeft" : "premium." + k)}</dt>
            <dd>{fmt(row[k])}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
