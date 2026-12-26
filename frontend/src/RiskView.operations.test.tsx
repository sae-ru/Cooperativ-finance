import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { AdminApiError, type Principal } from "./api/admin";
import {
  addShareContribution,
  assessLiabilityCase,
  decideRelatedLink,
  getCompensations,
  getExposureCommitments,
  getLiabilityCases,
  getLiquidity,
  getReserve, proposeReserve, decideReserve, type ReserveReport,
  getRelatedLinks,
  getRiskPolicies,
  getShareAccounts,
  getShareContributions,
  openLiabilityCase,
  openShareAccount,
  proposeRelatedLink,
  proposeRiskPolicy,
  releaseExposure,
  type ExposureCommitment,
  type LiabilityCase,
  type RelatedLink,
  type RiskPolicy,
  type ShareAccount,
} from "./api/risk";
import RiskView from "./RiskView";
import i18n from "./i18n";

vi.mock("./api/admin", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/admin")>();
  return { ...actual, getCooperatives: vi.fn() };
});

vi.mock("./api/inventory", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/inventory")>();
  return {
    ...actual,
    getInventoryMembers: vi.fn(),
    uploadEvidence: vi.fn(),
  };
});

vi.mock("./api/risk", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/risk")>();
  return {
    ...actual,
    getRiskPolicies: vi.fn(),
    getLiquidity: vi.fn(),
    getReserve: vi.fn(), proposeReserve: vi.fn(), decideReserve: vi.fn(),
    getShareAccounts: vi.fn(),
    getShareContributions: vi.fn(),
    getRelatedLinks: vi.fn(),
    getExposureCommitments: vi.fn(),
    getLiabilityCases: vi.fn(),
    getCompensations: vi.fn(),
    previewExposure: vi.fn(),
    proposeRiskPolicy: vi.fn(),
    approveRiskPolicy: vi.fn(),
    openShareAccount: vi.fn(),
    addShareContribution: vi.fn(),
    proposeRelatedLink: vi.fn(),
    decideRelatedLink: vi.fn(),
    proposeExposure: vi.fn(),
    acceptExposure: vi.fn(),
    releaseExposure: vi.fn(),
    openLiabilityCase: vi.fn(),
    assessLiabilityCase: vi.fn(),
  };
});

vi.mock("./api/trust", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./api/trust")>();
  return {
    ...actual,
    getTrustCases: vi.fn(),
  };
});

const cooperativeId = "10000000-0000-4000-8000-000000000011";
const ownerId = "10000000-0000-4000-8000-000000000012";
const operatorId = "10000000-0000-4000-8000-000000000013";
const reviewerId = "10000000-0000-4000-8000-000000000014";
const evidenceId = "10000000-0000-4000-8000-000000000015";

const policy = {
  id: "20000000-0000-4000-8000-000000000011",
  cooperative_id: cooperativeId,
  policy_version: 2,
  denomination: "SHARE",
  max_member_exposure: "100.000000000000",
  max_related_exposure: "160.000000000000",
  max_guarantee_chain_depth: 3,
  terms_hash: `sha256:${"c".repeat(64)}`,
  terms_payload: {},
  status: "ACTIVE",
  proposed_by_member_id: operatorId,
  proposed_event_id: "20000000-0000-4000-8000-000000000012",
  approved_by_member_id: reviewerId,
  approved_event_id: "20000000-0000-4000-8000-000000000013",
  created_at: "2026-07-20T10:00:00Z",
  approved_at: "2026-07-20T10:10:00Z",
  version: 2,
} as RiskPolicy;

const account = {
  id: "30000000-0000-4000-8000-000000000011",
  cooperative_id: cooperativeId,
  member_id: ownerId,
  opening_policy_id: policy.id,
  contour: "GUARANTEE",
  denomination: "SHARE",
  balance: "100.000000000000",
  protected_amount: "20.000000000000",
  executed_not_settled: "0.000000000000",
  status: "ACTIVE",
  created_event_id: "30000000-0000-4000-8000-000000000012",
  last_event_id: "30000000-0000-4000-8000-000000000012",
  created_at: "2026-07-20T10:00:00Z",
  updated_at: "2026-07-20T10:00:00Z",
  version: 2,
} as ShareAccount;

const activeCommitment = {
  id: "40000000-0000-4000-8000-000000000011",
  cooperative_id: cooperativeId,
  policy_id: policy.id,
  account_id: account.id,
  owner_member_id: ownerId,
  commitment_type: "DIRECT_OBLIGATION",
  risk_type: "DELIVERY",
  risk_id: "40000000-0000-4000-8000-000000000012",
  debtor_member_id: ownerId,
  beneficiary_member_id: null,
  role_assignment_id: null,
  amount_reserved: "30.000000000000",
  max_loss: "25.000000000000",
  coverage_ratio: "0.833333",
  starts_at: "2026-07-20T10:00:00Z",
  expires_at: "2027-07-20T10:00:00Z",
  release_condition: "Verified completion.",
  trigger_conditions: "Documented default.",
  exclusions: "Protected shares.",
  terms_hash: `sha256:${"d".repeat(64)}`,
  terms_payload: {},
  status: "ACTIVE",
  proposed_by_member_id: operatorId,
  proposed_event_id: "40000000-0000-4000-8000-000000000013",
  accepted_by_user_id: "40000000-0000-4000-8000-000000000014",
  accepted_event_id: "40000000-0000-4000-8000-000000000015",
  released_event_id: null,
  release_reason: null,
  created_at: "2026-07-20T10:00:00Z",
  accepted_at: "2026-07-20T10:20:00Z",
  released_at: null,
  version: 2,
} as ExposureCommitment;

const relatedLink = {
  id: "50000000-0000-4000-8000-000000000011",
  cooperative_id: cooperativeId,
  member_a_id: operatorId,
  member_b_id: reviewerId,
  relation_type: "CONTROL",
  source_statement: "Documented common control.",
  status: "PROPOSED",
  proposed_by_member_id: operatorId,
  proposed_event_id: "50000000-0000-4000-8000-000000000012",
  decided_by_member_id: null,
  decision_event_id: null,
  created_at: "2026-07-20T10:00:00Z",
  decided_at: null,
  version: 1,
} as RelatedLink;

const liabilityCase = {
  id: "60000000-0000-4000-8000-000000000011",
  cooperative_id: cooperativeId,
  commitment_id: activeCommitment.id,
  incident_reference: "INCIDENT-OLD",
  responsible_member_id: ownerId,
  affected_amount: "12.000000000000",
  facts: "Delivery was not completed.",
  causal_graph: { cause: "default", effect: "loss" },
  status: "OPEN",
  opened_by_member_id: operatorId,
  opened_event_id: "60000000-0000-4000-8000-000000000012",
  fault_class: null,
  assessed_loss: null,
  coverage_summary: null,
  assessment_rationale: null,
  assessed_by_member_id: null,
  assessed_event_id: null,
  appeal_until: null,
  created_at: "2026-07-20T10:00:00Z",
  assessed_at: null,
  version: 1,
} as LiabilityCase;

const commandResult = { event_id: "event-result", object_id: "object-result", replayed: false };

function scopedPrincipal(role: "COOPERATIVE_ADMIN" | "RISK_ADMIN", memberId = operatorId): Principal {
  return {
    user_id: "70000000-0000-4000-8000-000000000011",
    login: "operator",
    member_id: memberId,
    must_change_password: false,
    roles: [{
      assignment_id: "70000000-0000-4000-8000-000000000012",
      role,
      cooperative_id: cooperativeId,
    }],
  };
}

function renderView(principal: Principal) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <RiskView principal={principal} />
    </QueryClientProvider>,
  );
}

describe("RiskView operational commands", () => {
  beforeEach(async () => {
    vi.clearAllMocks();
    await i18n.changeLanguage("ru");
    const admin = await import("./api/admin");
    const inventory = await import("./api/inventory");
    const trust = await import("./api/trust");
    vi.mocked(admin.getCooperatives).mockResolvedValue([
      { id: cooperativeId, code: "DEMO", name: "Demo", status: "ACTIVE", created_at: "2026-07-20T00:00:00Z", updated_at: "2026-07-20T00:00:00Z", version: 1 },
    ]);
    vi.mocked(inventory.getInventoryMembers).mockResolvedValue([
      { member_id: ownerId, cooperative_id: cooperativeId, display_name: "Владелец", member_number: "M-1" },
      { member_id: operatorId, cooperative_id: cooperativeId, display_name: "Оператор", member_number: "M-2" },
      { member_id: reviewerId, cooperative_id: cooperativeId, display_name: "Проверяющий", member_number: "M-3" },
    ]);
    vi.mocked(inventory.uploadEvidence).mockResolvedValue(evidenceId);
    vi.mocked(getRiskPolicies).mockResolvedValue([policy]);
    vi.mocked(getShareAccounts).mockResolvedValue([account]);
    vi.mocked(getShareContributions).mockResolvedValue([{
      id: "contribution-1",
      account_id: account.id,
      amount: "100.000000000000",
      entry_type: "OPENING",
      source_reference: "REGISTER-1",
      recorded_by_user_id: "user-1",
      event_id: "event-opening",
      created_at: "2026-07-20T10:00:00Z",
    }]);
    vi.mocked(getExposureCommitments).mockResolvedValue([activeCommitment]);
    vi.mocked(getRelatedLinks).mockResolvedValue([]);
    vi.mocked(getLiabilityCases).mockResolvedValue([]);
    vi.mocked(getCompensations).mockResolvedValue([]);
    vi.mocked(trust.getTrustCases).mockResolvedValue([]);
    vi.mocked(proposeRiskPolicy).mockResolvedValue(commandResult);
    vi.mocked(openShareAccount).mockResolvedValue(commandResult);
    vi.mocked(addShareContribution).mockResolvedValue(commandResult);
    vi.mocked(proposeRelatedLink).mockResolvedValue(commandResult);
    vi.mocked(decideRelatedLink).mockResolvedValue(commandResult);
    vi.mocked(releaseExposure).mockResolvedValue(commandResult);
    vi.mocked(openLiabilityCase).mockResolvedValue(commandResult);
    vi.mocked(assessLiabilityCase).mockResolvedValue(commandResult);
  });

  const statement: ReserveReport = {
    policy_id: policy.id, unit:"SHARE", scale:2, as_of:"2030-01-02T12:00:00Z", horizon_days:14,
    rules:{target:"50",protected_floor:"10",member_cap:"25",group_cap:"30",horizon_days:14},
    contributed:"30", paid:"0",balance:"30",held:"0",available:"20", missing:"20",
    contributions:{[ownerId]:"30"}, suggested:{[operatorId]:"20"}, members:[ownerId,operatorId,reviewerId],
    holds:[],entries:[],disputed_or_pending:"0",unconfirmed:"0",snapshot_hash:"sha256:"+"a".repeat(64),
    trial:{stopped:[],direct:"40",secondary_unfunded:"30",secondary_paid:"30",secondary_before:"30",
      secondary_after:"10",affected_before:1,affected_after:1,need:"30",allocated:"20",excluded_need:"0",cap_shortfall:"0",budget_shortfall:"10",
      grants:[{member_id:ownerId,group_id:ownerId,gap:"30",covered:"0",amount:"20",reason:"BUDGET",sources:{invoice:"20"}}]},
  };

  it("keeps adaptive rules optional and submits the exact approved bounds for review", async () => {
    const user = userEvent.setup();
    vi.mocked(getReserve).mockResolvedValue(statement);
    vi.mocked(proposeReserve).mockResolvedValue(commandResult);
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await user.click(await screen.findByRole("button", { name: "Общий резерв" }));
    await user.click(await screen.findByText("Правила резерва"));
    const form = within(screen.getByRole("form", { name: "Предложить правила" }));
    expect(form.queryByLabelText("Максимальная цель")).not.toBeInTheDocument();
    await user.click(form.getByLabelText("Адаптировать цель и лимиты выплат"));
    await user.type(form.getByLabelText("Запас на будущие волны"), "2");
    await user.type(form.getByLabelText("Максимальная цель"), "155,20");
    await user.type(form.getByLabelText("Максимум на участника"), "35,10");
    await user.type(form.getByLabelText("Максимум на группу"), "70");
    await user.upload(form.getByLabelText("Подтверждающий документ"),
      new File(["rules"], "rules.txt", { type: "text/plain" }));
    fireEvent.submit(form.getByRole("button").closest("form")!);
    await waitFor(() => expect(proposeReserve).toHaveBeenCalledWith(policy.id, {
      operation: "RULES", evidence_id: evidenceId, rules: {
        ...statement.rules,
        adaptive: { future_waves: 2, target_ceiling: "155.20", member_ceiling: "35.10", group_ceiling: "70" },
      },
    }));
    expect(decideReserve).not.toHaveBeenCalled();
  });

  it("checks refill precision and keeps repeated crises read-only until the scenario is cleared", async () => {
    const user = userEvent.setup();
    const wave = { opening: "30", inflow: "0", settled_holds: "0", paid: "20", extra: "0",
      closing: "10", direct: "40", secondary_before: "30", secondary_after: "10", member_cap: "25", group_cap: "30" };
    vi.mocked(getReserve).mockImplementation(async (_, stops, path) => path ? {
      ...statement, snapshot_hash: null, trial: { ...statement.trial, stopped: stops },
      sequence: { waves: [wave,
        { ...wave, opening: "10", inflow: "10.25", paid: "5", closing: "15.25", secondary_after: "25" },
        { ...wave, opening: "15.25", inflow: "10.25", paid: "0", closing: "25.5", secondary_after: "30" }],
        refill: path.refill, restoration_target: "50", restoration_gap: "24.5", periods_to_restore: "3" },
    } : statement);
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await user.click(await screen.findByRole("button", { name: "Общий резерв" }));
    await user.click(await screen.findByText(/Выбрать плательщиков/));
    await user.click(screen.getByRole("checkbox", { name: /Владелец/ }));
    await user.selectOptions(screen.getByLabelText("Число кризисов подряд"), "3");
    const refill = screen.getByLabelText("Пополнение между волнами");
    await user.type(refill, ".001");
    const simulate = screen.getByRole("button", { name: "Смоделировать дефолт" });
    expect(simulate).toBeDisabled();
    await user.clear(refill);
    await user.type(refill, "10,25");
    await user.click(simulate);
    const table = await screen.findByRole("table", { name: "Остаток фонда по волнам" });
    expect(within(table).getAllByRole("row")).toHaveLength(4);
    expect(screen.getByText(/После волны 1 свободных средств/)).toBeInTheDocument();
    expect(getReserve).toHaveBeenLastCalledWith(policy.id, [ownerId], { waves: 3, refill: "10.25" });
    expect(screen.getByText(/Периодов до восстановления — 3/)).toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Число кризисов подряд"), "2");
    expect(screen.getByText(/результаты предыдущего запуска/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Вернуться к текущим задержкам" }));
    expect(await screen.findByRole("button", { name: "Предложить распределение" })).toBeEnabled();
    expect(screen.getByLabelText("Число кризисов подряд")).toHaveValue("1");
    expect(proposeReserve).not.toHaveBeenCalled();
    expect(decideReserve).not.toHaveBeenCalled();
  });

  it("separates current arrears from a read-only relapse during fund recovery", async () => {
    const user = userEvent.setup();
    const arrears = { total:"18", over_horizon:"3", count:2,
      members:[{member_id:ownerId, oldest_days:20, amount:"18", over_horizon:"3", count:2}] };
    const step = { shock:true, during_recovery:false, opening:"30", inflow:"0", settled_holds:"0",
      paid:"10", closing:"20", opening_cash:"30", closing_cash:"40", opening_arrears:"18",
      new_due:"50", deferred:"0", old_paid:"0", new_paid:"20", old_unpaid:"18", new_unpaid:"30",
      arrears:"48", before_support:"58", debtors:1, persistent_debtors:1, oldest_days:35 };
    vi.mocked(getReserve).mockImplementation(async (_, stops, path) => path?.freeze ? {
      ...statement, arrears, snapshot_hash:null, trial:{...statement.trial, stopped:stops},
      distress: { periods:[step, step, {...step,shock:false}, {...step,during_recovery:true}, step],
        final_arrears:{...arrears, total:"48"}, longest_streak:5, relapse_during_recovery:true,
        restoration_target:"50", restoration_gap:"30", periods_to_restore:"3", refill:"10" },
    } : {...statement, arrears});
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await user.click(await screen.findByRole("button",{name:"Общий резерв"}));
    expect(await screen.findByText("Текущая просрочка")).toBeInTheDocument();
    await user.click(screen.getByText(/Выбрать плательщиков/));
    await user.click(screen.getByRole("checkbox",{name:/Владелец/}));
    await user.click(screen.getByLabelText("Переносить долги и личные остатки"));
    expect(screen.getByLabelText("Периодов в расчёте")).toHaveValue("5");
    await user.selectOptions(screen.getByLabelText("Длительность остановки"), "3");
    expect(screen.getByLabelText("Повторный кризис")).toHaveValue("0");
    await user.selectOptions(screen.getByLabelText("Длительность остановки"), "2");
    await user.selectOptions(screen.getByLabelText("Повторный кризис"), "4");
    await user.click(screen.getByLabelText(/Приостановить новые отсрочки/));
    await user.click(screen.getByLabelText(/Нулевой начальный запас/));
    const refill = screen.getByLabelText("Пополнение между волнами");
    await user.clear(refill);
    await user.type(refill, "10");
    await user.click(screen.getByRole("button",{name:"Смоделировать дефолт"}));
    const table = await screen.findByRole("table",{name:"Долг по периодам"});
    expect(within(table).getAllByRole("row")).toHaveLength(6);
    expect(screen.getByText(/Повторный кризис пришёлся на восстановление/)).toBeInTheDocument();
    expect(getReserve).toHaveBeenLastCalledWith(policy.id,[ownerId],
      {waves:5, refill:"10", freeze:2, relapse:4, pause_credit:true, cashless:true});
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    expect(proposeReserve).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button",{name:"Вернуться к текущим задержкам"}));
    expect(await screen.findByLabelText("Число кризисов подряд")).toHaveValue("1");
  });

  it("simulates linked defaults without a writable allocation", async () => {
    const user = userEvent.setup();
    vi.mocked(getReserve).mockImplementation(async (_,stops) => stops.length
      ? {...statement,snapshot_hash:null,trial:{...statement.trial,stopped:[ownerId,reviewerId]}}
      : statement);
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await user.click(await screen.findByRole("button",{name:"Общий резерв"}));
    expect(await screen.findByText("Не хватает свободных средств")).toBeInTheDocument();
    expect(screen.getByRole("button",{name:"Предложить распределение"})).toBeInTheDocument();
    await user.click(screen.getByText(/Выбрать плательщиков/));
    await user.click(screen.getByRole("checkbox",{name:/Владелец/}));
    await user.click(screen.getByRole("button",{name:"Смоделировать дефолт"}));
    expect(await screen.findByText(/Остановлены платежи группы.*Проверяющий/)).toBeInTheDocument();
    expect(getReserve).toHaveBeenLastCalledWith(policy.id,[ownerId]);
    expect(screen.queryByRole("button",{name:"Предложить распределение"})).not.toBeInTheDocument();
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    expect(proposeReserve).not.toHaveBeenCalled();
    expect(decideReserve).not.toHaveBeenCalled();
  });

  it("submits a verified voluntary receipt in exact units", async () => {
    const user = userEvent.setup();
    const inventory = await import("./api/inventory");
    vi.mocked(getReserve).mockResolvedValue(statement);
    vi.mocked(proposeReserve).mockResolvedValue(commandResult);
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await user.click(await screen.findByRole("button",{name:"Общий резерв"}));
    const form = within(await screen.findByRole("form",{name:"Передать взнос на проверку"}));
    await user.selectOptions(form.getByRole("combobox"),ownerId);
    await user.type(form.getByLabelText("Сумма взноса"),"12,34");
    await user.type(form.getByLabelText(/Уникальный номер/),"REF-101");
    const file = new File(["receipt"], "receipt.txt", {type:"text/plain"});
    await user.upload(form.getByLabelText("Подтверждающий документ"),file);
    const el = form.getByRole("button").closest("form")!;
    // jsdom's validity check ignores the FileList installed by user-event.
    expect((form.getByLabelText("Подтверждающий документ") as HTMLInputElement).files).toHaveLength(1);
    expect(form.getByRole("button")).toBeEnabled();
    fireEvent.submit(el);
    await waitFor(() => expect(proposeReserve).toHaveBeenCalledWith(policy.id,{
      operation:"FUND",evidence_id:evidenceId,member_id:ownerId,amount:"12.34",reference:"REF-101",
    }));
    expect(inventory.uploadEvidence).toHaveBeenCalledWith(cooperativeId,file,"RISK_RESERVE");
  });

  it("lets an independent risk manager reject a stale allocation only", async () => {
    const user = userEvent.setup();
    const proposal_hash = "sha256:"+"e".repeat(64);
    vi.mocked(getReserve).mockResolvedValue({...statement,entries:[{
      id:"reserve-1",proposed_at:statement.as_of, proposer_id:operatorId,
      proposal_hash,evidence_id:evidenceId,proof_hash:"proof",status:"PENDING",
      terms:{operation:"ALLOCATE",policy_id:policy.id,policy_hash:policy.terms_hash,rule_id:"rules",
        amount:"22",snapshot_hash:"old",grants:statement.trial.grants},
    }]});
    vi.mocked(decideReserve).mockResolvedValue(commandResult);
    renderView(scopedPrincipal("RISK_ADMIN",reviewerId));
    await user.click(await screen.findByRole("button",{name:"Общий резерв"}));
    const form = within(await screen.findByRole("form",{name:"Записать решение"}));
    expect(form.queryByRole("option",{name:"Подтвердить"})).not.toBeInTheDocument();
    await user.selectOptions(form.getByRole("combobox"),"reject");
    await user.upload(form.getByLabelText("Подтверждающий документ"),
      new File(["review"], "decision.txt", {type:"text/plain"}));
    const el = form.getByRole("button").closest("form")!;
    // jsdom's validity check ignores the FileList installed by user-event.
    expect((form.getByLabelText("Подтверждающий документ") as HTMLInputElement).files).toHaveLength(1);
    expect(form.getByRole("button")).toBeEnabled();
    fireEvent.submit(el);
    await waitFor(() => expect(decideReserve).toHaveBeenCalledWith(policy.id,"reserve-1",{
      evidence_id:evidenceId,proposal_hash,approve:false,
    }));
  });

  it("shows simulated liquidity and never changes policy from a stress calculation", async () => {
    const user = userEvent.setup();
    vi.mocked(getRiskPolicies).mockResolvedValue([{...policy, terms_payload: {trade_limits: {debt:"100"}}}]);
    vi.mocked(getLiquidity).mockResolvedValue({
      policy_id: policy.id, as_of: "2030-01-02T12:00:00Z", valid_until: null,
      horizon_days: 14, weight_bps: 2500, unit: "SHARE", scale: 2, held:"0",unconfirmed:"0",
      members:[{member_id:ownerId,gross:"97",due:"80",delayed:"0",opening:"60",stressed:"80",required:"97",
        budget:"100",deduction:"7",impact:"28",affected:2,ceiling:"93",available:"0",excess:"4",reason:"OVER_LIMIT"}],
    });
    renderView(scopedPrincipal("RISK_ADMIN"));
    await user.click(await screen.findByRole("button", {name:"Ликвидность"}));
    expect(await screen.findByText("Выше предела")).toBeInTheDocument();
    expect(screen.getByText(/Пробный расчёт/)).toBeInTheDocument();
    const funds = screen.getByLabelText("Средства на старте · Владелец");
    await user.type(funds,"59,75");
    expect(screen.getByText(/20,25 SHARE/)).toBeInTheDocument();
    await user.type(funds,"1");
    expect(funds).toHaveAttribute("aria-invalid", "true");
    await user.click(screen.getByRole("button", { name:"Очистить суммы" }));
    expect(funds).toHaveValue("");
    const weight = screen.getByLabelText("Вес влияния, базисных пунктов");
    await user.clear(weight);
    await user.type(weight,"3300");
    expect(screen.queryByText("Выше предела")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button",{name:"Пересчитать"}));
    await waitFor(() => expect(getLiquidity).toHaveBeenLastCalledWith(policy.id,{days:14,weight:3300,budget:""}));
    expect(proposeRiskPolicy).not.toHaveBeenCalled();
  });

  it("proposes a policy with complete limits and evidence", async () => {
    const user = userEvent.setup();
    const inventory = await import("./api/inventory");
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await screen.findByRole("heading", { name: "Риск и паи" });
    await user.click(screen.getByRole("button", { name: "Политики" }));
    const section = screen.getByRole("heading", { name: "Новая политика лимитов" }).closest("section");
    expect(section).not.toBeNull();
    const form = within(section!);
    await user.clear(form.getByLabelText("Лимит участника"));
    await user.type(form.getByLabelText("Лимит участника"), "500");
    await user.clear(form.getByLabelText("Лимит группы"));
    await user.type(form.getByLabelText("Лимит группы"), "900");
    await user.clear(form.getByLabelText("Глубина поручительств"));
    await user.type(form.getByLabelText("Глубина поручительств"), "4");
    await user.click(form.getByLabelText("Установить лимиты отсрочки"));
    await user.type(form.getByLabelText("Долг покупателя"), "100");
    await user.type(form.getByLabelText("Долг группы"), "125");
    await user.type(form.getByLabelText("Требования поставщика"), "200");
    await user.type(form.getByLabelText("Требования группы"), "250");
    await user.click(form.getByLabelText("Учитывать ликвидность и влияние на сеть"));
    expect(form.getByRole("button", {name:"Предложить"})).toBeDisabled();
    await user.type(form.getByLabelText("Горизонт, дней"),"15");
    await user.type(form.getByLabelText("Вес влияния, базисных пунктов"),"5000");
    fireEvent.change(form.getByLabelText("Действует до, местное время"),{ target:{ value:"2099-01-01T12:00" } });
    await user.type(form.getByLabelText("Бюджет Владелец · M-1"),"70,25");
    await user.type(form.getByLabelText("Решение органа"), "BOARD-22");
    const file = new File(["policy"], "policy.txt", { type: "text/plain" });
    await user.upload(form.getByLabelText("Основание"), file);
    fireEvent.submit(section!.querySelector("form")!);

    await waitFor(() => expect(proposeRiskPolicy).toHaveBeenCalledWith(expect.objectContaining({
      cooperative_id: cooperativeId,
      trade_limits: { debt: "100", related_debt: "125", receivables: "200", related_receivables: "250" },
      liquidity: {horizon_days:15,weight_bps:5000,valid_until:new Date("2099-01-01T12:00").toISOString(),budgets:{[ownerId]:"70.25"}},
      max_member_exposure: "500",
      max_related_exposure: "900",
      max_guarantee_chain_depth: 4,
      approval_reference: "BOARD-22",
      evidence_ids: [evidenceId],
    })));
    expect(inventory.uploadEvidence).toHaveBeenCalledWith(
      cooperativeId,
      file,
      "RISK_POLICY_PROPOSAL",
    );
  });

  it("opens an account and records an append-only contribution", async () => {
    const user = userEvent.setup();
    renderView(scopedPrincipal("COOPERATIVE_ADMIN"));
    await screen.findByRole("heading", { name: "Риск и паи" });
    await user.click(screen.getByRole("button", { name: "Паи" }));
    const openSection = screen.getByRole("heading", { name: "Открыть счёт пая" }).closest("section");
    const openForm = within(openSection!);
    await user.selectOptions(openForm.getByLabelText("Участник"), ownerId);
    await user.selectOptions(openForm.getByLabelText("Контур"), "GUARANTEE");
    await user.type(openForm.getByLabelText("Начальный баланс"), "80");
    await user.clear(openForm.getByLabelText("Защищено"));
    await user.type(openForm.getByLabelText("Защищено"), "15");
    await user.type(openForm.getByLabelText("Источник"), "REGISTER-22");
    await user.upload(openForm.getByLabelText("Основание"), new File(["account"], "account.txt", { type: "text/plain" }));
    fireEvent.submit(openSection!.querySelector("form")!);
    await waitFor(() => expect(openShareAccount).toHaveBeenCalledWith(expect.objectContaining({
      policy_id: policy.id,
      member_id: ownerId,
      contour: "GUARANTEE",
      opening_balance: "80",
      protected_amount: "15",
    })));

    const contributionSection = screen.getByRole("heading", { name: /Взносы/ }).closest("section");
    const contributionForm = within(contributionSection!);
    await user.type(contributionForm.getByLabelText("Сумма"), "7");
    await user.type(contributionForm.getByLabelText("Источник"), "REGISTER-23");
    await user.upload(contributionForm.getByLabelText("Основание"), new File(["deposit"], "deposit.txt", { type: "text/plain" }));
    fireEvent.submit(contributionSection!.querySelector("form")!);
    await waitFor(() => expect(addShareContribution).toHaveBeenCalledWith(
      account,
      expect.objectContaining({ amount: "7", source_reference: "REGISTER-23" }),
    ));
  });

  it("proposes related parties and independently decides the queued link", async () => {
    const user = userEvent.setup();
    vi.mocked(getRelatedLinks).mockResolvedValue([relatedLink]);
    renderView(scopedPrincipal("RISK_ADMIN", ownerId));
    await screen.findByRole("heading", { name: "Риск и паи" });
    await user.click(screen.getByRole("button", { name: "Связи" }));
    const commandSection = screen.getByRole("heading", { name: "Связанные участники" }).closest("section");
    const command = within(commandSection!);
    await user.selectOptions(command.getByLabelText("Участник A"), ownerId);
    await user.selectOptions(command.getByLabelText("Участник B"), operatorId);
    await user.selectOptions(command.getByLabelText("Связь"), "HOUSEHOLD");
    await user.type(command.getByLabelText("Основание", { selector: 'input:not([type=file])' }), "Совместное домохозяйство");
    await user.upload(command.getByLabelText("Основание", { selector: "input[type=file]" }), new File(["link"], "link.txt", { type: "text/plain" }));
    fireEvent.submit(commandSection!.querySelector("form")!);
    await waitFor(() => expect(proposeRelatedLink).toHaveBeenCalledWith(expect.objectContaining({
      member_a_id: ownerId,
      member_b_id: operatorId,
      relation_type: "HOUSEHOLD",
    })));

    await user.type(screen.getByLabelText("Мотивировка решения"), "Связь подтверждена");
    await user.upload(screen.getByLabelText("Основание решения"), new File(["decision"], "decision.txt", { type: "text/plain" }));
    await user.click(screen.getByRole("button", { name: "Утвердить связь" }));
    await waitFor(() => expect(decideRelatedLink).toHaveBeenCalledWith(
      relatedLink,
      true,
      "Связь подтверждена",
      [evidenceId],
    ));
  });

  it("releases an active reserve with evidence and switches role contours safely", async () => {
    const user = userEvent.setup();
    const roleAccount = { ...account, id: "30000000-0000-4000-8000-000000000099", contour: "ROLE", member_id: operatorId } as ShareAccount;
    vi.mocked(getShareAccounts).mockResolvedValue([account, roleAccount]);
    renderView(scopedPrincipal("RISK_ADMIN"));
    await screen.findByRole("heading", { name: "Риск и паи" });
    await user.click(screen.getByRole("button", { name: "Риски" }));
    await user.selectOptions(screen.getByLabelText("Счёт"), roleAccount.id);
    expect(screen.getByLabelText("ID назначения роли")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Счёт"), account.id);

    await user.type(screen.getByLabelText("Основание освобождения"), "Обязательство исполнено");
    const file = new File(["release"], "release.txt", { type: "text/plain" });
    await user.upload(screen.getByLabelText("Файл освобождения"), file);
    await user.click(screen.getByRole("button", { name: "Освободить" }));
    await waitFor(() => expect(releaseExposure).toHaveBeenCalledWith(
      activeCommitment,
      "Обязательство исполнено",
      [evidenceId],
    ));
  });

  it("opens and independently assesses liability without executing shares", async () => {
    const user = userEvent.setup();
    vi.mocked(getLiabilityCases).mockResolvedValue([liabilityCase]);
    renderView(scopedPrincipal("RISK_ADMIN", reviewerId));
    await screen.findByRole("heading", { name: "Риск и паи" });
    await user.click(screen.getByRole("button", { name: "Ответственность" }));
    const openSection = screen.getByRole("heading", { name: "Открыть случай ответственности" }).closest("section");
    const openForm = within(openSection!);
    await user.type(openForm.getByLabelText("Код инцидента"), "INCIDENT-NEW");
    await user.type(openForm.getByLabelText("Затронутая сумма"), "9");
    await user.type(openForm.getByLabelText("Факты"), "Поставка подтвержденно сорвана.");
    fireEvent.change(openForm.getByLabelText("Причинная схема JSON"), {
      target: { value: '{"cause":"default","effect":"loss"}' },
    });
    await user.upload(openForm.getByLabelText("Основание"), new File(["case"], "case.txt", { type: "text/plain" }));
    fireEvent.submit(openSection!.querySelector("form")!);
    await waitFor(() => expect(openLiabilityCase).toHaveBeenCalledWith(expect.objectContaining({
      commitment_id: activeCommitment.id,
      incident_reference: "INCIDENT-NEW",
      affected_amount: "9",
      causal_graph: { cause: "default", effect: "loss" },
    })));

    await user.selectOptions(screen.getByLabelText("Класс вины"), "GROSS_NEGLIGENCE");
    await user.type(screen.getByLabelText("Оцененный ущерб"), "6");
    await user.type(screen.getByLabelText("Мотивировка оценки"), "Независимая проверка материалов");
    await user.upload(screen.getByLabelText("Основание оценки"), new File(["assessment"], "assessment.txt", { type: "text/plain" }));
    await user.click(screen.getByRole("button", { name: "Оценить" }));
    await waitFor(() => expect(assessLiabilityCase).toHaveBeenCalledWith(
      liabilityCase,
      expect.objectContaining({
        fault_class: "GROSS_NEGLIGENCE",
        assessed_loss: "6",
        rationale: "Независимая проверка материалов",
        evidence_ids: [evidenceId],
      }),
    ));
    expect(screen.getByText(/исполнение: NOT_EXECUTED/)).toBeInTheDocument();
  });

  it("renders a stable API error instead of partial risk data", async () => {
    await i18n.changeLanguage("en");
    vi.mocked(getRiskPolicies).mockRejectedValue(new AdminApiError("RISK_READ_DENIED", "request-7", 403));
    renderView(scopedPrincipal("RISK_ADMIN"));
    expect(await screen.findByText("You do not have permission to perform this action. Contact the cooperative administrator.")).toBeInTheDocument();
  });
});
