import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { stressInsurance, stressPremiums, stressJoint, type JointExperiment, type SeriesReport } from "./api/risk";
import { SharingFields, sharingInput } from "./GainSharing";
import { ForecastFields } from "./DemandForecast";
import { shocksInput, validSchedule } from "./ForecastRevision";
import { stabilityError } from "./ForecastStability";
import { OrderFields } from "./OrderPriority";
import { DemandFields, demandInput } from "./DeferredDemand";
import { JointResults } from "./JointResults";
import { PremiumResults } from "./InsurancePremiums";
import { InsuranceChart } from "./InsuranceChart";
import { userErrorMessage } from "./shared/api-error";

const defaults = { months: 60, initial: 480, premium: 65, refill: 14, seed: 42 };
const budget = { cash: 40, income: 12, buffer: 10, cap_bps: 2500, surge: 0 };
const stress = { wallet: 6, raw_cut_bps: 7000, demand_cut_bps: 5000, reserve_bps: 2500 };
const controls = { storage: 12, discount_bps: 2000, pace_bps: 10000 };
const routing = { initial_stock: 1, neighbors: 3, storage_cost: 1, freight: 1, transfer_price: 2, loss_limit: 0 };
const modes = ["premium.original", "premium.title", "joint.title", "coord.title", "routing.title", "sharing.title", "adaptive.title", "backlog.mode", "orders.mode", "capacityPlan.mode"] as const;
const terms = { target: 600, floor: 60, deductible: 10, share_bps: 8000, claim_limit: 90, group_limit: 3000 };

export function InsuranceSeries({ policy }: { policy: string }) {
  const { t } = useTranslation();
  const [mode, setMode] = useState<(typeof modes)[number]>(modes[0]);
  const [formError, setFormError] = useState<string | null>(null);
  const premiums = mode !== modes[0];
  const planning = mode === modes[9];
  const prioritized = planning || mode === modes[8];
  const tracked = prioritized || mode === modes[7];
  const adaptive = tracked || mode === modes[6];
  const shared = adaptive || mode === modes[5];
  const routed = shared || mode === modes[4];
  const coordinated = mode === modes[3] || routed;
  const joint = mode === modes[2] || coordinated;
  const trial = useMutation({
    mutationFn: async (input: JointExperiment) => {
      if (joint) return { joint: await stressJoint(policy, input) };
      if (premiums) return { premiums: await stressPremiums(policy, input) };
      return { series: await stressInsurance(policy, input) };
    },
  });
  function numberField(key: string, value: number) {
    const min =
      key === "months" ? 12 : ["target", "claim_limit", "group_limit", "share_bps"].includes(key) ? 1 : 0;
    const max = key === "initial_stock" ? 3 : key === "neighbors" ? 11 : key === "months" ? 120 : key === "seed" ? 4294967295 : key.endsWith("_bps") ? 10000 : 1000000;
    return (
      <label key={key}>
        {t((key in routing ? "routing." : key in controls ? "coord." : key in stress ? "joint." : key in budget ? "premium." : "insurance.") + key)}
        <input type="number" name={key} required min={min} max={max} defaultValue={value} />
      </label>
    );
  }
  return (
    <details className="liquidity-cash insurance-series">
      <summary>{t("insurance.series")}</summary>
      <div className="premium-switch">
        {modes.map((option) => (
          <button
            key={option}
            type="button"
            aria-pressed={option === mode}
            onClick={() => {
              setFormError(null);
              trial.reset();
              setMode(option);
            }}
          >
            {t(option)}
          </button>
        ))}
      </div>
      <p>{t(joint ? "joint.help" : premiums ? "premium.help" : "insurance.trialHelp")}</p>
      {coordinated && <p className="liquidity-mode">{t(planning ? "capacityPlan.help" : prioritized ? "orders.help" : tracked ? "backlog.help" : adaptive ? "adaptive.help" : shared ? "sharing.help" : routed ? "routing.help" : "coord.help")}</p>}
      <form
        onChange={() => { setFormError(null); trial.reset(); }}
        onSubmit={(event) => {
          event.preventDefault();
          const form = new FormData(event.currentTarget);
          const n = (key: string) => Number(form.get(key));
          if (routed && (n("initial_stock") * 12 > n("storage") || n("initial_stock") * 4 > n("cash"))) {
            setFormError("routing.openingError");
            return;
          }
          if (planning && !validSchedule(shocksInput(form), n("months"))) {
            setFormError("revision.invalid");
            return;
          }
          if (planning && n("selection_min_history") > n("selection_lookback")) {
            setFormError("selection.invalid");
            return;
          }
          const issue = planning && stabilityError(form);
          if (issue) {
            setFormError(issue);
            return;
          }
          trial.mutate({
            ...(tracked && { demand: demandInput(form) }),
            ...(routed && {
              routing: {
                ...(shared && { sharing: sharingInput(form) }),
                initial: n("initial_stock"), neighbors: n("neighbors"), storage_cost: n("storage_cost"),
                transfer_price: n("transfer_price"), freight: n("freight"), loss_limit: n("loss_limit"),
                transfer: form.has("transfer"), substitute: form.has("substitute"),
              },
            }),
            ...(coordinated && {
              coordination: {
                storage: n("storage"), discount_bps: n("discount_bps"), pace_bps: n("pace_bps"),
              },
            }),
            ...(joint && {
              wallet: n("wallet"), raw_cut_bps: n("raw_cut_bps"), demand_cut_bps: n("demand_cut_bps"),
            }),
            ...(premiums && {
              cash: n("cash"), income: n("income"), surge: n("surge"), buffer: n("buffer"),
            }),
            months: n("months"),
            seed: n("seed"),
            initial: n("initial"),
            premium: n("premium"),
            refill: n("refill"),
            linked: form.has("linked"),
            carry_claims: form.has("carry"),
            rules: {
              ...(joint && { reserve_bps: n("reserve_bps") }),
              ...(premiums && { cap_bps: n("cap_bps") }),
              target: n("target"),
              floor: n("floor"),
              deductible: n("deductible"),
              share_bps: n("share_bps"),
              claim_limit: n("claim_limit"),
              group_limit: n("group_limit"),
            },
          });
        }}
      >
        {Object.entries(defaults).map(([k, v]) => numberField(k, v))}
        {planning && <ForecastFields reset={() => {setFormError(null); trial.reset();}} />}
        {prioritized && <OrderFields key={"orders-" + mode} />}
        {tracked && <DemandFields key={"demand-" + mode} reset={trial.reset} />}
        {premiums && (
          <div className="liquidity-fields premium-budget" key={mode}>
            {Object.entries(joint ? { ...budget, cash: 60, surge: 40, ...stress } : budget).map(
              ([k, v]) => numberField(k, v),
            )}
          </div>
        )}
        {coordinated && (
          <div key={"controls-" + mode} className="liquidity-fields premium-budget">
            {Object.entries(controls).map(([k, v]) => numberField(k, v))}
          </div>
        )}
        {routed && (
          <div className="liquidity-fields premium-budget">
            {Object.entries(routing).map(([k, v]) => numberField(k, v))}
            {["transfer", "substitute"].map(k => (
              <label className="reserve-check" key={k}>
                <input type="checkbox" name={k} defaultChecked />{t("routing." + k)}
              </label>
            ))}
          </div>
        )}
        {shared && <SharingFields key={"sharing-" + mode} adaptive={adaptive} />}
        <label className="reserve-check">
          <input type="checkbox" name="linked" defaultChecked />
          {t("insurance.linked")}
        </label>
        <label className="reserve-check">
          <input type="checkbox" name="carry" defaultChecked />
          {t("insurance.carry")}
        </label>
        <details className="insurance-terms">
          <summary>{t("insurance.advanced")}</summary>
          <div className="liquidity-fields">{Object.entries(terms).map(([k, v]) => numberField(k, v))}</div>
        </details>
        <button className="primary-button" disabled={trial.isPending}>
          {t(coordinated ? "coord.run" : joint ? "joint.run" : premiums ? "premium.run" : "insurance.run")}
        </button>
      </form>
      {formError && <p className="form-error" role="alert">{t(formError)}</p>}
      {trial.isError && (
        <p role="alert" className="form-error">
          {userErrorMessage(trial.error)}
        </p>
      )}
      {trial.data?.series && <SeriesResults report={trial.data.series} />}
      {trial.data?.joint && <JointResults report={trial.data.joint} />}
      {trial.data?.premiums && <PremiumResults report={trial.data.premiums} />}
    </details>
  );
}

function SeriesResults({ report }: { report: SeriesReport }) {
  const { t, i18n } = useTranslation();
  const { timeline, comparisons, last_incident: last } = report;
  const totals = comparisons.find((r) => r.insurance && r.restoration)!;
  const [index, select] = useState(last - 1);
  const current = timeline[Math.min(index, timeline.length - 1)];
  if (!current || !totals) return null;
  const amount = (n: number) => n.toLocaleString(i18n.language);
  const columns = [
    "personal",
    "indemnity",
    "uncovered",
    "outstanding",
    "short_months",
    "recovery_month",
  ] as const;
  return (
    <section className="insurance-results" aria-live="polite">
      <p>
        {t("insurance.overview", {
          months: timeline.length,
          cases: totals.cases,
          loss: amount(totals.loss),
          last,
        })}
      </p>
      <div className="coverage-scroll">
        <table>
          <thead>
            <tr>
              {["model", ...columns].map((k) => (
                <th key={k}>{t("insurance." + k)}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {comparisons.map((row) => {
              const key = row.insurance
                ? row.restoration
                  ? "combined"
                  : "pool"
                : row.restoration
                  ? "refillOnly"
                  : "base";
              return (
                <tr key={key} className={key === "combined" ? "insurance-highlight" : undefined}>
                  <th scope="row">{t((key in routing ? "routing." : key in controls ? "coord." : key in stress ? "joint." : key in budget ? "premium." : "insurance.") + key)}</th>
                  {columns.map((k) => (
                    <td key={k} data-title={t("insurance." + k)}>
                      {!row.insurance && (k === "short_months" || k === "outstanding")
                        ? "—"
                        : row[k] === null
                          ? t("insurance.notReached")
                          : amount(row[k])}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p>{t("insurance.definition")}</p>
      <p>
        {t("insurance.arrears", { paid: amount(totals.prior_paid), remaining: amount(totals.outstanding) })}
      </p>
      <h3>{t("insurance.chart")}</h3>
      <p>
        {t("insurance.totals", {
          premium: amount(totals.premium),
          rebuilt: amount(totals.rebuilt),
          worst: amount(totals.worst_gap),
        })}
      </p>
      <p>{t("insurance.legend")}</p>
      <InsuranceChart
        label={t("insurance.chart")} index={index} select={select}
        values={timeline.map((m) => [m.balance, m.depleted, m.outstanding])}
      />
      <dl className="liquidity-stats">
        {(
          [
            "cases",
            "loss",
            "personal",
            "requested",
            "indemnity",
            "uncovered",
            "prior_paid",
            "outstanding",
            "cumulative_gap",
            "premium",
            "rebuilt",
            "balance",
            "depleted",
          ] as const
        ).map((k) => (
          <div key={k}>
            <dt>{t(k === "uncovered" ? "insurance.newGap" : "insurance." + k)}</dt>
            <dd>{amount(current[k])}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
