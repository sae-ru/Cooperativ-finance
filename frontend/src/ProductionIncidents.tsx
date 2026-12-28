import {useState} from "react";
import {useTranslation} from "react-i18next";
import type {components} from "./api/schema";
import {BackupComparison, BackupFields, BookingReport, backupInput} from "./BackupEconomics";

type Policy = components["schemas"]["ContingencyPolicy"];
type Incident = components["schemas"]["IncidentMonth"];
type Stress = components["schemas"]["ForecastStress"];
type Calendar = "warnings" | "incidents";

const fields = [
  ["start", 1, 120, 9], ["months", 1, 120, 3], ["first_line", 1, 12, 1],
  ["lines", 1, 12, 4], ["remaining", 0, 3, 0],
] as const;

function events(form: FormData, calendar: Calendar) {
  const read = (key: string) => form.getAll(calendar + "_" + key).map(Number);
  const months = read("months"), first = read("first_line");
  const lines = read("lines"), remaining = read("remaining");
  return read("start").map((start, i) => ({
    start, months: months[i]!, first_line: first[i]!, lines: lines[i]!, remaining: remaining[i]!,
  }));
}

export function contingencyInput(form: FormData): Policy {
  const warnings = events(form, "warnings"), incidents = events(form, "incidents");
  return {
    anticipate: form.has("incident_anticipate"), remember: form.has("incident_remember"),
    rush_budget: Number(form.get("incident_budget")),
    ...(form.has("eco_buyer_bps") && {economics:backupInput(form)}),
    ...(warnings.length > 0 && {warnings}), ...(incidents.length > 0 && {incidents}),
  };
}

export function invalidCalendar(policy: Policy, months: number) {
  return [...(policy.incidents ?? []), ...(policy.warnings ?? [])].some(e =>
    e.start + e.months - 1 > months || e.first_line + e.lines - 1 > 12);
}

type Reset = {reset: () => void};

function EventFields({kind, reset}: Reset & {kind: Calendar}) {
  const {t} = useTranslation();
  const [count, setCount] = useState(0);
  const resize = (size: number) => {reset(); setCount(size);};
  return <div className="incident-calendar">
    <h4>{t("incident." + kind)}</h4>
    <p>{t("incident." + kind + "Hint")}</p>
    {Array.from({length: count}, (_, i) => <fieldset key={i}>
      <legend>{t("incident." + kind + "Number", {n:i+1})}</legend>
      <div className="liquidity-fields premium-budget">
        {fields.map(([key, min, max, value]) => <label key={key}>{t("incident." + key)}
          <input type="number" name={kind + "_" + key} min={min} max={max} required
            defaultValue={key === "start" ? value + 3*i : value} />
        </label>)}
      </div>
    </fieldset>)}
    <div className="premium-switch">
      <button type="button" disabled={count >= 12} onClick={() => resize(count+1)}>
        {t("incident." + kind + "Add")}
      </button>
      {!!count && <button type="button" onClick={() => resize(count-1)}>
        {t("incident." + kind + "Remove")}
      </button>}
    </div>
  </div>;
}

export function ContingencyFields({reset}: Reset) {
  const {t} = useTranslation();
  const [enabled, setEnabled] = useState(false);
  return <>
    <label className="reserve-check">
      <input type="checkbox" checked={enabled} onChange={e => setEnabled(e.target.checked)} />
      {t("incident.enable")}
    </label>
    {enabled && <div className="incident-fields">
      <p>{t("incident.rule")}</p>
      <div className="liquidity-fields premium-budget">
        <label>{t("incident.budget")}
          <input type="number" name="incident_budget" required defaultValue="1" min="0" max="1000000" />
        </label>
      </div>
      {(["anticipate", "remember"] as const).map(k => <label key={k} className="reserve-check">
        <input type="checkbox" defaultChecked name={"incident_" + k} />
        {t("incident." + k)}
      </label>)}
      <EventFields kind="warnings" reset={reset} />
      <EventFields kind="incidents" reset={reset} />
      <BackupFields reset={reset} />
    </div>}
  </>;
}

const lineMetrics = [
  "broken", "physical_denied", "unfunded", "granted", "cash_draw", "paid", "credit",
] as const;

export function IncidentReport({incident, month}: {incident: Incident; month: number}) {
  const {t, i18n} = useTranslation();
  const total = incident.totals;
  const fmt = (n: number | string) => Number(n).toLocaleString(i18n.language, {maximumFractionDigits:4});
  return <section className="incident-report">
    <h4>{t("incident.month", {month})}</h4>
    <p>{t("incident.assignment", {n:total.standby, made:total.made, lost:total.standby_lost,
      cost:fmt(total.standby_cost)})}</p>
    <ol className="equipment-lines" aria-label={t("incident.equipment")}>
      {incident.lines.map((line, i) => <li key={i} className={line.installed < 3 ? "damaged" : ""}>
        <span>{t("incident.line", {n:i+1})}</span>
        <strong>{line.installed} / 3</strong>
      </li>)}
    </ol>
    <dl className="liquidity-stats">
      {lineMetrics.map(k =>
        <div key={k}><dt>{t("incident." + k)}</dt><dd>{fmt(total[k])}</dd></div>)}
    </dl>
    <details>
      <summary>{t("incident.accounts")}</summary>
      <div className="coverage-scroll">
        <table aria-label={t("incident.accounts")}>
          <thead><tr><th scope="col">{t("capacityPlan.line")}</th>
            {lineMetrics.map(k => <th scope="col" key={k}>{t("incident." + k)}</th>)}
          </tr></thead>
          <tbody>{incident.lines.map((line, i) => <tr key={i}>
            <th scope="row">{i+1}</th>
            {lineMetrics.map(k =>
              <td key={k} data-title={t("incident." + k)}>{fmt(line[k])}</td>
            )}
          </tr>)}</tbody>
        </table>
      </div>
    </details>
    {incident.routes.length > 0 && <details>
      <summary>{t("incident.routes")}</summary>
      <ul>{incident.routes.map((item,i) => <li key={i}>
        {t("incident.route", {buyer:item.buyer, maker:item.maker, planned:item.planned, done:item.delivered})}{" "}
        <strong>{t("incident." + item.status)}</strong>
      </li>)}</ul>
    </details>}
    {incident.economics && <BookingReport month={incident.economics} />}
  </section>;
}

export function ContingencyComparison({stress}: {stress: Stress}) {
  const {t, i18n} = useTranslation();
  const checks = stress.contingency;
  const e = stress.issued.emergency;
  if (!checks || !e) return null;
  const fmt = (n: number | string) => Number(n).toLocaleString(i18n.language, {maximumFractionDigits:4});
  const plans = {issued:stress.issued, reactive:checks.reactive, zero_budget:checks.zero_budget,
    external:checks.external, intact:checks.intact};
  return <section className="forecast-selection">
    <h4>{t("incident.results")}</h4>
    <p>{t("incident.effect", {made:e.made, lots:stress.issued.produced-checks.reactive.produced,
      value:fmt(Number(stress.issued.value) - Number(checks.reactive.value))})}</p>
    <p>{t(stress.issued.economics ? "backup.funding" : "incident.funding",
      {draw:fmt(e.cash_draw), paid:fmt(e.paid), left:fmt(e.credit),
        used:fmt(stress.issued.economics?.totals.rush_change ?? 0)})}</p>
    <div className="coverage-scroll">
      <table aria-label={t("incident.results")}>
        <thead><tr><th>{t("revision.metric")}</th>
          {Object.keys(plans).map(k => <th key={k} scope="col">{t("incident." + k)}</th>)}
        </tr></thead>
        <tbody>
          {(["broken", "standby", "standby_lost", "made", "standby_cost", "physical_denied", "unfunded",
            "granted", "paid", "produced", "waiting", "lost", "value"] as const).map(k =>
            <tr key={k}><th scope="row">{t("incident." + k)}</th>
              {Object.entries(plans).map(([name, p]) => {
                const value = k === "produced" || k === "value" || k === "waiting" || k === "lost"
                  ? p[k] : p.emergency?.[k];
                return <td key={name} data-title={t("incident." + name)}>
                  {value == null ? "—" : fmt(value)}
                </td>;
              })}
            </tr>
          )}
        </tbody>
      </table>
    </div>
    <p>{t("incident.controls")}</p>
    <BackupComparison stress={stress} />
  </section>;
}
