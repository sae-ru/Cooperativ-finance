import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { Cooperative, Principal } from "./api/admin";
import { uploadEvidence, type InventoryMember } from "./api/inventory";
import {
  addShareContribution,
  decideInsurance,
  getInsurance,
  proposeInsurance,
  type InsuranceReport,
  type InsuranceProposal,
  type ShareAccount,
  type RiskPolicy,
} from "./api/risk";
import { InsuranceSeries } from "./InsuranceSeries";
import { FundingAdvice } from "./InsurancePremiums";
import { canSeeLiquidity } from "./LiquidityPanel";
import { Proof, ProofForm } from "./ReservePanel";
import { userErrorMessage } from "./shared/api-error";
import { formatDecimal, decimalSubtract } from "./shared/decimal";
import { formatLocalDateTime } from "./shared/date-time";

type Props = {
  principal: Principal;
  members: InventoryMember[];
  policies: RiskPolicy[];
  cooperatives: Cooperative[];
  accounts: ShareAccount[];
};
type Entry = InsuranceReport["entries"][number];
type Action =
  | Omit<InsuranceProposal, "evidence_id">
  | { entry: Entry; approve: boolean }
  | { account: ShareAccount; amount: string; reference: string };
const decimal = (form: FormData, key: string) => String(form.get(key)).trim().replace(",", ".");
const field = {
  inputMode: "decimal" as const,
  pattern: "[0-9]+([.,][0-9]+)?",
  maxLength: 39,
  required: true,
};
const limits = ["target", "floor", "deductible", "share_bps", "claim_limit", "group_limit", "cap_bps", "reserve_bps"] as const;

export function InsurancePanel({ principal, members, policies, cooperatives, accounts }: Props) {
  const { t } = useTranslation();
  const [choice, select] = useState("");
  const active = policies.filter(
    (p) => p.status === "ACTIVE" && canSeeLiquidity(principal, p.cooperative_id),
  );
  const policy = active.find((p) => p.id === choice) ?? active[0];
  if (!policy) return <p className="state">{t("reserve.noPolicy")}</p>;
  return (
    <section className="panel liquidity-panel reserve-panel insurance-panel">
      <div className="panel-heading">
        <h2>{t("insurance.title")}</h2>
        <label>
          {t("liquidity.scope")}
          <select value={policy.id} onChange={(e) => select(e.target.value)}>
            {active.map((p) => (
              <option key={p.id} value={p.id}>
                {cooperatives.find((c) => c.id === p.cooperative_id)?.name ?? p.cooperative_id}
                {" · "}
                {p.denomination} · v{p.policy_version}
              </option>
            ))}
          </select>
        </label>
      </div>
      <div className="liquidity-review" key={policy.id}>
        <p className="liquidity-mode">{t("insurance.purpose")}</p>
        <InsuranceSeries policy={policy.id} />
        <Fund
          policy={policy}
          members={members.filter((m) => m.cooperative_id === policy.cooperative_id)}
          principal={principal}
          accounts={accounts}
        />
      </div>
    </section>
  );
}

function Fund({
  principal,
  policy,
  members,
  accounts,
}: Pick<Props, "principal" | "members" | "accounts"> & { policy: RiskPolicy }) {
  const { t, i18n } = useTranslation();
  const client = useQueryClient();
  const query = useQuery({
    queryKey: ["risk", "insurance", principal.user_id, policy.id],
    queryFn: () => getInsurance(policy.id),
    retry: false,
    gcTime: 0,
    refetchInterval: 60_000,
  });
  const write = useMutation({
    mutationFn: async ({ action, file }: { action: Action; file: File }) => {
      if ("account" in action) {
        const proof = await uploadEvidence(policy.cooperative_id, file, "RISK_SHARE_CONTRIBUTION");
        await addShareContribution(action.account, {
          restore_only: true,
          amount: action.amount,
          source_reference: action.reference,
          evidence_ids: [proof],
        });
        return;
      }
      const evidence_id = await uploadEvidence(policy.cooperative_id, file, "RISK_RESERVE");
      if ("entry" in action) {
        await decideInsurance(policy.id, action.entry.id, {
          evidence_id,
          proposal_hash: action.entry.proposal_hash,
          approve: action.approve,
        });
      } else {
        await proposeInsurance(policy.id, { ...action, evidence_id });
      }
    },
    onSuccess: () => client.invalidateQueries({ queryKey: ["risk"] }),
  });
  const controls = {
    busy: write.isPending || query.isFetching,
    send: (action: Action, file: File) => write.mutateAsync({ action, file }),
  };
  const can = (role: string) =>
    principal.member_id &&
    principal.roles.some((g) => g.role === role && g.cooperative_id === policy.cooperative_id);
  const propose = can("COOPERATIVE_ADMIN");
  const review = can("RISK_ADMIN");
  const fmt = (v: string) => formatDecimal(v, i18n.language, { maximumFractionDigits: 12 });
  const name = (id: string) => members.find((m) => m.member_id === id)?.display_name ?? id;
  const reference = (
    <label>
      {t("reserve.ref")}
      <input name="reference" required minLength={3} maxLength={160} />
    </label>
  );
  const amount = (
    <label>
      {t("reserve.amount")}
      <input {...field} name="amount" />
    </label>
  );
  const summary = (rules: NonNullable<InsuranceReport["rules"]>) => (
    <dl className="insurance-limits">
      {limits.map((k) => (
        <div key={k}>
          <dt>{t(k === "reserve_bps" ? "forecast.reserve_bps" : k === "cap_bps" ? "premium.cap_bps" : "insurance." + k)}</dt>
          <dd>{rules[k] == null ? t("premium.legacy") : fmt(String(rules[k]))}</dd>
        </div>
      ))}
    </dl>
  );
  const data = query.data;
  if (query.isError)
    return (
      <p className="form-error" role="alert">
        {userErrorMessage(query.error)}
        <button className="secondary-button" onClick={() => void query.refetch()}>
          {t("payments.run")}
        </button>
      </p>
    );
  if (!data) return <p role="status">{t("common.loading")}</p>;
  const { rules } = data;
  const columns = ["residual", "paid", "held", "amount", "remaining"] as const;
  const preparable = accounts.filter((a) => a.status === "ACTIVE" && data.depleted[a.id]);
  return (
    <>
      <dl className="liquidity-stats">
        {(["contributions", "paid", "held", "balance", "available", "allocated"] as const).map((k) => (
          <div key={k}>
            <dt>
              {t(
                k === "contributions"
                  ? "reserve.contributed"
                  : k === "allocated"
                    ? "insurance.allocated"
                    : "reserve." + k,
              )}
            </dt>
            <dd>{fmt(data[k])}</dd>
          </div>
        ))}
      </dl>
      {data.funding && <FundingAdvice policy={policy.id} plan={data.funding} fmt={fmt} name={name} unit={data.unit} />}
      <section className="liquidity-cash">
        <h3>
          {t("insurance.rules")} · {data.unit}
        </h3>
        {rules ? summary(rules) : <p>{t("insurance.noRules")}</p>}
        <p>{t("insurance.basis")}</p>
        {propose && !data.holds.length && (
          <details>
            <summary>{t("reserve.submitRULES")}</summary>
            <ProofForm<Action>
              controls={controls}
              label={t("reserve.submitRULES")}
              build={(f) => ({
                operation: "RULES",
                rules: {
                  target: decimal(f, "target"),
                  floor: decimal(f, "floor"),
                  deductible: decimal(f, "deductible"),
                  share_bps: Number(f.get("share_bps")),
                  cap_bps: Number(f.get("cap_bps")),
                  reserve_bps: Number(f.get("reserve_bps")),
                  claim_limit: decimal(f, "claim_limit"),
                  group_limit: decimal(f, "group_limit"),
                },
              })}
            >
              <p>{t("premium.terms")} {t("forecast.terms")}</p>
              {limits.map((k) => (
                <label key={k}>
                  {t(k === "reserve_bps" ? "forecast.reserve_bps" : k === "cap_bps" ? "premium.cap_bps" : "insurance." + k)}
                  {k === "share_bps" || k === "cap_bps" || k === "reserve_bps" ? (
                    <input type="number" name={k} min={k === "share_bps" ? 1 : 0} max={10000} required
                      defaultValue={rules?.[k] ?? (k === "share_bps" ? undefined : 2500)} />
                  ) : (
                    <input {...field} name={k} defaultValue={rules?.[k]} />
                  )}
                </label>
              ))}
            </ProofForm>
          </details>
        )}
      </section>
      <section className="liquidity-cash">
        <h3>{t("insurance.claims")}</h3>
        {data.deferred > 0 && <p>{t("insurance.deferred", { count: data.deferred })}</p>}
        {data.claims.length === 0 ? (
          <p>{t("insurance.none")}</p>
        ) : (
          <div className="coverage-scroll">
            <table>
              <thead>
                <tr>
                  <th>{t("reserve.member")}</th>
                  {columns.map((k) => (
                    <th key={k}>{t("insurance." + k)}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.claims.map((c) => (
                  <tr key={c.risk_id}>
                    <th scope="row">
                      {name(c.member_id)}
                      <small>{c.reference}</small>
                    </th>
                    {columns.map((k) => (
                      <td key={k} data-title={t("insurance." + k)}>
                        {fmt(
                          k === "remaining" ? decimalSubtract(c.residual, c.paid, c.held, c.amount) : c[k],
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {propose && data.snapshot_hash && (
          <ProofForm<Action>
            controls={controls}
            key={data.snapshot_hash}
            label={t("insurance.allocate")}
            build={() => ({ operation: "ALLOCATE", snapshot_hash: data.snapshot_hash })}
          />
        )}
        {data.holds.map((h) => (
          <article key={h.allocation_id + h.member_id}>
            <b>
              {name(h.member_id)} · {fmt(h.amount)} {data.unit}
            </b>
            <small> · {h.allocation_id}</small>
            {propose &&
              (["PAY", "RELEASE"] as const).map((op) => (
                <details key={op}>
                  <summary>{t("reserve." + op)}</summary>
                  <ProofForm<Action>
                    controls={controls}
                    label={t("reserve.submit" + op)}
                    build={(f) => ({
                      operation: op,
                      allocation_id: h.allocation_id,
                      member_id: h.member_id,
                      ...(op === "PAY" ? { reference: String(f.get("reference")) } : {}),
                    })}
                  >
                    {op === "PAY" && reference}
                  </ProofForm>
                </details>
              ))}
          </article>
        ))}
      </section>
      {rules && propose && (
        <details className="liquidity-cash">
          <summary>{t("reserve.funding")}</summary>
          <ProofForm<Action>
            controls={controls}
            label={t("reserve.submitFUND")}
            build={(f) => ({
              operation: "FUND",
              member_id: String(f.get("member")),
              reference: String(f.get("reference")),
              amount: decimal(f, "amount"),
            })}
          >
            <label>
              {t("reserve.member")}
              <select required name="member" defaultValue="">
                <option value="">—</option>
                {data.members.map((m) => (
                  <option key={m} value={m}>
                    {name(m)}
                  </option>
                ))}
              </select>
            </label>
            {amount}
            {reference}
          </ProofForm>
        </details>
      )}
      {preparable.length > 0 && (
        <section className="liquidity-cash">
          <h3>{t("insurance.depleted")}</h3>
          <p>{t("insurance.restoreHelp")}</p>
          {preparable.map((account) => (
            <article key={account.id + ":" + account.version}>
              <b>
                {name(account.member_id)} · {t("insurance." + account.contour)} ·{" "}
                {fmt(data.depleted[account.id] ?? "0")} {data.unit}
              </b>
              {(review || propose) && (
                <ProofForm<Action>
                  controls={controls}
                  label={t("insurance.restore")}
                  build={(f) => ({
                    account,
                    amount: decimal(f, "amount"),
                    reference: String(f.get("reference")),
                  })}
                >
                  {amount}
                  {reference}
                </ProofForm>
              )}
            </article>
          ))}
        </section>
      )}
      {data.entries.length > 0 && (
        <section className="liquidity-cash">
          <h3>{t("insurance.journal")}</h3>
          {data.entries.map((entry) => {
            const { terms } = entry;
            const stale = terms.operation === "ALLOCATE" && terms.snapshot_hash !== data.snapshot_hash;
            return (
              <details key={entry.id} open={entry.status === "PENDING"}>
                <summary>
                  {t("reserve." + terms.operation)} · {t("reserve." + entry.status)}
                  {terms.member_id && " · " + name(terms.member_id)}
                  {terms.operation !== "RULES" && " · " + fmt(terms.amount) + " " + data.unit}
                </summary>
                <p>
                  {formatLocalDateTime(entry.proposed_at)} · {name(entry.proposer_id)}
                  {entry.reviewer_id && " → " + name(entry.reviewer_id)}
                </p>
                {terms.insurance_rules && summary(terms.insurance_rules)}
                {terms.grants?.map((g) => (
                  <p key={g.member_id}>
                    {name(g.member_id)} · {fmt(g.amount)} ·{" "}
                    {Object.entries(g.sources)
                      .map(
                        ([id, n]) =>
                          (data.claims.find((c) => c.risk_id === id)?.reference ?? id) + " (" + fmt(n) + ")",
                      )
                      .join(", ")}
                  </p>
                ))}
                {terms.allocation_id && (
                  <p>
                    {t("reserve.ALLOCATE")} · {terms.allocation_id}
                  </p>
                )}
                {terms.reference_hash && (
                  <p>
                    {t("reserve.refHash")} · {terms.reference_hash}
                  </p>
                )}
                <p>
                  {entry.id} · {entry.proposal_hash}
                </p>
                <div className="reserve-actions">
                  <Proof id={entry.evidence_id} label={t("reserve.basis")} />
                  {entry.decision_evidence_id && (
                    <Proof id={entry.decision_evidence_id} label={t("reserve.reviewDoc")} />
                  )}
                </div>
                {entry.status === "PENDING" && review && entry.proposer_id !== principal.member_id && (
                  <ProofForm<Action>
                    controls={controls}
                    label={t("reserve.decide")}
                    build={(f) => ({ entry, approve: f.get("decision") === "approve" })}
                  >
                    {stale && <p className="form-error">{t("reserve.stale")}</p>}
                    <label>
                      {t("reserve.decision")}
                      <select name="decision" defaultValue="" required>
                        <option value="">—</option>
                        {!stale && <option value="approve">{t("reserve.approve")}</option>}
                        <option value="reject">{t("reserve.reject")}</option>
                      </select>
                    </label>
                  </ProofForm>
                )}
              </details>
            );
          })}
        </section>
      )}
    </>
  );
}
