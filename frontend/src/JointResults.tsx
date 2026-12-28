import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { JointReport } from "./api/risk";
import { BenefitAudit, Settlement } from "./GainSharing";
import { InsuranceChart } from "./InsuranceChart";
import { ForecastResults, MonthlyCapacity } from "./DemandForecast";
import { ForecastComparison } from "./ForecastRevision";
import { OrderComparison, OrderResults } from "./OrderPriority";
import { DemandMonth, DemandResults } from "./DeferredDemand";

const compare = ["premium", "produced", "uncovered", "arrears", "defaults", "joint_months", "longest_joint"] as const;
const interests = ["produced", "buy_gap", "arrears", "premium", "uncovered"] as const;
const regularOutput = ["produced", "buy_gap", "finance_gap", "material_gap"] as const;
const auditFields = ["direct_loss", "worst_drop", "first_breach", "end_change"] as const;
const monthly = [
  "reserve", "protected", "withheld", "premium", "cash", "wallet", "delivered", "stock",
  "balance", "required", "indemnity", "unpaid", "missed", "extra", "defaults", "arrears",
] as const;

export function JointResults({ report }: { report: JointReport }) {
  const { t, i18n } = useTranslation();
  const routed = !!report.recommended;
  const shared = report.trials.find((r) => r.mode === "SHARED");
  const balanced = report.trials.find((r) => r.mode === "BALANCED");
  const recovery = report.trials.find((r) => r.mode === "RECOVERY");
  const priority = report.trials.find((r) => r.mode === "PRIORITY");
  const guarded = report.trials.find((r) => r.mode === "GUARDED");
  const plan = report.trials.find(r => r.mode === "FORECAST");
  const reserved = report.trials.find(r => r.mode === "RESERVED");
  const benchmark = reserved ? plan! : guarded ? priority! : recovery ? balanced! : balanced ? shared! :
    report.trials.find((r) => r.mode === (shared ? "SAFE" : routed ? "LOCAL" : "ADAPTIVE"))!;
  const combined = reserved ?? guarded ?? recovery ?? balanced ?? shared ?? report.trials.find((r) => r.mode === (routed ? "SAFE" : "COORDINATED"));
  const columns = balanced ? interests : compare;
  const [selected, choose] = useState(combined ?? benchmark);
  const { mode, first_joint, timeline, audit } = selected;
  const [index, select] = useState((first_joint ?? timeline.length) - 1);
  const row = timeline[index]!;
  const decision = row.coordination;
  const output = row.forecast?.physical || row.capacity_gap != null
    ? ["capacity_gap", ...regularOutput] as const : regularOutput;
  const regular = {...row, produced:row.produced-(row.demand?.additional??0),
    capacity_gap:row.capacity_gap ?? row.forecast?.physical?.unmet ?? 0};
  const total = output.reduce((sum, key) => sum + regular[key], 0);
  const fmt = (n: number) => n.toLocaleString(i18n.language);
  const label = (k: string) => k === "wallet" ? t("joint.buyers") : t(
    (["premium", "uncovered", "arrears", "defaults", "balance", "required", "indemnity", "missed", "extra"]
      .includes(k) ? "premium." : "joint.") + k,
  );
  return (
    <section className="insurance-results premium-results joint-results" aria-live="polite">
      <h3>{t("joint.comparison")}</h3>
      <p>{t("joint.explain", { cases: report.cases, months: timeline.length, loss: fmt(selected.loss) })}</p>
      {routed && (
        <p className={report.recommended === "LOCAL" ? "premium-warning" : "liquidity-mode"}>
          <strong>{t("routing.choose" + report.recommended)}</strong>{" "}
          {!balanced && shared?.audit?.sharing && shared.audit.breaches > 0 && t("sharing.blocked", {
            members: shared.audit.breaches, gap: fmt(shared.audit.sharing.worst_wallet_gap), drop: fmt(shared.audit.worst_drop),
          })}
          {!shared && combined?.audit && combined.audit.breaches > 0 && t("routing.blocked", {
            members: combined.audit.breaches, amount: fmt(combined.audit.worst_drop),
          })} {t(balanced ? "adaptive.criteria" : shared ? "sharing.criteria" : "routing.criteria")}
          {recovery && " " + t("backlog.criteria")}
          {guarded && " " + t("orders.criteria")}
          {reserved && <><br/><strong>{t("capacityPlan.selection")}</strong></>}
        </p>
      )}
      {reserved && plan && <ForecastResults plan={plan} reserved={reserved} index={index}
        select={select} selection={report.forecast_stress?.selection} />}
      {report.forecast_stress && <ForecastComparison stress={report.forecast_stress} />}
      {!reserved && guarded && recovery && <OrderComparison recovery={recovery} guarded={guarded}/>}
      <div className="coverage-scroll">
        <table>
          <thead>
            <tr>
              <th>{t("joint.mode")}</th>
              {columns.map((k) => <th key={k}>{label(k)}</th>)}
              {balanced && <><th>{t("routing.breaches")}</th><th>{t("adaptive.review")}</th></>}
            </tr>
          </thead>
          <tbody>
            {report.trials.map((trial) => (
              <tr key={trial.mode} className={trial.mode === mode ? "insurance-highlight" : undefined}>
                <th scope="row">
                  <button type="button" aria-pressed={trial.mode === mode} onClick={() => {
                    choose(trial);
                    select((trial.first_joint ?? trial.timeline.length) - 1);
                  }}>{t("joint." + trial.mode)}</button>
                </th>
                {columns.map((k) => <td key={k} data-title={label(k)}>{fmt(trial[k])}</td>)}
                {balanced && <>
                  <td data-title={t("routing.breaches")}>{trial.audit ? fmt(trial.audit.breaches) : "—"}</td>
                  <td data-title={t("adaptive.review")} className="adaptive-review">
                    {trial.objections?.length
                      ? trial.objections.map(reason => <span key={reason}>{t("adaptive." + reason)}</span>)
                      : t(trial.mode.startsWith("LOCAL") ? "adaptive.reference" : "adaptive.passed")}
                  </td>
                </>}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>{t(balanced ? "adaptive.definition" : "joint.definition")}</p>
      {combined && (
        <section className="coord-comparison">
          <h3>{t(reserved ? "capacityPlan.compare" : guarded ? "orders.compare" : recovery ? "backlog.compare" : balanced ? "adaptive.compare" : shared ? "sharing.compare" : routed ? "routing.compare" : "coord.compare")}</h3>
          <dl className="liquidity-stats">
            {(["produced", "uncovered", "arrears", "joint_months"] as const).map((k) => {
              const difference = combined[k] - benchmark[k];
              const worse = k === "produced" ? difference < 0 : difference > 0;
              return (
                <div key={k} className={worse ? "coord-down" : undefined}>
                  <dt>{label(k)}</dt>
                  <dd>{difference > 0 ? "+" : ""}{fmt(difference)}</dd>
                </div>
              );
            })}
          </dl>
          {combined.demand && <p>{t("backlog.difference", {
            delivered:fmt(combined.demand.totals.additional), recovered:fmt(combined.demand.totals.recovered),
            before:fmt(benchmark.produced), after:fmt(combined.produced),
          })}</p>}
          {!reserved && shared && combined.audit?.sharing && benchmark.audit?.sharing && (
            <p className="sharing-impact">{t("sharing.impact", {
              before: benchmark.audit.sharing.wallet_months, after: combined.audit.sharing.wallet_months,
              members: benchmark.audit.breaches, remaining: combined.audit.breaches,
            })}</p>
          )}
          <p>{t(routed ? "routing.difference" : "coord.delta")}</p>
        </section>
      )}
      {selected.demand?.priority && report.experiment.demand?.priority &&
        <OrderResults audit={selected.demand.priority} policy={report.experiment.demand.priority} mode={mode}/>}
      {selected.demand && report.experiment.demand &&
        <DemandResults value={selected.demand} policy={report.experiment.demand} mode={mode}/>}
      {audit && (
        <section className="routing-audit">
          <h3>{t("joint." + mode)} · {t("routing.audit")}</h3>
          <dl className="liquidity-stats">
            {(["transferred", "replaced", "storage", "freightTotal", "worst_loss", "worst_drop", "breaches", "unfinished"] as const).map(k => (
              <div key={k} className={((k === "breaches" || k === "unfinished") && audit[k] > 0) ? "routing-breach" : undefined}>
                <dt>{t("routing." + k)}</dt><dd>{fmt(audit[k === "freightTotal" ? "freight" : k])}</dd>
              </div>
            ))}
          </dl>
          <p>{t("routing.explain")}</p>
          <BenefitAudit audit={audit} fmt={fmt} />
          {audit.unfinished > 0 && <p className="premium-warning">{t("routing.cutoff")}</p>}
          <details>
            <summary>{t("routing.members")}</summary>
            <div className="coverage-scroll">
              <table>
                <thead><tr><th>{t("reserve.member")}</th>
                  {auditFields.map(k => <th key={k}>{t("routing." + k)}</th>)}
                </tr></thead>
                <tbody>
                  {audit.members.map(m => (
                    <tr key={m.role + m.number} className={m.first_breach ? "routing-breach" : undefined}>
                      <th scope="row">{t("routing." + m.role, { number: m.number })}</th>
                      {auditFields.map(k => <td key={k} data-title={t("routing." + k)}>{m[k] == null ? "—" : fmt(m[k])}</td>)}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </details>
        </section>
      )}
      <h3>{t("joint." + mode)} · {t("premium.monthly")}</h3>
      <p>{first_joint ? t("joint.first", { month: first_joint }) : t("joint.none")} {t("premium.legend")}</p>
      <InsuranceChart
        label={t("premium.chart")} index={index} select={select}
        values={timeline.map((m) => [m.balance, m.required, m.arrears])}
      />
      {row.joint && <p className="premium-warning">{t("joint.alert", { amount: fmt(row.unpaid) })}</p>}
      <h3>{t("joint.output")} · {fmt(total)}</h3>
      <div className="joint-bar" role="img" aria-label={t("joint.output")}>
        {output.map((k) => <span key={k} className={k} style={{ flex: regular[k] }} />)}
      </div>
      <ul className="joint-legend">
        {output.map((k) => <li key={k}><span className={k} />{label(k)} <b>{fmt(regular[k])}</b></li>)}
      </ul>
      <p>{t("joint.order", { gap: fmt(row.raw_gap) })}</p>
      {row.forecast && <MonthlyCapacity row={row}/>}
      {row.demand && <DemandMonth value={row.demand} reference={selected.demand?.priority?.reference}/>}
      <dl className="liquidity-stats">
        {monthly.map((k) => <div key={k}><dt>{label(k)}</dt><dd>{fmt(row[k])}</dd></div>)}
      </dl>
      {decision && (
        <>
          <h3>{t("coord.decisions")}</h3>
          <dl className="liquidity-stats">
            {(["storage_limit", "bought", "used", "owned", "discount", "urgent", "deferred"] as const).map((k) => (
              <div key={k}><dt>{t("coord." + k)}</dt><dd>{fmt(decision[k])}</dd></div>
            ))}
          </dl>
          <p>{t("coord.note")}</p>
        </>
      )}
      {row.routing && (
        <>
          <h3>{t("routing.monthly")}</h3>
          <dl className="liquidity-stats">
            {(["transferred", "replaced", "spot", "storage", "paid", "debt", "freight", "loss"] as const).map(k => (
              <div key={k}><dt>{t(k === "freight" ? "routing.freightTotal" : "routing." + k)}</dt><dd>{fmt(row.routing![k])}</dd></div>
            ))}
          </dl>
          {!row.routing.optimal && <p className="premium-warning">{t("routing.cutoff")}</p>}
        </>
      )}
      {row.routing?.sharing && (
        <>
          <h3>{t("sharing.monthly")}</h3>
          <Settlement value={row.routing.sharing} dynamic={row.routing.dynamic} fmt={v => fmt(Number(v))} />
        </>
      )}
      <p>{t("joint.note")}</p>
    </section>
  );
}
