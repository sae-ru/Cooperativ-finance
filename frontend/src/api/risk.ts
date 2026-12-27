import type { components } from "./schema";
import { commandHeaders, request } from "./admin";

export type RiskPolicy = components["schemas"]["PolicyResponse"];
export type LiquidityReport = components["schemas"]["LiquidityReport"];
export type LiquidityInput = components["schemas"]["LiquidityRequest"];
export type DemandRequest = components["schemas"]["DemandRequest"];
export type DemandReport = components["schemas"]["DemandReport"];
export type CycleRequest = components["schemas"]["CycleRequest"];
export type CycleReport = components["schemas"]["CycleReport"];
export const evaluateCycle = (policyId: string, payload: CycleRequest) =>
  request<CycleReport>("/api/v1/risk/policies/" + policyId + "/cycle", {
    method:"POST", body:JSON.stringify(payload), cache:"no-store",
  });
export type SupplyCatalog = components["schemas"]["SupplyCatalog"];
const demandPath = (policyId: string) => "/api/v1/risk/policies/" + policyId + "/demand";
export const getSupply = (policyId: string) =>
  request<SupplyCatalog>(demandPath(policyId), {cache:"no-store"});
export const evaluateDemand = (policyId: string, payload: DemandRequest) =>
  request<DemandReport>(demandPath(policyId), {method:"POST",body:JSON.stringify(payload),cache:"no-store"});

export function getLiquidity(policyId: string, scenario?: { days: number; weight: number; budget: string }) {
  const query = scenario ? "?horizon_days=" + scenario.days + "&weight_bps=" + scenario.weight
    + (scenario.budget ? "&common_budget=" + encodeURIComponent(scenario.budget) : "") : "";
  return request<LiquidityReport>("/api/v1/risk/policies/" + policyId + "/liquidity" + query,
    { cache: "no-store" });
}
export type ShareAccount = components["schemas"]["AccountResponse"];
export type ShareContribution = components["schemas"]["ContributionResponse"];
export type RelatedLink = components["schemas"]["RelatedLinkResponse"];
export type ExposureCommitment = components["schemas"]["CommitmentResponse"];
export type LiabilityCase = components["schemas"]["LiabilityResponse"];
export type CompensationTransfer = components["schemas"]["CompensationResponse"];
export type ExposurePreview = components["schemas"]["ExposurePreviewResponse"];
export type ShareContour = components["schemas"]["ShareContour"];
export type CommitmentType = components["schemas"]["CommitmentType"];
export type FaultClass = components["schemas"]["FaultClass"];

type CommandResult = { event_id: string; object_id: string; replayed: boolean };

export const getRiskPolicies = () => request<RiskPolicy[]>("/api/v1/risk/policies");
export const getShareAccounts = () => request<ShareAccount[]>("/api/v1/risk/accounts");
export const getShareContributions = (accountId: string) =>
  request<ShareContribution[]>(`/api/v1/risk/accounts/${accountId}/contributions`);
export const getRelatedLinks = () =>
  request<RelatedLink[]>("/api/v1/risk/related-links");
export const getExposureCommitments = () =>
  request<ExposureCommitment[]>("/api/v1/risk/commitments");
export const getLiabilityCases = () =>
  request<LiabilityCase[]>("/api/v1/risk/liability-cases");
export const getCompensations = () =>
  request<CompensationTransfer[]>("/api/v1/risk/compensations");

export const previewExposure = (payload: {
  account_id: string;
  policy_id: string;
  commitment_type: CommitmentType;
  amount_reserved: string;
  max_loss: string;
}) => request<ExposurePreview>("/api/v1/risk/exposure-previews", {
  method: "POST",
  body: JSON.stringify(payload),
});

export const proposeRiskPolicy = (payload: {
  liquidity?: LiquidityInput;
  trade_limits?: { debt: string; receivables: string; related_debt: string; related_receivables: string };
  cooperative_id: string;
  denomination: string;
  max_member_exposure: string;
  max_related_exposure: string;
  max_guarantee_chain_depth: number;
  protected_amount_rule: string;
  related_party_rule: string;
  approval_reference: string;
  evidence_ids: string[];
}) => request<CommandResult>("/api/v1/risk/policies", {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify(payload),
});

export const approveRiskPolicy = (policy: RiskPolicy, evidenceIds: string[]) =>
  request<CommandResult>(`/api/v1/risk/policies/${policy.id}/approval`, {
    method: "POST",
    headers: commandHeaders(),
    body: JSON.stringify({
      terms_hash: policy.terms_hash,
      expected_version: policy.version,
      evidence_ids: evidenceIds,
    }),
  });

export const openShareAccount = (payload: {
  policy_id: string;
  member_id: string;
  contour: ShareContour;
  opening_balance: string;
  protected_amount: string;
  source_reference: string;
  evidence_ids: string[];
}) => request<CommandResult>("/api/v1/risk/accounts", {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify(payload),
});

export const addShareContribution = (
  account: ShareAccount,
  payload: { amount: string; source_reference: string; evidence_ids: string[] },
) => request<CommandResult>(`/api/v1/risk/accounts/${account.id}/contributions`, {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify({ ...payload, expected_version: account.version }),
});

export const proposeRelatedLink = (payload: {
  cooperative_id: string;
  member_a_id: string;
  member_b_id: string;
  relation_type: "HOUSEHOLD" | "CONTROL" | "RELATED";
  source_statement: string;
  evidence_ids: string[];
}) => request<CommandResult>("/api/v1/risk/related-links", {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify(payload),
});

export const decideRelatedLink = (
  link: RelatedLink,
  approve: boolean,
  decisionNotes: string,
  evidenceIds: string[],
) => request<CommandResult>(`/api/v1/risk/related-links/${link.id}/decision`, {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify({
    approve,
    decision_notes: decisionNotes,
    evidence_ids: evidenceIds,
    expected_version: link.version,
  }),
});

export type ExposureProposal = {
  account_id: string;
  policy_id: string;
  commitment_type: CommitmentType;
  risk_type: string;
  risk_id: string;
  debtor_member_id: string | null;
  beneficiary_member_id: string | null;
  role_assignment_id: string | null;
  amount_reserved: string;
  max_loss: string;
  coverage_ratio: string;
  starts_at: string;
  expires_at: string;
  release_condition: string;
  trigger_conditions: string;
  exclusions: string;
};

export const proposeExposure = (payload: ExposureProposal) =>
  request<CommandResult>("/api/v1/risk/commitments", {
    method: "POST",
    headers: commandHeaders(),
    body: JSON.stringify(payload),
  });

export const acceptExposure = (commitment: ExposureCommitment) =>
  request<CommandResult>(`/api/v1/risk/commitments/${commitment.id}/acceptance`, {
    method: "POST",
    headers: commandHeaders(),
    body: JSON.stringify({
      terms_hash: commitment.terms_hash,
      expected_version: commitment.version,
    }),
  });

export const releaseExposure = (
  commitment: ExposureCommitment,
  reason: string,
  evidenceIds: string[],
) => request<CommandResult>(`/api/v1/risk/commitments/${commitment.id}/release`, {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify({
    reason,
    evidence_ids: evidenceIds,
    expected_version: commitment.version,
  }),
});

export const openLiabilityCase = (payload: {
  commitment_id: string;
  incident_reference: string;
  affected_amount: string;
  facts: string;
  causal_graph: Record<string, unknown>;
  evidence_ids: string[];
}) => request<CommandResult>("/api/v1/risk/liability-cases", {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify(payload),
});

export const assessLiabilityCase = (
  liabilityCase: LiabilityCase,
  payload: {
    fault_class: FaultClass;
    assessed_loss: string;
    rationale: string;
    appeal_until: string;
    evidence_ids: string[];
  },
) => request<CommandResult>(
  `/api/v1/risk/liability-cases/${liabilityCase.id}/assessment`,
  {
    method: "POST",
    headers: commandHeaders(),
    body: JSON.stringify({ ...payload, expected_version: liabilityCase.version }),
  },
);

export const authorizeCompensation = (
  liabilityCase: LiabilityCase,
  payload: {
    trust_case_id: string;
    trust_decision_id: string;
    destination_account_id: string;
    amount: string;
    rationale: string;
    evidence_ids: string[];
    expected_source_account_version: number;
    expected_destination_account_version: number;
    expected_commitment_version: number;
  },
) => request<CommandResult>(
  `/api/v1/risk/liability-cases/${liabilityCase.id}/compensations`,
  {
    method: "POST",
    headers: commandHeaders(),
    body: JSON.stringify({
      ...payload,
      expected_liability_version: liabilityCase.version,
    }),
  },
);

export const acceptCompensation = (transfer: CompensationTransfer) =>
  request<CommandResult>(`/api/v1/risk/compensations/${transfer.id}/acceptance`, {
    method: "POST",
    headers: commandHeaders(),
    body: JSON.stringify({ expected_version: transfer.version }),
  });

export const voidCompensation = (
  transfer: CompensationTransfer,
  reason: string,
  evidenceIds: string[],
) => request<CommandResult>(`/api/v1/risk/compensations/${transfer.id}/void`, {
  method: "POST",
  headers: commandHeaders(),
  body: JSON.stringify({
    reason,
    evidence_ids: evidenceIds,
    expected_version: transfer.version,
  }),
});

export type ReserveReport = components["schemas"]["ReserveReport"];
export type ReserveScenario = {
  waves: number;
  refill: string;
  freeze?: number;
  relapse?: number;
  workout_periods?: number;
  credit_bps?: number;
  counter_demand?: boolean;
  pause_credit?: boolean;
  cashless?: boolean;
};
export type ReserveProposal = components["schemas"]["ReserveProposal"];
export type ReserveDecision = components["schemas"]["ReserveDecision"];

const reservePath = (policy: string) => "/api/v1/risk/policies/" + policy + "/reserve";
export function getReserve(policyId: string, stops: string[], path?: ReserveScenario) {
  const query = new URLSearchParams();
  for (const id of stops) query.append("stop", id);
  if (path && stops.length) {
    query.set("waves", String(path.waves));
    query.set("refill", path.refill);
    if (path.freeze) {
      query.set("freeze", String(path.freeze));
      if (path.relapse) query.set("relapse", String(path.relapse));
      if (path.workout_periods) query.set("workout_periods", String(path.workout_periods));
      if (path.credit_bps !== undefined) query.set("credit_bps", String(path.credit_bps));
      if (path.counter_demand) query.set("counter_demand", "true");
      if (path.pause_credit) query.set("pause_credit", "true");
      if (path.cashless) query.set("cashless", "true");
    }
  }
  return request<ReserveReport>(reservePath(policyId) + (stops.length ? "?" + query : ""),
    { cache: "no-store" });
}

export const proposeReserve = (policyId: string, payload: ReserveProposal) =>
  request<CommandResult>(reservePath(policyId) + "/proposals", {
    method: "POST", headers: commandHeaders(), body: JSON.stringify(payload),
  });

export const decideReserve = (policyId: string, id: string, payload: ReserveDecision) =>
  request<CommandResult>(reservePath(policyId) + "/" + id + "/decision", {
    method: "POST", headers: commandHeaders(), body: JSON.stringify(payload),
  });
