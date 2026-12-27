import i18n from "../i18n";

type ApiErrorShape = {
  code: string;
  requestId?: string | null;
  status: number;
};

function asApiError(error: unknown): ApiErrorShape | null {
  if (typeof error !== "object" || error === null) return null;
  const candidate = error as Partial<ApiErrorShape>;
  if (typeof candidate.code !== "string" || typeof candidate.status !== "number") return null;
  return candidate as ApiErrorShape;
}

export function userErrorMessage(error: unknown, language?: string): string {
  const translate = (key: string): string =>
    language ? i18n.getFixedT(language)(key) : i18n.t(key);
  const apiError = asApiError(error);

  if (!apiError) {
    return error instanceof TypeError
      ? translate("errors.network")
      : translate("errors.generic");
  }

  const code = apiError.code.toUpperCase();
  const settlementErrors: Record<string, string> = {
    RISK_STAGES_INVALID:"restart.invalid",
    RISK_OUTLOOK_INVALID:"outlook.invalid",
    RISK_CONTINUITY_INVALID:"continuity.invalid",
    RISK_RESTART_INVALID:"restart.badEvent",
    RISK_CHAIN_INVALID:"chain.invalid",
    RISK_CYCLE_INVALID:"cycle.invalid",
    RISK_CYCLE_BALANCE:"cycle.balance",
    RISK_PRODUCTION_INVALID:"production.invalid",
    RISK_PRODUCTION_STALE:"production.stale",
    RISK_PRODUCTION_BASELINE_MATERIAL:"production.rawError",
    RISK_PRODUCTION_BASELINE_EQUIPMENT:"production.shiftError",
    RISK_PRODUCTION_BASELINE_WORKING_CAPITAL:"production.cashError",
    RISK_PRODUCTION_BASELINE_DEADLINE:"production.dayError",
    RISK_DEMAND_INVALID:"demand.invalid",
    RISK_DEMAND_STALE:"demand.stale",
    RISK_DEMAND_CAPACITY:"demand.capacityError",
    WORKOUT_INVALID:"errors.exchange.workout_invalid",
    WORKOUT_STALE:"errors.exchange.workout_stale",
    WORKOUT_INCONSISTENT:"errors.exchange.workout_inconsistent",
    RISK_TRADE_LIMITS_REQUIRED: "errors.risk.trade_limits_required",
    RISK_INSURANCE_INVALID: "insurance.invalid",
    RISK_INSURANCE_ALREADY_COVERED: "insurance.covered",
    RISK_RESTORATION_EVIDENCE: "insurance.proof",
    RISK_RESTORATION_EXCEEDS_DEBIT: "insurance.excess",
    RISK_RESERVE_INVALID: "reserve.invalid",
    RISK_RESERVE_STALE: "reserve.stale",
    RISK_RESERVE_EVIDENCE: "reserve.evidence",
    RISK_RESERVE_DUPLICATE: "reserve.duplicate",
    RISK_RESERVE_PENDING: "reserve.pending",
    RISK_RESERVE_CONFLICT: "reserve.conflict",
    RISK_RESERVE_TARGET: "reserve.excess",
    RISK_RESERVE_SCENARIO_INVALID: "reserve.badScenario",
    RISK_RESERVE_POLICY_REQUIRED: "reserve.noPolicy",
    RISK_RESERVE_RULES_REQUIRED: "reserve.noRules",
    RISK_RESERVE_INCONSISTENT: "reserve.inconsistent",
    RISK_TRADE_UNIT_INVALID: "reserve.unit",
    RISK_TRADE_LIQUIDITY_EXCEEDED: "liquidity.exceeded",
    RISK_LIQUIDITY_INCONSISTENT: "liquidity.inconsistent",
    RISK_LIQUIDITY_MEMBER_INVALID: "liquidity.invalidMember",
    RISK_LIQUIDITY_INVALID: "liquidity.invalid",
    RISK_LIQUIDITY_EXPIRED: "liquidity.expired",
    RISK_TRADE_DEBT_EXCEEDED: "errors.risk.trade_debt_exceeded",
    RISK_TRADE_RELATED_DEBT_EXCEEDED: "errors.risk.trade_related_debt_exceeded",
    RISK_TRADE_RECEIVABLES_EXCEEDED: "errors.risk.trade_receivables_exceeded",
    RISK_TRADE_RELATED_RECEIVABLES_EXCEEDED: "errors.risk.trade_related_receivables_exceeded",
    RISK_COMMITMENT_LIABILITY_PENDING: "errors.risk.commitment_liability_pending",
    RISK_COMMITMENT_COMPENSATION_PENDING: "errors.risk.commitment_compensation_pending",
    RISK_COVERAGE_INVALID: "errors.risk.coverage_invalid",
    RISK_COMPENSATION_PRIORITY_REQUIRED: "errors.risk.compensation_priority_required",
    RISK_COMPENSATION_ALLOCATION_MISMATCH: "errors.risk.compensation_allocation_mismatch",
    RISK_COMPENSATION_SHARED_LOSS_EXCEEDED: "errors.risk.compensation_shared_loss_exceeded",
    RISK_COMPENSATION_SHARED_LOSS_REVIEW_REQUIRED: "errors.risk.compensation_shared_loss_review_required",
    RISK_COMPENSATION_COMMITMENT_NOT_EXECUTABLE: "errors.risk.compensation_commitment_not_executable",
    PAYMENT_EXCEEDS_ACCEPTED_BALANCE: "errors.exchange.payment_exceeds_accepted_balance",
    PAYMENT_SCENARIO_INVALID: "payments.invalid",
    PAYMENT_BALANCE_MISMATCH: "payments.inconsistent",
    MAXIMUM_PER_OBLIGATION_INVALID: "errors.clearing.maximum_per_obligation_invalid",
    RATION_UNIT_NOT_REGISTERED: "errors.crisis.ration_unit_not_registered",
    RATION_STEP_INVALID: "errors.crisis.ration_step_invalid",
    RATION_QUEUE_INVALID: "errors.crisis.ration_queue_invalid",
    RATION_RULE_REAPPROVAL_REQUIRED: "errors.crisis.ration_rule_reapproval_required",
    RATIONING_NO_WHOLE_ALLOCATION: "errors.crisis.rationing_no_whole_allocation",
    RATIONING_PLAN_MISMATCH: "errors.crisis.rationing_plan_mismatch",
    RATIONING_INPUT_STALE: "errors.crisis.rationing_input_stale",
  };
  const settlementMessage = settlementErrors[code];
  if (settlementMessage) return translate(settlementMessage);

  if (
    code.startsWith("COMMAND_ASSURANCE_")
    || code.startsWith("CRITICAL_COMMAND_")
    || code.startsWith("ACTOR_")
  ) {
    return translate("errors.commandAssuranceFailed");
  }
  if (code === "RISK_COMPENSATION_DECISION_NOT_FINAL") {
    return translate("errors.compensationDecisionNotFinal");
  }
  if (
    code === "RISK_COMPENSATION_DECISION_SOURCE_MISMATCH"
    || code === "RISK_COMPENSATION_DECISION_LOSS_REQUIRED"
  ) {
    return translate("errors.compensationDecisionMismatch");
  }
  if (
    code === "RISK_COMPENSATION_AMOUNT_EXCEEDS_BOUND"
    || code === "RISK_COMPENSATION_ACCOUNT_AVAILABLE_EXCEEDED"
  ) {
    return translate("errors.compensationAmountExceeded");
  }
  if (
    code === "RISK_COMPENSATION_DESTINATION_NOT_PRIMARY"
    || code === "RISK_COMPENSATION_RECIPIENT_ACCOUNT_MISMATCH"
    || code === "RISK_COMPENSATION_DENOMINATION_MISMATCH"
  ) {
    return translate("errors.compensationDestinationInvalid");
  }
  if (
    code === "RISK_COMPENSATION_AUTHORIZER_NOT_INDEPENDENT"
    || code === "RISK_COMPENSATION_VOIDER_NOT_INDEPENDENT"
  ) {
    return translate("errors.compensationIndependentActor");
  }
  if (code === "RISK_COMPENSATION_RESERVATION_BROKEN") {
    return translate("errors.compensationReservationBroken");
  }

  if (code === "FULFILLMENT_SOURCE_REQUIRED") {
    return translate("errors.fulfillmentSourceRequired");
  }
  if (code === "FULFILLMENT_SOURCE_ALREADY_USED") {
    return translate("errors.fulfillmentSourceUsed");
  }
  if (code === "FULFILLMENT_SOURCE_AFTER_PERFORMANCE") {
    return translate("errors.fulfillmentSourceTiming");
  }
  if (
    code === "FULFILLMENT_SOURCE_NOT_COMPLETED"
    || code === "FULFILLMENT_SOURCE_MISMATCH"
    || code === "FULFILLMENT_SOURCE_BROKEN"
    || code === "PRODUCT_SUBJECT_REQUIRED"
    || code === "PRODUCT_NOT_AVAILABLE"
    || code === "PRODUCT_UNIT_MISMATCH"
  ) {
    return translate("errors.fulfillmentSourceInvalid");
  }
  if (code === "MEMBER_IMPORT_PREVIEW_STALE") {
    return translate("errors.memberImportPreviewStale");
  }
  if (code === "MEMBER_IMPORT_INDEPENDENT_REVIEW_REQUIRED") {
    return translate("errors.memberImportIndependentReview");
  }
  if (code === "MEMBER_DUPLICATE_REVIEW_REQUIRED") {
    return translate("errors.memberDuplicateReviewRequired");
  }
  if (code === "MEMBER_IDENTIFIER_EXISTS") {
    return translate("errors.memberIdentifierExists");
  }
  if (
    code.startsWith("MEMBER_IMPORT_")
    && (
      code.includes("FILE")
      || code.includes("CSV")
      || code.includes("HEADER")
      || code.includes("ROW")
    )
  ) {
    return translate("errors.memberImportInvalid");
  }
  if (code === "MEMBER_CONTINUITY_INDEPENDENT_REVIEW_REQUIRED") {
    return translate("errors.memberContinuityIndependentReview");
  }
  if (code === "MEMBER_CONTINUITY_CROSS_COOPERATIVE_UNSUPPORTED") {
    return translate("errors.memberContinuityCrossCooperative");
  }
  if (code === "MEMBER_CONTINUITY_EVIDENCE_INVALID") {
    return translate("errors.memberContinuityEvidence");
  }
  if (code === "PERMANENT_MEMBER_CONTINUITY_ROLE_REQUIRED") {
    return translate("errors.memberContinuityPermanentRole");
  }
  if (
    code === "MEMBER_CONTINUITY_CASE_NOT_PENDING" ||
    code === "MEMBER_CONTINUITY_CASE_ALREADY_PENDING" ||
    code === "MEMBER_CONTINUITY_CONFLICT" ||
    code === "MEMBER_CONTINUITY_SNAPSHOT_INVALID" ||
    code === "MEMBER_CONTINUITY_MEMBER_INELIGIBLE"
  ) {
    return translate("errors.memberContinuityBlocked");
  }
  if (code === "INDEPENDENT_CUSTODY_INVENTORY_REQUIRED") {
    return translate("errors.custodyContinuityIndependentInventory");
  }
  if (code === "INDEPENDENT_CUSTODY_APPROVER_REQUIRED") {
    return translate("errors.custodyContinuityIndependentApproval");
  }
  if (code === "CUSTODY_CONTINUITY_TARGET_REQUIRED") {
    return translate("errors.custodyContinuityTarget");
  }
  if (code === "LOT_CUSTODY_CONTINUITY_HELD") {
    return translate("errors.custodyContinuityHeld");
  }
  if (
    code === "CUSTODY_CONTINUITY_EVIDENCE_INVALID" ||
    code === "CUSTODY_CONTINUITY_EXPIRY_INVALID" ||
    code === "CUSTODY_CONTINUITY_PLACE_INVALID" ||
    code === "CUSTODY_CONTINUITY_CONDITION_INVALID"
  ) {
    return translate("errors.custodyContinuityEvidence");
  }
  if (
    code.startsWith("CUSTODY_CONTINUITY_") ||
    code.startsWith("CUSTODY_SOURCE_")
  ) {
    return translate("errors.custodyContinuityBlocked");
  }  if (code === "MEMBER_MERGE_INDEPENDENT_REVIEW_REQUIRED") {
    return translate("errors.memberMergeIndependentReview");
  }
  if (code === "MEMBER_MERGE_CROSS_COOPERATIVE_UNSUPPORTED") {
    return translate("errors.memberMergeCrossCooperative");
  }
  if (code === "MEMBER_MERGE_EVIDENCE_INVALID") {
    return translate("errors.memberMergeEvidence");
  }
  if (code === "PERMANENT_MEMBER_MERGE_ROLE_REQUIRED") {
    return translate("errors.memberMergePermanentRole");
  }
  if (
    code === "MEMBER_MERGE_CASE_NOT_PENDING"
    || code === "MEMBER_MERGE_CONFLICT"
    || code === "MEMBER_MERGE_VERSION_CONFLICT"
  ) {
    return translate("errors.memberMergeBlocked");
  }
  if (code === "SERVICE_INDEPENDENT_REVIEW_REQUIRED") {
    return translate("errors.serviceIndependentReview");
  }
  if (code === "SERVICE_NETWORK_ALLOWLIST_INVALID") {
    return translate("errors.serviceNetworkInvalid");
  }
  if (code === "SERVICE_SCOPES_INVALID" || code === "SERVICE_SCOPE_DENIED") {
    return translate("errors.serviceScopeInvalid");
  }
  if (code === "SERVICE_EXPIRY_INVALID") return translate("errors.serviceExpiryInvalid");
  if (code === "SERVICE_RATE_LIMIT_INVALID") return translate("errors.serviceRateInvalid");
  if (code === "SERVICE_REQUEST_EXPIRED") return translate("errors.serviceRequestExpired");
  if (code === "PERMANENT_SERVICE_CLIENT_ROLE_REQUIRED") {
    return translate("errors.serviceRoleRequired");
  }
  if (
    code === "SERVICE_CLIENT_INACTIVE"
    || code === "SERVICE_CLIENT_NOT_ACTIVE"
    || code === "SERVICE_CLIENT_REVOKED"
    || code === "SERVICE_CLIENT_EXPIRED"
  ) {
    return translate("errors.serviceClientInactive");
  }
  if (code === "STEP_UP_REQUIRED") return translate("errors.stepUpRequired");
  if (code === "TOTP_NOT_ENROLLED") return translate("errors.totpNotEnrolled");
  if (code === "TOTP_INVALID_OR_REPLAYED") return translate("errors.totpInvalid");
  if (code === "TOTP_TEMPORARILY_LOCKED") return translate("errors.totpLocked");
  if (code === "INDEPENDENT_APPROVAL_REQUIRED") {
    return translate("errors.independentApprovalRequired");
  }
  if (code === "PERSONAL_ACTOR_REQUIRED" || code === "PERMANENT_SECURITY_ROLE_REQUIRED") {
    return translate("errors.personalSecurityActorRequired");
  }
  if (code === "PERMANENT_ROLE_REQUIRED") {
    return translate("errors.permanentRoleRequired");
  }
  if (code.includes("AUTHORIZATION") || code.includes("DENIED") || apiError.status === 403) {
    return translate("errors.permissionDenied");
  }
  if (code.includes("AUTHENTICATION") || code.includes("CREDENTIAL")) {
    return translate("errors.authenticationFailed");
  }
  if (code.includes("AMOUNT") && code.includes("INVALID")) {
    return translate("errors.amountInvalid");
  }
  if (code.includes("QUANTITY") && code.includes("INVALID")) {
    return translate("errors.quantityInvalid");
  }
  if (code.includes("EVIDENCE") && code.includes("SIZE")) {
    return translate("errors.evidenceSizeInvalid");
  }
  if (code.includes("EVIDENCE") && code.includes("TYPE")) {
    return translate("errors.evidenceTypeInvalid");
  }
  if (code.includes("EVIDENCE") && code.includes("REQUIRED")) {
    return translate("errors.evidenceRequired");
  }
  if (apiError.status === 401) return translate("errors.sessionExpired");
  if (apiError.status === 404 || code.endsWith("_NOT_FOUND")) {
    return translate("errors.notFound");
  }
  if (apiError.status === 409 || code.includes("CONFLICT") || code.includes("ALREADY_EXISTS")) {
    return translate("errors.conflict");
  }
  if (apiError.status === 413) return translate("errors.evidenceSizeInvalid");
  if (apiError.status === 429 || code.includes("LIMIT_EXCEEDED")) {
    return translate("errors.limitExceeded");
  }
  if (apiError.status >= 500) return translate("errors.serverUnavailable");
  if (code.includes("INSUFFICIENT")) return translate("errors.insufficient");
  if (code.includes("EXPIRED")) return translate("errors.expired");
  if (code.includes("LOCKED") || code.includes("FROZEN")) return translate("errors.locked");
  if (code.endsWith("_REQUIRED")) return translate("errors.required");
  if (code.endsWith("_INVALID") || apiError.status === 422) {
    return translate("errors.invalidValue");
  }
  if (code.includes("UNAVAILABLE") || code.endsWith("_DOWN")) {
    return translate("errors.unavailable");
  }

  return translate("errors.generic");
}
