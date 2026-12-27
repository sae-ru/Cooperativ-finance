import { useMutation } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { coordinateInsurance, redistributeInsurance, type CoordinationRequest, type FundingPlan, type RoutingRequest } from "./api/risk";
import { readRouting, RoutingFields, RoutingResults } from "./Redistribution";
import { userErrorMessage } from "./shared/api-error";
import { decimalAdd, decimalCompare, decimalIsPositive } from "./shared/decimal";

type Props = {
  policy: string;
  plan: FundingPlan;
  name: (id: string) => string;
  fmt: (amount: string) => string;
  unit: string;
};

const prices = { price: "10", raw: "4", wage: "2" };
const settings = { stock: 6, supply: 1, storage: 12, discount_bps: 2000, pace_bps: 10000 };
const money = ["spend", "next_order", "buffer", "before", "premium", "free"] as const;
const totals = ["produced", "stock", "storage_limit", "bought", "discount", "urgent", "deferred", "proposed", "unfunded"] as const;

export function ProductionBudget({ policy, plan, name, fmt, unit }: Props) {
  const { t } = useTranslation();
  const members = [...plan.members].sort((a, b) => Number(!!a.blocked) - Number(!!b.blocked));
  const [rows, setRows] = useState([0]);
  const [problem, setProblem] = useState("");
  const [routing, setRouting] = useState(false);
  const trial = useMutation({
    mutationFn: async ({ input }: {input: CoordinationRequest | RoutingRequest; base: FundingPlan}) => {
      if ("links" in input) {
        const proposal = await redistributeInsurance(policy, input);
        return {baseline: proposal.baseline, proposal};
      }
      return {baseline: await coordinateInsurance(policy, input)};
    },
    gcTime: 0,
  });
  const stale = trial.variables && trial.variables.base !== plan;
  const result = stale ? undefined : trial.data?.baseline;
  function reset() {
    setProblem("");
    trial.reset();
  }
  const options = members.map((m) => (
    <option key={m.member_id} value={m.member_id}>
      {name(m.member_id)}{m.blocked ? " · " + t("liquidity." + m.blocked) : ""}
    </option>
  ));
  return (
    <details className="cash-forecast production-budget">
      <summary>{t("coord.live")}</summary>
      <p>{t("coord.preview", {unit})}</p>
      <form
        onChange={reset}
        onSubmit={(e) => {
          e.preventDefault();
          const form = new FormData(e.currentTarget);
          const read = (key: string) => String(form.get(key));
          const decimal = (key: string) => read(key).trim().replace(",", ".");
          const number = (key: string) => Number(form.get(key));
          const price = decimal("price"), raw = decimal("raw"), wage = decimal("wage");
          const orders = rows.map((id) => ({
            producer_id: read("producer"+id), buyer_id: read("buyer"+id),
            lots: number("lots"+id), owned: number("owned"+id),
          }));
          if (!decimalIsPositive(raw) || !decimalIsPositive(wage) || decimalCompare(price, decimalAdd(raw, wage)) < 0) {
            return setProblem("coord.costError");
          }
          if (orders.some(o => o.buyer_id === o.producer_id) ||
              new Set(orders.map(o => o.producer_id)).size !== orders.length) {
            return setProblem("coord.partyError");
          }
          if (orders.reduce((sum, o) => sum + o.owned, 0) > number("storage")) {
            return setProblem("coord.stockError");
          }
          const primary = {
            price, raw, wage, orders,
            stock: number("stock"), supply: number("supply"), storage: number("storage"),
            discount_bps: number("discount_bps"), pace_bps: number("pace_bps"),
          };
          const input = routing ? readRouting(form, primary) : primary;
          if (typeof input === "string") return setProblem(input);
          trial.mutate({ base: plan, input });
        }}
      >
        <div className="liquidity-fields">
          {Object.entries(prices).map(([k, v]) => (
            <label key={k}>{t("coord." + k)}
              <input required name={k} defaultValue={v} maxLength={39} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" />
            </label>
          ))}
          {Object.entries(settings).map(([k, v]) => (
            <label key={k}>{t("coord." + k)}
              <input required type="number" name={k} defaultValue={v} min={0} max={k.endsWith("_bps") ? 10000 : 1000000} />
            </label>
          ))}
        </div>
        <p>{t("coord.orders")}</p>
        {rows.map((id, i) => (
          <div className="liquidity-fields coord-line" key={id}>
            <label>{t("coord.buyer")}
              <select name={"buyer"+id} defaultValue={members[i === members.length-1 ? 1 : 0]!.member_id}>{options}</select>
            </label>
            <label>{t("coord.producer")}
              <select name={"producer"+id} defaultValue={members[(i+1) % members.length]!.member_id}>{options}</select>
            </label>
            <label>{t("coord.lots")}
              <input required type="number" name={"lots"+id} min={1} max={1000000} defaultValue={3} />
            </label>
            <label>{t("coord.initial")}
              <input required type="number" name={"owned"+id} min={0} max={1000000} defaultValue={0} />
            </label>
            {rows.length > 1 && (
              <button type="button" onClick={() => {
                reset();
                setRows(rows.filter((row) => row !== id));
              }}>{t("forecast.remove")}</button>
            )}
          </div>
        ))}
        <button type="button" disabled={rows.length >= Math.min(100, members.length)} onClick={() => {
          reset();
          setRows([...rows, Math.max(...rows) + 1]);
        }}>{t("coord.add")}</button>
        <label className="reserve-check">
          <input type="checkbox" checked={routing} onChange={e => setRouting(e.target.checked)} />
          {t("routing.live")}
        </label>
        {routing && <RoutingFields options={options} count={members.length} reset={reset} />}
        <button className="primary-button" disabled={trial.isPending}>{t("coord.calculate")}</button>
      </form>
      {problem && <p role="alert" className="form-error">{t(problem)}</p>}
      {stale && <p role="status" className="premium-warning">{t("forecast.stale")}</p>}
      {!stale && trial.isError && <p role="alert" className="form-error">{userErrorMessage(trial.error)}</p>}
      {result && (
        <section className="coord-results" aria-live="polite">
          {trial.data?.proposal && <RoutingResults plan={trial.data.proposal} name={name} fmt={fmt} />}
          <h3>{trial.data?.proposal ? t("routing.baseline") : t("coord.allocation")} · {unit}</h3>
          <dl className="insurance-limits">
            {totals.map((k) => <div key={k}><dt>{t(k === "stock" ? "coord.remaining" : "coord." + k)}</dt><dd>{fmt(String(result[k]))}</dd></div>)}
          </dl>
          {result.orders.map((r) => (
            <article key={r.producer_id}>
              <strong>{name(r.producer_id)} → {name(r.buyer_id)}</strong>
              <p>{t("coord.sale", {
                sold: r.sold, payment: fmt(r.payment), discount: fmt(r.discount), expense: fmt(r.expense),
                used: r.used, bought: r.bought, owned: r.owned,
              })}</p>
              {r.buy_gap + r.finance_gap + r.material_gap > 0 &&
                <p className="premium-warning">{t("coord.gaps", { ...r })}</p>}
            </article>
          ))}
          <div className="coverage-scroll">
            <table>
              <thead><tr><th>{t("reserve.member")}</th>
                {money.map((k) => <th key={k}>{t("coord." + k)}</th>)}
              </tr></thead>
              <tbody>
                {result.members.map((m) => (
                  <tr key={m.member_id}><th scope="row">{name(m.member_id)}</th>
                    {money.map((k) => <td key={k} data-title={t("coord." + k)}>{fmt(m[k])}</td>)}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p>{t("coord.balance")}</p>
        </section>
      )}
    </details>
  );
}
