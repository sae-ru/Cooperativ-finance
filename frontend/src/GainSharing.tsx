import { useTranslation } from "react-i18next";
import type { JointReport, RoutingPlan } from "./api/risk";
import { decimalAdd, decimalIsPositive } from "./shared/decimal";

const settings = { pool_bps: 7500, protect_bps: 10000, reserve_lots: 2 };
const limits = { window: 6, insurance_bps: 2500, priority_bps: 5000 };

export function sharingInput(form: FormData) {
  return {
    pool_bps: Number(form.get("pool_bps")),
    protect_bps: Number(form.get("protect_bps")),
    reserve_lots: Number(form.get("reserve_lots")),
    ...(form.has("window") && { adaptive: {
      window: Number(form.get("window")),
      insurance_bps: Number(form.get("insurance_bps")),
      priority_bps: Number(form.get("priority_bps")),
    } }),
  };
}

export function SharingFields({ adaptive = false }: { adaptive?: boolean }) {
  const { t } = useTranslation();
  return (
    <>
      {adaptive && <p className="adaptive-terms">{t("adaptive.terms")}</p>}
      <div className="liquidity-fields premium-budget">
        {Object.entries(adaptive ? {...settings, ...limits} : settings).map(([k,v]) => (
          <label key={k}>{t((k in limits || (adaptive && k === "pool_bps") ? "adaptive." : "sharing.") + k)}
            <input required name={k} type="number" min={k === "window" ? 1 : 0}
              max={k === "window" ? 12 : k === "reserve_lots" ? 1000 : 10000} defaultValue={v} />
          </label>
        ))}
      </div>
    </>
  );
}

type Audit = NonNullable<JointReport["trials"][number]["audit"]>;
type Transfer = NonNullable<RoutingPlan["sharing"]>;
type Amounts = { [K in keyof Transfer]: number | string };
type Decision = { [K in keyof NonNullable<RoutingPlan["dynamic"]>]: number | string };
const targeted = ["insurance","buyer_support","maker_support"] as const;
const monthly = ["target","rate_bps","postponed","fund_gap","premium_room", ...targeted] as const;
const history = ["peak_target","minimum_rate_bps","maximum_rate_bps","postponed", ...targeted] as const;

const balance = ["opening", "margin", "contributed", "needed", "paid", "unpaid",
  "wallet_need", "wallet_gap", "dividends", "balance"] as const;

export function Settlement({value, dynamic, fmt}: {
  value: Amounts; dynamic?: Decision | null; fmt: (n: string) => string;
}) {
  const {t,i18n} = useTranslation();
  return (
    <section className="share-settlement">
      <dl className="liquidity-stats">
        {balance.map(k => (
          <div key={k} className={(k === "unpaid" || k === "wallet_gap") && decimalIsPositive(String(value[k])) ? "share-gap" : undefined}>
            <dt>{t("sharing." + k)}</dt><dd>{fmt(String(value[k]))}</dd>
          </div>
        ))}
      </dl>
      {dynamic && <dl className="liquidity-stats">
        {monthly.map(k => <div key={k}>
          <dt>{t("adaptive."+k)}</dt>
          <dd>{k === "rate_bps" || k === "postponed"
            ? Number(dynamic[k]).toLocaleString(i18n.language) : fmt(String(dynamic[k]))}</dd>
        </div>)}
      </dl>}
      <p>{t(dynamic ? "adaptive.ledger" : "sharing.ledger", {
        start:fmt(String(value.opening)), income:fmt(String(value.contributed)), paid:fmt(String(value.paid)),
        ...(dynamic && {insurance:fmt(String(dynamic.insurance)), buyers:fmt(String(dynamic.buyer_support)),
          makers:fmt(String(dynamic.maker_support))}),
        distributed:fmt(String(value.dividends)), end:fmt(String(value.balance)),
      })}</p>
      {decimalIsPositive(String(value.unpaid)) && <p className="premium-warning">{t("sharing.shortage")}</p>}
    </section>
  );
}

export function BenefitPlan({plan,fmt,name}: {
  plan: RoutingPlan; fmt:(value:string)=>string; name:(id:string)=>string;
}) {
  const { t } = useTranslation();
  if (!plan.sharing) return null;
  const personal = ["protected","contribution",...(plan.dynamic ? targeted : []),
    "compensation","dividend","unpaid","after"] as const;
  return (
    <section className="share-settlement">
      <h3>{t("sharing.after")}</h3>
      <Settlement value={plan.sharing} dynamic={plan.dynamic} fmt={fmt} />
      {plan.dynamic && <p>{t("adaptive.included")}</p>}
      <div className="coverage-scroll">
        <table>
          <thead><tr><th>{t("reserve.member")}</th>
            {personal.map(k=><th key={k}>{t("sharing."+k)}</th>)}
          </tr></thead>
          <tbody>
            {plan.members.map(m => {
              const line=m.sharing;
              if (!line) return null;
              return <tr key={m.member_id}>
                <th scope="row">{name(m.member_id)}</th>
                {personal.map(k => <td key={k} data-title={t("sharing."+k)}>
                  {fmt(k === "after" ? decimalAdd(m.delta,line.net) : line[k] ?? "0")}
                </td>)}
              </tr>;
            })}
          </tbody>
        </table>
      </div>
      <p>{t("sharing.liveNote")}</p>
    </section>
  );
}

const series = ["margin","contributed","paid","dividends","balance","unpaid_months","wallet_months","worst_wallet_gap"] as const;

export function BenefitAudit({audit,fmt}: {audit:Audit;fmt:(n:number)=>string}) {
  const {t}=useTranslation();
  const value=audit.sharing;
  if (!value) return null;
  const a = value.adaptive;
  const household = ["contribution",...(a ? targeted : []),"compensation","dividend","worst_wallet_gap","first_wallet_gap"] as const;
  return (
    <section className="share-settlement">
      <h3>{t("sharing.benefits")}</h3>
      <dl className="liquidity-stats">
        {series.map(k => (
          <div key={k} className={["unpaid_months","wallet_months","worst_wallet_gap"].includes(k) && value[k] ? "share-gap" : undefined}>
            <dt>{t("sharing."+k)}</dt><dd>{fmt(value[k])}</dd>
          </div>
        ))}
      </dl>
      {a && <>
        <dl className="liquidity-stats">
          {history.map(k => <div key={k}><dt>{t("adaptive."+k)}</dt><dd>{fmt(a[k])}</dd></div>)}
        </dl>
        <p>{t("adaptive.included")}</p>
      </>}
      <p>{t("sharing.evaluation")}</p>
      <details>
        <summary>{t("sharing.members")}</summary>
        <div className="coverage-scroll">
          <table>
            <thead><tr><th>{t("reserve.member")}</th>
              {household.map(k => <th key={k}>{t("sharing."+k)}</th>)}
            </tr></thead>
            <tbody>
              {audit.members.map(m => {
                const line=m.sharing;
                if (!line) return null;
                return <tr key={m.role + m.number} className={line.worst_wallet_gap ? "routing-breach" : undefined}>
                  <th scope="row">{t("routing." + m.role, {number:m.number})}</th>
                  {household.map(k => <td key={k} data-title={t("sharing."+k)}>{line[k]==null ? "—" : fmt(line[k])}</td>)}
                </tr>;
              })}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  );
}
