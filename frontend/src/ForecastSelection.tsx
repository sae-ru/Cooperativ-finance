import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { JointReport } from "./api/risk";
import type { components } from "./api/schema";
import { PhysicalStats, StabilityFields, SwitchReason, stabilityInput } from "./ForecastStability";

type Audit = NonNullable<NonNullable<JointReport["forecast_stress"]>["selection"]>;

const settings = [
  ["lookback", 1, 24, 8], ["min_history", 1, 24, 3], ["coverage_bps", 1, 10000, 8000],
  ["service_bps", 0, 10000, 5000], ["switch_bps", 0, 10000, 100],
] as const;

export function selectionInput(form: FormData) {
  const n = (key: typeof settings[number][0]) => Number(form.get("selection_" + key));
  return {
    lookback: n("lookback"), min_history: n("min_history"), coverage_bps: n("coverage_bps"),
    service_bps: n("service_bps"), switch_bps: n("switch_bps"),
    ...(form.has("stability_min_wins") && {stability: stabilityInput(form)}),
  };
}

export function SelectionFields({reset}: {reset: () => void}) {
  const { t } = useTranslation();
  const [enabled, setEnabled] = useState(false);
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
      {t("selection.enable")}
    </label>
    {enabled && <>
      <p>{t("selection.rule")}</p>
      <div className="liquidity-fields premium-budget">
        {settings.map(([key, min, max, value]) => (
          <label key={key}>{t("selection." + key)}
            <input type="number" name={"selection_" + key} min={min} max={max}
              defaultValue={value} required />
          </label>
        ))}
      </div>
      <p>{t("selection.terms")}</p>
      <StabilityFields reset={reset} />
    </>}
  </>;
}

export function SelectionResults({ audit, index, lines }: {
  audit: Audit; index: number; lines: components["schemas"]["ForecastMonth"]["lines"];
}) {
  const { t, i18n } = useTranslation();
  const [line, setLine] = useState(0);
  const [next, setNext] = useState(false);
  const current = audit.timeline[index]!;
  const choice = next ? audit.next_month : current;
  const month = next ? audit.timeline.length + 1 : index + 1;
  const item = choice.lines[line]!;
  const actual = next ? null : lines?.[line];
  const total = item.weights.reduce((a, b) => a + b, 0);
  const format = (n: number | string, digits = 4) =>
    Number(n).toLocaleString(i18n.language, { maximumFractionDigits: digits });
  const percent = (a: number, n: number) =>
    n ? (a / n).toLocaleString(i18n.language, { style: "percent", maximumFractionDigits: 1 }) : "—";
  const spare = choice.spare;
  return <section className="forecast-revision forecast-selection">
    <h4>{t("selection.title")}</h4>
    <dl className="liquidity-stats">
      <div><dt>{t("selection.covered")}</dt><dd>{percent(audit.covered, audit.evaluated)}</dd></div>
      <div><dt>{t("selection.width")}</dt>
        <dd>{audit.evaluated ? format(audit.width / audit.evaluated, 2) : "—"}</dd></div>
      <div><dt>{t("selection.sufficient")}</dt><dd>{percent(audit.sufficient, audit.evaluated)}</dd></div>
      <div><dt>{t("selection.switches")}</dt><dd>{audit.switches}</dd></div>
    </dl>
    <p>{t("selection.measured", { n: audit.evaluated, covered: audit.covered })}</p>
    <div className="premium-switch">
      <button type="button" aria-pressed={!next} onClick={() => setNext(false)}>
        {t("selection.current", { n: index + 1 })}
      </button>
      <button type="button" aria-pressed={next} onClick={() => setNext(true)}>
        {t("selection.next", { n: audit.timeline.length + 1 })}
      </button>
    </div>
    <p><strong>{t(choice.switched ? "selection.change" : "selection.hold", {
      month, method: t("selection." + choice.method),
      reserved: choice.lines.reduce((sum, l) => sum + l.reserved, 0),
    })}</strong></p>
    <SwitchReason choice={choice} />
    <p>{t("selection.score", { n: choice.months })}</p>
    <ul className="method-scores">
      {choice.scores.map(s => <li key={s.method} aria-current={s.method === choice.method || undefined}>
        {t("selection." + s.method)} <b>{format(s.value)}</b>
      </li>)}
    </ul>
    <p>{t("selection.slot", { n: spare.slots, value: format(spare.value),
      average: format(spare.slots ? Number(spare.value) / spare.slots : 0, 6) })}</p>
    <label className="forecast-line">{t("selection.line")}
      <select value={line + 1} onChange={event => setLine(Number(event.target.value) - 1)}>
        {choice.lines.map((_, i) => <option key={i} value={i + 1}>{i + 1}</option>)}
      </select>
    </label>
    <dl className="liquidity-stats">
      <div><dt>{t("capacityPlan.predicted")}</dt><dd>{item.predicted}</dd></div>
      <div><dt>{t("selection.interval")}</dt><dd>{item.lower}–{item.upper}</dd></div>
      <div><dt>{t("capacityPlan.reserved")}</dt><dd>{item.reserved}</dd></div>
      <div><dt>{t("selection.risk")}</dt>
        <dd>{percent(item.weights.slice(item.reserved + 1).reduce((a, b) => a + b, 0), total)}</dd></div>
    </dl>
    <p>{t("selection.scenarios", { n: item.samples })}</p>
    <ul className="demand-weights">
      {item.weights.map((w, i) => <li key={i}>
        <span>{t("capacityPlan.lots", { amount: i })}</span>
        <meter aria-label={t("capacityPlan.lots", { amount: i })} value={w} max={total} />
        <b>{percent(w, total)}</b>
      </li>)}
    </ul>
    <p>{t("selection.costs", {
      cost: format(item.expected_cost, 6), blocked: format(item.blocked_value, 6),
    })}</p>
    {item.estimate && <p>{t("stability.estimate", {
      slots:item.estimate.slots, used:item.estimate.used, earned:format(item.estimate.earned),
      value:format(item.estimate.unit_value, 6), risk:percent(item.estimate.denied_scenarios, item.estimate.scenarios),
      loss:format(item.estimate.expected_loss, 6),
    })}</p>}
    {actual && <>
      <h4>{t("stability.closed", {month, line:line + 1})}</h4>
      <PhysicalStats result={actual} />
      <p>{t("stability.output", {own:actual.own, used:actual.used, quota:actual.quota,
        earned:format(actual.earned), limit:actual.flexible})}</p>
    </>}
    <details>
      <summary>{t("selection.methods")}</summary>
      <p>{t("selection.compare")}</p>
      <div className="coverage-scroll">
        <table aria-label={t("selection.methods")}>
          <thead><tr>
            <th>{t("selection.method")}</th>
            {["error", "total", "produced", "value"].map(k => <th key={k}>{t("revision." + k)}</th>)}
          </tr></thead>
          <tbody>{audit.methods.map(({method, result}) => <tr key={method}>
            <th scope="row">{t("selection." + method)}</th>
            <td data-title={t("revision.error")}>{result.error}</td>
            <td data-title={t("revision.total")}>{format(result.costs.total)}</td>
            <td data-title={t("revision.produced")}>{result.produced}</td>
            <td data-title={t("revision.value")}>{format(result.value)}</td>
          </tr>)}</tbody>
        </table>
      </div>
    </details>
  </section>;
}
