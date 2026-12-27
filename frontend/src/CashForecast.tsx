import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { forecastInsurance, type FundingPlan, type ForecastRequest } from "./api/risk";
import { userErrorMessage } from "./shared/api-error";
import { formatLocalDateTime } from "./shared/date-time";

type Props = {
  policy: string;
  plan: FundingPlan;
  fmt: (number: string) => string;
  name: (id: string) => string;
  unit: string;
};

const columns = ["peak", "planned", "reserve", "stressed_low", "before", "suggested", "after"] as const;

export function CashForecast({ policy, plan, fmt, name, unit }: Props) {
  const { t, i18n } = useTranslation();
  const forecast = plan.forecast!;
  const [orders, setOrders] = useState<ForecastRequest["orders"]>(() => [emptyOrder()]);
  function emptyOrder() {
    return { member_id: forecast.members[0]!.member_id, day: forecast.through, amount: "" };
  }
  const trial = useMutation({
    mutationFn: ({ input }: { input: ForecastRequest; base: FundingPlan }) => forecastInsurance(policy, input),
    gcTime: 0,
  });
  function change(next: typeof orders) {
    trial.reset();
    setOrders(next);
  }
  // The insurance query retains object identity for unchanged data on periodic refresh.
  const stale = trial.variables && trial.variables.base !== plan;
  const preview = stale ? undefined : trial.data;
  const view = preview?.forecast ?? forecast;
  return (
    <details className="cash-forecast">
      <summary>{t("forecast.title")}</summary>
      <p>{t("forecast.period", {
        from: view.as_of, through: view.through,
        until: formatLocalDateTime(view.valid_until, i18n.language), percent: view.reserve_bps / 100,
      })}</p>
      <p>{t("forecast.help")}</p>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          const input = { orders: orders.map((o) => ({ ...o, amount: String(o.amount).trim().replace(",", ".") })) };
          trial.mutate({ input, base: plan });
        }}
      >
        {orders.map((order, index) => {
          const edit = (key: keyof typeof order, value: string) =>
            change(orders.map((item, i) => index === i ? { ...item, [key]: value } : item));
          return (
            <div className="liquidity-fields" key={index}>
              <label>
                {t("reserve.member")}
                <select value={order.member_id} onChange={(e) => edit("member_id", e.target.value)}>
                  {forecast.members.map((m) => <option key={m.member_id} value={m.member_id}>{name(m.member_id)}</option>)}
                </select>
              </label>
              <label>
                {t("forecast.day")}
                <input required type="date" min={forecast.as_of} max={forecast.through}
                  value={order.day} onChange={(e) => edit("day", e.target.value)} />
              </label>
              <label>
                {t("forecast.amount")}
                <input required inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" maxLength={39}
                  value={order.amount} onChange={(e) => edit("amount", e.target.value)} />
              </label>
              {orders.length > 1 && (
                <button type="button" onClick={() => change(orders.filter((_, i) => i !== index))}>
                  {t("forecast.remove")}
                </button>
              )}
            </div>
          );
        })}
        <button type="button" disabled={orders.length >= 100} onClick={() => change([...orders, emptyOrder()])}>
          {t("forecast.add")}
        </button>
        <button className="primary-button" disabled={trial.isPending}>{t("forecast.run")}</button>
        {trial.data && <button type="button" onClick={() => change([emptyOrder()])}>{t("forecast.reset")}</button>}
      </form>
      {stale && <p role="status" className="premium-warning">{t("forecast.stale")}</p>}
      {!stale && trial.isError && <p role="alert" className="form-error">{userErrorMessage(trial.error)}</p>}
      {preview && <p role="status" className="liquidity-mode">{t("forecast.preview", {
        proposed: fmt(preview.proposed), unit,
      })}</p>}
      <div className="coverage-scroll">
        <table>
          <thead>
            <tr>
              <th>{t("reserve.member")}</th>
              {columns.map((k) => <th key={k}>{t("forecast." + k)}</th>)}
            </tr>
          </thead>
          <tbody>
            {view.members.map((m) => (
              <tr key={m.member_id}>
                <th scope="row">
                  {name(m.member_id)}
                  <small>{t("forecast.low", {
                    date: m.cash.critical_day, normal: fmt(m.cash.normal_low), none: fmt(m.cash.no_receipts),
                  })}</small>
                  {m.cash.first_gap && <small className="premium-warning">
                    {t("forecast.gap", { day: m.cash.first_gap })}
                  </small>}
                </th>
                {columns.map((k) => (
                  <td key={k} data-title={t("forecast." + k)}>
                    {fmt(k === "before" || k === "suggested" || k === "after" ? m[k] : m.cash[k])}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>{t("forecast.compare", { previous: fmt(view.previous_total), unit })}</p>
    </details>
  );
}
