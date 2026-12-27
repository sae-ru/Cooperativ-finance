import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type { CoordinationRequest, RoutingPlan, RoutingRequest } from "./api/risk";
import { BenefitPlan, SharingFields, sharingInput } from "./GainSharing";
import { decimalIsPositive } from "./shared/decimal";

const charges = { storage_cost: "1", transfer_price: "2", freight: "1" };

export function readRouting(form: FormData, base: CoordinationRequest): RoutingRequest | string {
  const text = (key: string) => String(form.get(key)).trim().replace(",", ".");
  const num = (key: string) => Number(form.get(key));
  const sources = form.getAll("offer").map(id => ({
    member_id: text("owner"+id), idle_stock: num("idle"+id), release: num("release"+id),
    capacity: num("capacity"+id), loss_limit: text("limit"+id),
  }));
  const links = form.getAll("edge").map(id => ({
    source_id: text("source"+id), producer_id: text("target"+id),
    transfer: form.has("transfer"+id), substitute: form.has("substitute"+id),
  }));
  const owners = new Set(sources.map(o => o.member_id));
  const orders = new Map(base.orders.map(o => [o.producer_id, o]));
  if (owners.size !== sources.length || sources.some(o => orders.has(o.member_id) && o.idle_stock)) {
    return "routing.ownerError";
  }
  if (sources.reduce((n, o) => n + o.idle_stock, 0) + base.orders.reduce((n, o) => n + o.owned, 0) > base.storage) {
    return "coord.stockError";
  }
  if (new Set(links.map(e => e.source_id + ":" + e.producer_id)).size !== links.length ||
      links.some(e => !owners.has(e.source_id) || !orders.has(e.producer_id) ||
        e.source_id === e.producer_id || e.source_id === orders.get(e.producer_id)?.buyer_id ||
        !(e.transfer || e.substitute))) {
    return "routing.linkError";
  }
  return { ...base, sources, links, ...(form.has("sharing") && { sharing: sharingInput(form) }), storage_cost: text("storage_cost"),
    transfer_price: text("transfer_price"), freight: text("freight") };
}

export function RoutingFields({options, count, reset}: {
  options: ReactNode; count: number; reset: () => void;
}) {
  const { t } = useTranslation();
  const [sharing, setSharing] = useState(false);
  const [adaptive, setAdaptive] = useState(false);
  const [offers, setOffers] = useState<number[]>([]);
  const [links, setLinks] = useState<number[]>([]);
  function member(label: string, name: string) {
    return <label>{t("routing." + label)}
      <select name={name} required defaultValue="">
        <option value="" disabled>{t("routing.select")}</option>{options}
      </select>
    </label>;
  }
  function money(label: string, name: string, value: string) {
    return <label key={name}>{t("routing." + label)}
      <input required name={name} defaultValue={value} maxLength={39} inputMode="decimal" pattern="[0-9]+([.,][0-9]+)?" />
    </label>;
  }
  return (
    <div className="routing-fields">
      <p>{t("routing.terms")}</p>
      <div className="liquidity-fields">{Object.entries(charges).map(([k,v]) => money(k,k,v))}</div>
      <label className="reserve-check">
        <input name="sharing" type="checkbox" checked={sharing} onChange={event => {
          setSharing(event.target.checked);
          setAdaptive(false);
        }} />
        {t("sharing.live")}
      </label>
      {sharing && <>
        <label className="reserve-check">
          <input type="checkbox" checked={adaptive} onChange={event => setAdaptive(event.target.checked)} />
          {t("adaptive.title")}
        </label>
        {!adaptive && <p>{t("sharing.terms")}</p>}
        <SharingFields adaptive={adaptive} />
      </>}
      <p>{t("routing.offers")}</p>
      {offers.map(id => (
        <div key={id} className="liquidity-fields coord-line">
          <input type="hidden" name="offer" value={id} />
          {member("owner","owner"+id)}
          {["idle", "release", "capacity"].map(k => (
            <label key={k}>{t("routing." + k)}
              <input required type="number" name={k+id} min={0} max={1000000} defaultValue={0} />
            </label>
          ))}
          {money("loss_limit","limit"+id,"0")}
          <button type="button" onClick={() => {
            reset(); setOffers(offers.filter(o => o !== id));
          }}>{t("routing.removeOffer")}</button>
        </div>
      ))}
      <button type="button" disabled={offers.length >= Math.min(count,100)} onClick={() => {
        reset(); setOffers([...offers, Math.max(0,...offers)+1]);
      }}>{t("routing.addOffer")}</button>
      <p>{t("routing.links")}</p>
      {links.map(id => (
        <div key={id} className="liquidity-fields coord-line">
          <input type="hidden" name="edge" value={id} />
          {member("source","source"+id)}
          {member("target","target"+id)}
          {["transfer", "substitute"].map(k => (
            <label className="reserve-check" key={k}>
              <input type="checkbox" name={k+id} />{t("routing." + k)}
            </label>
          ))}
          <button type="button" onClick={() => {
            reset(); setLinks(links.filter(o => o !== id));
          }}>{t("routing.removeLink")}</button>
        </div>
      ))}
      <button type="button" disabled={count < 3 || !offers.length || links.length >= 32} onClick={() => {
        reset(); setLinks([...links, Math.max(0,...links)+1]);
      }}>{t("routing.addLink")}</button>
    </div>
  );
}

const outcomes = ["locked", "owned", "spent", "received", "paid", "unpaid", "free_after", "delta", "loss", "limit"] as const;

export function RoutingResults({plan, name, fmt}: {
  plan: RoutingPlan; name: (id: string) => string; fmt: (value: string) => string;
}) {
  const { t } = useTranslation();
  return (
    <section className="routing-results">
      <h3>{t("routing.proposal")}</h3>
      <p>{t("routing.summary", {filled: plan.filled, produced: plan.produced, unrestricted: plan.unrestricted})}</p>
      {(!plan.optimal || !plan.unrestricted_optimal) && <p className="premium-warning">{t("routing.cutoff")}</p>}
      <dl className="insurance-limits">
        {(["transferred","replaced","spot_used","storage_before","storage","freight"] as const).map(k => (
          <div key={k}><dt>{t("routing." + (k === "freight" ? "freightTotal" : k))}</dt><dd>{fmt(String(plan[k]))}</dd></div>
        ))}
      </dl>
      {decimalIsPositive(plan.unpaid) && <p className="premium-warning">{t("routing.unfunded",{amount:fmt(plan.unpaid)})}</p>}
      {plan.moves.map(m => (
        <article key={m.kind + m.source + m.producer}>
          <strong>{t("routing." + m.kind, {lots: m.lots})}</strong>
          <p>{t(m.kind === "TRANSFER" ? "routing.transferLine" : "routing.replaceLine", {
            source: name(m.source), producer: name(m.producer), buyer: name(m.buyer),
          })}</p>
        </article>
      ))}
      <div className="coverage-scroll">
        <table>
          <thead><tr><th>{t("reserve.member")}</th>
            {outcomes.map(k => <th key={k}>{t("routing." + k)}</th>)}
          </tr></thead>
          <tbody>
            {plan.members.map(m => (
              <tr key={m.member_id}><th scope="row">{name(m.member_id)}</th>
                {outcomes.map(k => <td key={k} data-title={t("routing." + k)}>{fmt(String(m[k]))}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <p>{t("routing.balance")}</p>
      <BenefitPlan plan={plan} name={name} fmt={fmt} />
    </section>
  );
}
