import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { fireEvent, render, screen, within, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import type { Principal } from "./api/admin";
import { uploadEvidence } from "./api/inventory";
import {
  getInsurance,
  stressInsurance,
  stressPremiums,
  stressJoint,
  forecastInsurance,
  coordinateInsurance, redistributeInsurance,
  type JointReport,
  type FundingPlan,
  type PremiumReport,
  proposeInsurance,
  addShareContribution,
  type InsuranceReport,
  type SeriesReport,
  type RiskPolicy,
  type ShareAccount,
} from "./api/risk";
import { InsurancePanel } from "./InsurancePanel";
import i18n from "./i18n";

vi.mock("./api/risk", () => ({
  getInsurance: vi.fn(),
  stressInsurance: vi.fn(),
  stressPremiums: vi.fn(),
  stressJoint: vi.fn(),
  forecastInsurance: vi.fn(),
  coordinateInsurance: vi.fn(), redistributeInsurance: vi.fn(),
  proposeInsurance: vi.fn(),
  decideInsurance: vi.fn(),
  addShareContribution: vi.fn(),
}));
vi.mock("./api/inventory", () => ({ uploadEvidence: vi.fn(), downloadEvidence: vi.fn() }));

const projected = {
  as_of: "2028-02-27", through: "2028-03-12", valid_until:"2028-03-12T00:00:00Z",
  previous_total:"15.06", reserve_bps:2500,
  members:[{member_id:"member", before:"15.06", suggested:"8.81", after:"26.44",
    cash:{peak:"20", planned:"20", reserve:"5", normal_low:"40.25", stressed_low:"35.25",
      no_receipts:"35.25", first_gap:null, critical_day:"2028-03-02"}}],
};

async function setup(role: string, forecast=false, client = new QueryClient()) {
  await i18n.changeLanguage("ru");
  const principal = {
    user_id: "u",
    member_id: "admin",
    roles: [{ role, cooperative_id: "coop" }],
  } as Principal;
  const rules = {
    target: "100",
    floor: "10",
    deductible: "1",
    share_bps: 8000,
    claim_limit: "30",
    group_limit: "40",
  };
  vi.mocked(getInsurance).mockResolvedValue({
    unit: "COOP",
    scale: 2,
    rules,
    contributions: "11",
    balance: "11",
    available: "1",
    paid: "0",
    held: "0",
    allocated: "1",
    claims: [
      {
        risk_id: "risk",
        reference: "case-one",
        member_id: "member",
        residual: "4",
        amount: "1",
        paid: "0",
        held: "0",
      },
    ],
    funding: {
      state: "CEILING", required: "140", shock: "127.60", above_target: "40", shortfall: "129",
      outstanding: "2.40", pending: "4", cap_bps: 2500, proposed: "0", unfunded: "129",
      exhausted_groups: 1, forecast: forecast ? projected : null,
      members: [{member_id:"member",weight:"10",spare:"0",blocked:"OVERDUE",committed:"4",capacity:"0",amount:"0"}],
    },
    members: ["member"],
    deferred: 1,
    entries: [],
    snapshot_hash: "snapshot",
    holds: [],
    grants: [],
    depleted: { source: "11" },
  } as InsuranceReport);
  vi.mocked(uploadEvidence).mockResolvedValue("receipt");
  const policy = { id: "p", denomination: "COOP", status: "ACTIVE", cooperative_id: "coop" } as RiskPolicy;
  const source = {
    id: "source",
    status: "ACTIVE",
    contour: "ROLE",
    member_id: "owner",
    version: 7,
  } as ShareAccount;
  render(
    <QueryClientProvider client={client}>
      <InsurancePanel
        principal={principal}
        members={[]}
        policies={[policy]}
        accounts={[source]}
        cooperatives={[]}
      />
    </QueryClientProvider>,
  );
  await screen.findByText("case-one");
  return userEvent.setup();
}

it("uses the approved snapshot and evidence without accepting a payout amount", async () => {
  const user = await setup("COOPERATIVE_ADMIN");
  const form = within(screen.getByRole("form", { name: "Предложить распределение" }));
  await user.upload(
    form.getByLabelText("Подтверждающий документ"),
    new File(["x"], "proof.txt", { type: "text/plain" }),
  );
  expect((form.getByLabelText("Подтверждающий документ") as HTMLInputElement).files?.length).toBe(1);
  expect(form.getByRole("button")).toBeEnabled();
  // jsdom does not count the uploaded FileList towards native required-field validity.
  fireEvent.submit(form.getByRole("button").closest("form")!);
  await waitFor(() =>
    expect(proposeInsurance).toHaveBeenCalledWith("p", {
      operation: "ALLOCATE",
      snapshot_hash: "snapshot",
      evidence_id: "receipt",
    }),
  );
});

it("submits a separate contribution on the original account for the remaining debit", async () => {
  const user = await setup("RISK_ADMIN");
  expect(screen.queryByRole("form", { name: "Предложить распределение" })).toBeNull();
  const form = within(screen.getByRole("form", { name: "Восстановить обеспечение" }));
  await user.type(form.getByLabelText("Сумма взноса"), "6,25");
  await user.type(form.getByLabelText(/Уникальный номер/), "new-1");
  await user.upload(
    form.getByLabelText("Подтверждающий документ"),
    new File(["y"], "check.txt", { type: "text/plain" }),
  );
  expect((form.getByLabelText("Подтверждающий документ") as HTMLInputElement).files?.length).toBe(1);
  expect(form.getByRole("button")).toBeEnabled();
  // jsdom does not count the uploaded FileList towards native required-field validity.
  fireEvent.submit(form.getByRole("button").closest("form")!);
  await waitFor(() =>
    expect(addShareContribution).toHaveBeenCalledWith(expect.objectContaining({ id: "source", version: 7 }), {
      amount: "6.25",
      source_reference: "new-1",
      evidence_ids: ["receipt"],
      restore_only: true,
    }),
  );
});

it("compares a linked series without writing and drops stale results on edits", async () => {
  vi.clearAllMocks();
  const user = await setup("COOPERATIVE_ADMIN");
  const month = {
    month: 1,
    balance: 30,
    cases: 2,
    loss: 45,
    indemnity: 10,
    personal: 12,
    uncovered: 23,
    premium: 0,
    rebuilt: 0,
    depleted: 12,
    requested: 24,
    prior_paid: 0,
    outstanding: 14,
    cumulative_gap: 23,
  };
  vi.mocked(stressInsurance).mockResolvedValue({
    comparisons: [
      {
        insurance: true,
        restoration: true,
        cases: 2,
        loss: 45,
        personal: 12,
        indemnity: 10,
        uncovered: 23,
        worst_gap: 23,
        short_months: 1,
        ending_balance: 30,
        depleted: 12,
        rebuilt: 0,
        premium: 0,
        recovery_month: null,
        prior_paid: 0,
        outstanding: 14,
      },
    ],
    last_incident: 1,
    timeline: [month],
  } as SeriesReport);
  await user.click(screen.getByText("Серия страховых случаев"));
  await user.click(screen.getByRole("button", { name: "Сравнить четыре сценария" }));
  expect(await screen.findByText("Фонд и восстановление")).toBeVisible();
  expect(screen.getByRole("img").querySelectorAll("polyline")).toHaveLength(3);
  expect(stressInsurance).toHaveBeenCalledWith(
    "p",
    expect.objectContaining({ linked: true, months: 60, carry_claims: true }),
  );
  await user.clear(screen.getByLabelText("Число месяцев"));
  expect(screen.queryByText("Фонд и восстановление")).toBeNull();
  expect(proposeInsurance).not.toHaveBeenCalled();
  expect(uploadEvidence).not.toHaveBeenCalled();
});

it("shows an unfunded gap and a blocked budget without recording a receipt", async () => {
  vi.clearAllMocks();
  const user = await setup("RISK_ADMIN");
  expect(screen.getByText("Потребность выше цели фонда")).toBeVisible();
  await user.click(screen.getByText("Расчёт по участникам"));
  expect(screen.getByText("Есть просрочка")).toBeVisible();
  expect(screen.getByText(/Исчерпан лимит групп/)).toBeVisible();
  expect(proposeInsurance).not.toHaveBeenCalled();
});

it("compares premium policies, shows the first displaced payment and clears stale results", async () => {
  vi.clearAllMocks();
  const user = await setup("RISK_ADMIN");
  const m = { month: 1, income: 20, cash: 300, personal: 0, premium: 3, direct: 2, extra: 2, defaults: 1,
    outstanding: 0, depleted: 0, balance: 80, required: 120, arrears: 2, missed: 2, exhausted_groups: 0,
    rebuilt: 1, indemnity: 4, loss: 5, uncovered: 1 };
  const trial = {premium: 3, direct: 2, extra: 2, defaults: 1, arrears: 2, peak_arrears: 2,
    short_months: 1, above_target_months: 0, outstanding: 0, uncovered: 1, loss: 5, personal: 0, indemnity: 4,
    rebuilt: 1, timeline: [m,{...m, month:2}]};
  vi.mocked(stressPremiums).mockResolvedValue({
    cases: 2, last_incident: 1, experiment: {months:2},
    trials: [
      {...trial, mode:"FLAT", first:{month:1, member:4, cash_before:31, premium:3, due:30, paid:28, missed:2,control_missed:0}},
      {...trial, mode:"PROTECTED", first:null},
    ],
  } as PremiumReport);
  await user.click(screen.getByText("Серия страховых случаев"));
  await user.click(screen.getByText("Взносы и платёжеспособность"));
  const surge = screen.getByLabelText("Дополнительный заказ после срыва");
  await user.clear(surge);
  await user.type(surge, "40");
  await user.click(screen.getByRole("button", {name:"Сравнить способы сбора"}));
  expect(await screen.findByText("По риску с защитой платежей", {selector:"button"})).toBeVisible();
  expect(stressPremiums).toHaveBeenCalledWith("p",expect.objectContaining({
    months:60, cash:40, income:12, surge:40, rules:expect.objectContaining({cap_bps:2500}), buffer:10, premium:65,
  }));
  await user.click(screen.getByRole("button", {name:"Поровну"}));
  expect(screen.getByText(/участник №4/)).toBeVisible();
  fireEvent.change(screen.getByRole("slider"), {target:{value:"2"}});
  expect(screen.getByText("Месяц 2")).toBeVisible();
  await user.clear(surge);
  expect(screen.queryByRole("slider")).toBeNull();
  expect(stressInsurance).not.toHaveBeenCalled();
  expect(proposeInsurance).not.toHaveBeenCalled();
});


it("lets the proposer pause suggestions without changing the coverage fraction", async () => {
  vi.clearAllMocks();
  const user = await setup("COOPERATIVE_ADMIN");
  await user.click(screen.getByText("Предложить правила", {selector:"summary"}));
  const form = screen.getByRole("form", {name:"Предложить правила"});
  const cap = within(form).getByLabelText("Предел взноса, б. п.");
  await user.clear(cap);
  await user.type(cap, "0");
  await user.upload(
    within(form).getByLabelText("Подтверждающий документ"),
    new File(["v2"], "limit.txt", {type:"text/plain"}),
  );
  fireEvent.submit(form);
  await waitFor(() => expect(proposeInsurance).toHaveBeenCalledWith("p", {
    operation:"RULES", evidence_id:"receipt",
    rules:expect.objectContaining({cap_bps:0,share_bps:8000,reserve_bps:2500}),
  }));
});


it("previews an upcoming order with exact amounts and clears the preview after edits", async () => {
  vi.clearAllMocks();
  const user=await setup("RISK_ADMIN",true);
  vi.mocked(forecastInsurance).mockResolvedValue({proposed:"8.81",forecast:projected} as FundingPlan);
  await user.click(screen.getByText("Прогноз ликвидности"));
  const amount=screen.getByLabelText("Сумма нового заказа");
  await user.type(amount,"20,00");
  fireEvent.change(screen.getByLabelText("Дата оплаты"), {target:{value:"2028-03-02"}});
  await user.click(screen.getByRole("button",{name:"Проверить заказы"}));
  expect(await screen.findByText(/Пробный расчёт/)).toBeVisible();
  expect(forecastInsurance).toHaveBeenCalledWith("p",{orders:[
    {member_id:"member",day:"2028-03-02",amount:"20.00"}
  ]});
  await user.click(screen.getByRole("button",{name:"Ещё заказ"}));
  expect(screen.queryByText(/Пробный расчёт/)).toBeNull();
  expect(screen.getAllByLabelText("Сумма нового заказа")).toHaveLength(2);
  await user.click(screen.getAllByRole("button",{name:"Убрать заказ"})[0]!);
  expect(screen.getByLabelText("Сумма нового заказа")).toHaveValue("");
  await user.type(screen.getByLabelText("Сумма нового заказа"),"1.00");
  await user.click(screen.getByRole("button",{name:"Проверить заказы"}));
  await user.click(await screen.findByRole("button",{name:"Очистить"}));
  expect(screen.queryByText(/Пробный расчёт/)).toBeNull();
  expect(screen.getByLabelText("Сумма нового заказа")).toHaveValue("");
  expect(proposeInsurance).not.toHaveBeenCalled();
});

it("drops a stale preview when the underlying budget changes, keeping the draft order", async () => {
  vi.clearAllMocks();
  const client = new QueryClient();
  const user = await setup("RISK_ADMIN", true, client);
  vi.mocked(forecastInsurance).mockResolvedValue({proposed:"8.81", forecast:projected} as FundingPlan);
  await user.click(screen.getByText("Прогноз ликвидности"));
  const amount = screen.getByLabelText("Сумма нового заказа");
  await user.type(amount, "20,00");
  await user.click(screen.getByRole("button", {name:"Проверить заказы"}));
  expect(await screen.findByText(/Пробный расчёт/)).toBeVisible();
  client.setQueryData<InsuranceReport>(["risk", "insurance", "u", "p"], (current) => ({
    ...current!, funding: {...current!.funding!, proposed: "1", shortfall: "1"},
  }));
  expect(await screen.findByText(/Данные фонда изменились/)).toBeVisible();
  expect(screen.queryByText(/Пробный расчёт/)).toBeNull();
  expect(amount).toHaveValue("20,00");
});

it("shows a simultaneous shortage and reconciles the four uses of planned output", async () => {
  vi.clearAllMocks();
  const user=await setup("RISK_ADMIN");
  const month={month:1,joint:true,raw_gap:26,buy_gap:10,material_gap:12,finance_gap:4,
    produced:10, balance:60, required:466, unpaid:46, reserve:120, protected:95, withheld:3,
    premium:25,arrears:87,cash:122, wallet:40,stock:0,delivered:10,loss:120,personal:40,
    indemnity:34,outstanding:46,uncovered:46,income:20,rebuilt:0,extra:4,missed:15,defaults:1};
  const trial={mode:"ADAPTIVE",first_joint:1,joint_months:1,longest_joint:1, timeline:[month,{...month,month:2,joint:false}],
    premium:25,uncovered:46,extra:4,defaults:1,produced:10,arrears:87,withheld:3,missed:15,
    loss:120,personal:40,indemnity:34,rebuilt:0,material_gap:12,buy_gap:10,finance_gap:4};
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[trial],experiment:{months:2}} as JointReport);
  await user.click(screen.getByText("Серия страховых случаев"));
  await user.click(screen.getByRole("button",{name:"Совместный дефицит"}));
  await user.click(screen.getByRole("button",{name:"Проверить совместный кризис"}));
  expect(await screen.findByText(/Три дефицита одновременно/)).toBeVisible();
  expect(stressJoint).toHaveBeenCalledWith("p",expect.objectContaining({
    cash:60,surge:40,wallet:6,raw_cut_bps:7000,demand_cut_bps:5000,
    rules:expect.objectContaining({reserve_bps:2500}),
  }));
  expect(screen.getByRole("img",{name:"План выпуска на месяц"})).toBeVisible();
  fireEvent.change(screen.getByRole("slider"),{target:{value:"2"}});
  expect(screen.queryByText(/Три дефицита одновременно/)).toBeNull();
  await user.clear(screen.getByLabelText("Сокращение поставок сырья, б. п."));
  expect(screen.queryByRole("slider")).toBeNull();
  const coordinated = {...trial,mode:"COORDINATED",produced:12, timeline:[
    {...month, coordination:{storage_limit:6,bought:4, used:2, owned:2, discount:3, urgent:2, deferred:1}},
  ]};
  vi.mocked(stressJoint).mockResolvedValue({cases:1, trials:[trial,coordinated]} as JointReport);
  await user.click(screen.getByRole("button",{name:"Согласованное управление"}));
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText("Решения за месяц")).toBeVisible();
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    coordination:{storage:12,discount_bps:2000,pace_bps:10000},
  }));
  await user.click(screen.getByRole("button",{name:"Динамический со взносами"}));
  expect(screen.queryByText("Решения за месяц")).toBeNull();
  await user.clear(screen.getByLabelText("Вместимость личных складов, партий"));
  expect(screen.queryByRole("slider")).toBeNull();
  const audit={transferred:0,replaced:2,storage:3,freight:2,unfinished:0,worst_loss:0,worst_drop:5,
    breaches:1,members:[{role:"BUYER",number:3,direct_loss:0,worst_drop:5,first_breach:1,end_change:0}]};
  const safe={...coordinated,mode:"SAFE",audit,timeline:[{...month,routing:{
    transferred:0,replaced:2,storage:3,paid:2,debt:1,spot:0,freight:2,loss:0,optimal:true}}]};
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[{...trial,mode:"LOCAL"},safe],recommended:"LOCAL"} as JointReport);
  await user.click(screen.getByRole("button",{name:"Перераспределение запасов"}));
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText(/Сохранить исходный план/)).toBeVisible();
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    routing:{initial:1,neighbors:3,storage_cost:1,freight:1,transfer_price:2,loss_limit:0,transfer:true,substitute:true},
  }));
  await user.click(screen.getByText("Проверка по участникам"));
  expect(await screen.findByText("Покупатель №3")).toBeVisible();
  await user.click(screen.getByLabelText("Разрешить замену поставщика"));
  expect(screen.queryByText(/Сохранить исходный план/)).toBeNull();
  const sharing={margin:15,contributed:10,paid:3,dividends:2,balance:5};
  const shared={...safe,mode:"SHARED",audit:{...audit,breaches:0,worst_drop:0,
    sharing:{...sharing,unpaid_months:0,worst_wallet_gap:0,wallet_months:0},
    members:[{...audit.members[0],first_breach:null,sharing:{contribution:0,compensation:3,
      dividend:1,worst_wallet_gap:0,first_wallet_gap:null}}]},
    timeline:[{...month,routing:{...safe.timeline[0]!.routing,
      sharing:{...sharing,opening:0,wallet_need:1,wallet_gap:0,needed:3,unpaid:0}}}]};
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared],
    recommended:"SHARED"} as JointReport);
  await user.click(screen.getByRole("button",{name:"Компенсации и выгода"}));
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText(/Допустимо распределение выгоды/)).toBeVisible();
  expect(screen.getByText("Выплаты за месяц")).toBeVisible();
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({routing:expect.objectContaining({
    sharing:{pool_bps:7500,protect_bps:10000,reserve_lots:2},
  })}));
  await user.clear(screen.getByLabelText("Предел резерва в ценах партии"));
  expect(screen.queryByText("Выплаты за месяц")).toBeNull();
  const allocation = {insurance:1,buyer_support:1,maker_support:0};
  const balanced = {...shared,mode:"BALANCED",objections:["BUYERS"],buy_gap:11,
    audit:{...shared.audit,sharing:{...shared.audit.sharing,dividends:0,adaptive:{
      ...allocation,minimum_rate_bps:5000,maximum_rate_bps:7500,peak_target:5,postponed:2}}},
    timeline:[{...month,routing:{...shared.timeline[0]!.routing,
      sharing:{...shared.timeline[0]!.routing.sharing,dividends:0},
      dynamic:{...allocation,rate_bps:5000,target:5,fund_gap:10,premium_room:2,postponed:2}}}]};
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared,balanced],
    recommended:"LOCAL"} as JointReport);
  await user.click(screen.getByRole("button",{name:"Адаптивный резерв"}));
  await user.clear(screen.getByLabelText("Окно выплат, мес."));
  await user.type(screen.getByLabelText("Окно выплат, мес."),"4");
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText("Больше отказов по бюджету")).toBeVisible();
  expect(screen.getByText(/страхование 1 − покупателям 1 − производителям 0 − поровну 0 = 5/)).toBeVisible();
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({routing:expect.objectContaining({
    sharing:{pool_bps:7500,protect_bps:10000,reserve_lots:2,adaptive:{window:4,insurance_bps:2500,priority_bps:5000}},
  })}));
  await user.click(screen.getByRole("button",{name:"С выплатами и взносами"}));
  expect(screen.queryByText("Цель на месяц")).toBeNull();
  const demand={arrivals:10,immediate:6,deferred:4,delayed:1,recovered:2,expired:3,
    lost:1,pending:0,recoverable:0,additional:2,wait_sum:7,max_wait:3,waiting:8,frozen:11,cost:"0.1100"};
  const result={...balanced,mode:"RECOVERY",objections:["WAIT","COST"],
    timeline:[{...balanced.timeline[0],demand}],
    demand:{totals:demand,buyers:[demand],net_margin:"-0.1100"}};
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared,balanced,result],
    experiment:{demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100}},
    recommended:"LOCAL"} as JointReport);
  await user.click(screen.getByRole("button",{name:"Отложенный спрос"}));
  await user.click(screen.getByRole("button",{name:"Пример возврата заказов"}));
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText("Выросло суммарное ожидание")).toBeVisible();
  expect(screen.getByText("Стоимость резерва поглотила маржу")).toBeVisible();
  expect(screen.getByText(/Судьба заказов за весь срок/)).toBeVisible();
  expect(screen.getByText("Ожидание за месяц")).toBeVisible();
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100},
  }));
  await user.click(screen.getByText("Сроки и исполнение по покупателям"));
  expect(screen.getAllByText("Покупатель №1").length).toBeGreaterThan(0);
  await user.click(screen.getByLabelText("Отдельный срок для каждого покупателя"));
  expect(screen.queryByText("Ожидание за месяц")).toBeNull();
  expect(screen.getAllByRole("spinbutton",{name:/Срок покупателя №/})).toHaveLength(12);
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:expect.objectContaining({buyer_waits:Array(12).fill(0)}),
  }));
  const impact = {immediate:6,urgent:4,urgent_filled:3,first:3,first_filled:2,protected:7,protected_filled:5,
    displaced:2,urgent_displaced:1,first_displaced:1,local_shortfall:3,wait_loss:"3.75",late_value:"26.25"};
  const guarded = {...result,mode:"GUARDED",objections:["DISPLACED","ENTRY","URGENT","BASELINE","VALUE"],
    demand:{...result.demand,priority:{reference:"PRIORITY",buyers:[impact],totals:impact,value:"22.14",difference:"-0.75"}},
    timeline:[{...result.timeline[0],demand:{...demand,priority:impact}}]};
  const priority = {urgent_lots:1,new_bps:5000,wait_cost_bps:750};
  const start = [...Array(9).fill(1),3,5,9];
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared,balanced,
    {...guarded,mode:"RECOVERY",objections:[]},{...guarded,mode:"PRIORITY",objections:[],
      demand:{...guarded.demand,priority:{...guarded.demand.priority,reference:"LOCAL"}}},guarded],
    experiment:{demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100,priority}},
    recommended:"LOCAL"} as JointReport);
  await user.click(screen.getByRole("button",{name:"Приоритет заказов"}));
  await user.click(screen.getByRole("button",{name:"Пример возврата заказов"}));
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText("Вытеснены новые заказы")).toBeVisible();
  expect(screen.getByText("Пострадали новые покупатели")).toBeVisible();
  expect(screen.getByText("Ценность выдачи снизилась")).toBeVisible();
  expect(screen.getByText("Защита спроса за месяц")).toBeVisible();
  expect(screen.getAllByText("26,25").length).toBeGreaterThan(0);
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100,priority},
  }));
  await user.click(screen.getByText("Защита по покупателям"));
  await user.click(screen.getByLabelText("Задать срочность и месяц первого заказа для каждого покупателя"));
  expect(screen.queryByText("Защита спроса за месяц")).toBeNull();
  expect(screen.getAllByRole("spinbutton",{name:/Первый месяц покупателя №/})).toHaveLength(12);
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:expect.objectContaining({priority:{...priority,first_months:start,urgent_by_buyer:Array(12).fill(1)}}),
  }));
  await user.click(screen.getByRole("button",{name:"Приоритет без возврата со взносами"}));
  expect(screen.getByText("Защита спроса за месяц")).toBeVisible();
  expect(screen.getAllByText("Недобор к собственным запасам")).toHaveLength(1);
  expect(screen.getByText("Порядок выдачи")).toBeVisible();
  const f={capacity:36,predicted:12,error:2,shortfall:1,reserved:13,protected:14,quota:6,used:4,received:4,current:2};
  const estimate={...f,eligible:7,affordable:4,outlook:[36,36,12]};
  const rule={window:8,season:4,horizon:3,buffer_bps:5000,max_extra:2};
  const reserved={...guarded,mode:"RESERVED",objections:[],
    forecast:{...estimate,buyers:[f]},timeline:[{...guarded.timeline[0],
      forecast:{...estimate,free_stock:5,spent:40,wages:8,maker_surplus:12}}],
    demand:{...guarded.demand,priority:{...guarded.demand.priority,reference:"FORECAST",
      totals:{...impact,displaced:0,local_shortfall:0,urgent_displaced:0,first_displaced:0}}}};
  vi.mocked(stressJoint).mockResolvedValue({cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared,balanced,
    result,{...result,mode:"PRIORITY"},guarded,{...reserved,mode:"FORECAST"},reserved],
    experiment:{demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100,priority:{...priority,forecast:rule}}},
    recommended:"RESERVED"} as JointReport);
  await user.click(screen.getByRole("button",{name:"Прогноз спроса"}));
  await user.click(screen.getByRole("button",{name:"Пример возврата заказов"}));
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText("Мощности и возврат заказов")).toBeVisible();
  expect(screen.getByText("Резерв на выбранный месяц")).toBeVisible();
  expect(screen.getByText("Прогноз после последнего месяца")).toBeVisible();
  expect(screen.getByText(/Остальные стратегии приведены для сравнения/)).toBeVisible();
  expect(screen.getByText("Вытеснено при первом заказе")).toBeVisible();
  expect(screen.getByText("Вытеснено срочных партий")).toBeVisible();
  expect(screen.getByRole("slider",{name:"Месяц прогноза"})).toBeVisible();
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:expect.objectContaining({priority:{...priority,forecast:rule}}),
  }));
  await user.click(screen.getByText("Загрузка по линиям"));
  await user.clear(screen.getByLabelText("Максимум замен на линию"));
  expect(screen.queryByText("Мощности и возврат заказов")).toBeNull();
  await user.type(screen.getByLabelText("Максимум замен на линию"),"0");
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:expect.objectContaining({priority:{...priority,forecast:{...rule,max_extra:0}}}),
  }));
  const costs = {over:3,under:1,changes:2,idle:4,blocked:3,
    booking:"1.5",unused:"0.5",rush:"0.25",total:"1.75"};
  const issued = {error:4,shortfall:1,costs,produced:30,current:2,additional:1,
    recovered:1,waiting:3,lost:2,net_margin:"1.25",value:"80.25"};
  const revised = {...reserved,objections:["CAPACITY_COST"],
    forecast:{...reserved.forecast,costs,line_costs:[costs]},
    timeline:[{...reserved.timeline[0],forecast:{...reserved.timeline[0]!.forecast,costs}}]};
  vi.mocked(stressJoint).mockResolvedValue({
    cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared,balanced,
      result,{...result,mode:"PRIORITY"},guarded,{...reserved,mode:"FORECAST"},revised],
    forecast_stress:{issued,static:{...issued,value:"79"},exact:{...issued,value:"90"}},
    experiment:{demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100,
      priority:{...priority,forecast:rule}}},
    recommended:"LOCAL",
  } as JointReport);
  await user.click(screen.getByLabelText("Адаптация прогноза и стоимость мощности"));
  const add = screen.getByRole("button",{name:"Добавить шок спроса"});
  await user.click(add);
  await user.click(add);
  const second = screen.getAllByLabelText("Начальный месяц")[1]!;
  fireEvent.change(second, {target:{value:"8"}});
  const before = vi.mocked(stressJoint).mock.calls.length;
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(screen.getByText(/Периоды шоков не должны/)).toBeVisible();
  expect(stressJoint).toHaveBeenCalledTimes(before);
  fireEvent.change(second, {target:{value:"9"}});
  fireEvent.change(screen.getByLabelText("Смещение прогноза, партий"),{target:{value:"-1"}});
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  const comparison = await screen.findByRole("table",{name:"Последствия ошибок прогноза"});
  expect(within(comparison).getByText("Точный спрос")).toBeVisible();
  expect(screen.getByText(/Мощность не окупается/)).toBeVisible();
  expect(screen.getByText(/относительно прежнего окна/)).toHaveTextContent("1,25");
  expect(stressJoint).toHaveBeenLastCalledWith("p",expect.objectContaining({
    demand:expect.objectContaining({
      shocks:[{start:5,months:4,lots:0,lines:12},{start:9,months:4,lots:3,lines:12}],
      priority:{...priority,forecast:{...rule,max_extra:0,
        revision:{trigger:1,confirm:2,bias:-1,booking_bps:5,rush_bps:100}}},
    }),
  }));
  await user.click(screen.getByRole("button",{name:"Убрать последний шок"}));
  expect(screen.queryByText("Последствия ошибок прогноза")).toBeNull();
  const method = "WINDOW";
  const line = {predicted:1,reserved:2,lower:0,upper:2,samples:2,
    weights:[1,2,1,0],expected_cost:"0.01",blocked_value:"0.425"};
  const choice = {method,months:2,switched:false,spare:{slots:4,value:"1.5"},
    scores:[{method,value:"72"}],lines:[line,{...line,reserved:1}]};
  const selection = {manual:{...issued,value:"78"}, methods:[{method,result:{...issued,value:"81"}}], timeline:[choice],
    next_month:{...choice,method:"LAST",switched:true},switches:0,evaluated:2,covered:1,width:4,sufficient:2};
  vi.mocked(stressJoint).mockResolvedValue({
    cases:1,trials:[{...trial,mode:"LOCAL"},safe,shared,balanced,
      result,{...result,mode:"PRIORITY"},guarded,{...reserved,mode:"FORECAST"},revised],
    forecast_stress:{issued,static:{...issued,value:"79"},exact:{...issued,value:"90"},selection},
    experiment:{demand:{wait_months:0,recovery_months:3,quiet_every:4,reserve_cost_bps:100,
      priority:{...priority,forecast:rule}}},
    recommended:"LOCAL",
  } as JointReport);
  await user.click(screen.getByLabelText("Автоматически выбирать стратегию и объём брони"));
  const past = screen.getByLabelText("Окно сравнения, мес.");
  fireEvent.change(past, {target:{value:"2"}});
  const previous = vi.mocked(stressJoint).mock.calls.length;
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(screen.getByText(/Минимум истории не может/)).toBeVisible();
  expect(stressJoint).toHaveBeenCalledTimes(previous);
  fireEvent.change(past, {target:{value:"4"}});
  expect(screen.getByLabelText("Порог смены стратегии, б. п.")).toHaveValue(100);
  fireEvent.change(screen.getByLabelText("Порог смены стратегии, б. п."),{target:{value:"0"}});
  await user.click(screen.getByRole("button",{name:"Сравнить стратегии"}));
  expect(await screen.findByText("Выбор прогноза и неопределённость спроса")).toBeVisible();
  expect(screen.getByText(/относительно ручной настройки/)).toHaveTextContent("2,25");
  expect(screen.getByText(/выгоднее было сохранить скользящее окно/)).toBeVisible();
  expect(screen.getByText(/Дополнительный эффект от смены стратегий/)).toHaveTextContent("-0,75");
  expect(screen.getByText(/в интервал попали 1 из 2/)).toBeVisible();
  expect(screen.getByText(/Ожидаемые расходы на мощность/)).toHaveTextContent("0,425");
  expect(vi.mocked(stressJoint).mock.calls.at(-1)?.[1].demand?.priority?.forecast?.revision?.selection)
    .toEqual({lookback:4,min_history:3,coverage_bps:8000,service_bps:5000,switch_bps:0});
  await user.selectOptions(screen.getByLabelText("Производственная линия"), "2");
  expect(screen.getByText("Сценарии сверх брони").nextElementSibling).toHaveTextContent("25");
  await user.click(screen.getByRole("button",{name:/После опыта/}));
  expect(screen.getByText(/Переходим на «Последний месяц»/)).toBeVisible();
  await user.click(screen.getByText("Результаты трёх стратегий за весь срок"));
  expect(screen.getByRole("table",{name:/Результаты трёх стратегий/})).toBeVisible();
  await user.click(screen.getByLabelText("Автоматически выбирать стратегию и объём брони"));
  expect(screen.queryByText("Выбор прогноза и неопределённость спроса")).toBeNull();
  expect(proposeInsurance).not.toHaveBeenCalled();
});

it("checks physical limits by month and line before sending a stability trial", async () => {
  vi.clearAllMocks();
  const user = await setup("RISK_ADMIN");
  await user.click(screen.getByText("Серия страховых случаев"));
  await user.click(screen.getByRole("button",{name:"Прогноз спроса"}));
  await user.click(screen.getByLabelText("Адаптация прогноза и стоимость мощности"));
  await user.click(screen.getByLabelText("Автоматически выбирать стратегию и объём брони"));
  await user.click(screen.getByLabelText("Проверять устойчивость выбора и доступность линий"));
  const submit = screen.getByRole("button",{name:"Сравнить стратегии"});
  const add = screen.getByRole("button",{name:"Добавить ограничение мощности"});
  await user.click(add);
  await user.click(add);
  fireEvent.change(screen.getAllByLabelText("Первый месяц ограничения")[1]!, {target:{value:"9"}});
  await user.click(submit);
  expect(screen.getByText(/Ограничения одной линии/)).toBeVisible();
  const first = screen.getAllByLabelText("Номер первой линии")[1]!;
  fireEvent.change(first, {target:{value:"8"}});
  await user.click(submit);
  expect(screen.getByText(/Проверьте срок опыта/)).toBeVisible();
  fireEvent.change(first, {target:{value:"7"}});
  fireEvent.change(screen.getByLabelText("Минимум выигранных месяцев"), {target:{value:"9"}});
  await user.click(submit);
  expect(screen.getByText(/Минимум выигранных месяцев превышает/)).toBeVisible();
  expect(stressJoint).not.toHaveBeenCalled();
  fireEvent.change(screen.getByLabelText("Минимум выигранных месяцев"), {target:{value:"2"}});
  fireEvent.change(screen.getByLabelText("Вес среднего по сети, мест"), {target:{value:"0"}});
  await user.click(screen.getByLabelText("Сохранить скользящее окно с динамической бронью"));
  vi.mocked(stressJoint).mockRejectedValueOnce(new Error("offline"));
  await user.click(submit);
  await waitFor(() => expect(stressJoint).toHaveBeenCalledOnce());
  expect(vi.mocked(stressJoint).mock.calls[0]?.[1].demand?.priority?.forecast?.revision?.selection?.stability)
    .toEqual({window_only:true,hold_months:3,min_wins:2,prior_slots:0,rush_limit:3,outages:[
      {start:9,months:2,first_line:1,lines:6,available:0},
      {start:9,months:2,first_line:7,lines:6,available:0},
    ]});
  await user.click(screen.getByRole("button",{name:"Убрать последнее ограничение"}));
  expect(screen.getAllByLabelText("Первый месяц ограничения")).toHaveLength(1);
  expect(proposeInsurance).not.toHaveBeenCalled();
});

it("tests production and buyer budgets without writing a purchase or premium",async () => {
  vi.clearAllMocks();
  const client = new QueryClient();
  const user = await setup("RISK_ADMIN",true,client);
  client.setQueryData<InsuranceReport>(["risk","insurance","u","p"],(current) => {
    const item=current!.funding!.members[0]!;
    return {...current!,funding:{...current!.funding!,members:[
      {...item,blocked:null},{...item,member_id:"seller",blocked:null},{...item,member_id:"backup",blocked:null},
    ]}};
  });
  const baseline = {
    storage_limit:12,proposed:"8",unfunded:"12",discount:"2",produced:2,bought:1,urgent:"6",deferred:"1",stock:0,
    orders:[{producer_id:"seller",buyer_id:"member",sold:2,used:1,bought:1,owned:1,
      payment:"18",discount:"2",expense:"12",buy_gap:1,material_gap:0,finance_gap:0}],
    members:[{member_id:"member",spend:"18",next_order:"10",buffer:"7",free:"3",before:"7",premium:"2"}],
  };
  vi.mocked(coordinateInsurance).mockResolvedValue(baseline);
  await user.click(await screen.findByText("План закупок и взносов"));
  const price=screen.getByLabelText("Цена партии");
  await user.clear(price);
  await user.type(price,"10,00");
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(await screen.findByText(/Распределение бюджета/)).toBeVisible();
  expect(coordinateInsurance).toHaveBeenCalledWith("p",expect.objectContaining({
    price:"10.00",orders:[{buyer_id:"member",producer_id:"seller",lots:3,owned:0}],
  }));
  vi.mocked(redistributeInsurance).mockResolvedValue({baseline,produced:3,filled:1,transferred:1,
    replaced:0,unrestricted:1,spot_used:0,optimal:true,unrestricted_optimal:true,
    storage_before:"1",storage:"0",freight:"1",unpaid:"0",
    moves:[{source:"backup",producer:"seller",buyer:"member",lots:1,kind:"TRANSFER"}],
    members:[{member_id:"backup",locked:0,owned:0,spent:"0",received:"2",paid:"0",unpaid:"0",
      free_after:"1",delta:"-1",loss:"1",limit:"1"}]});
  await user.click(screen.getByLabelText("Перераспределить остатки"));
  await user.click(screen.getByText("Добавить участника и лимиты"));
  await user.selectOptions(screen.getByLabelText("Участник плана"), "backup");
  for (const key of ["Оплачено вне заказов","Доступно для передачи или замены","Допустимое ухудшение"]) {
    const field=screen.getByLabelText(key);
    await user.clear(field);
    await user.type(field,"1");
  }
  await user.click(screen.getByText("Добавить связь"));
  await user.selectOptions(screen.getByLabelText("Альтернативный поставщик"),"backup");
  await user.selectOptions(screen.getByLabelText("Исходный производитель"),"seller");
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(redistributeInsurance).not.toHaveBeenCalled();
  await user.click(screen.getByLabelText("Разрешить передачу сырья"));
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(await screen.findByText("Предложение по остаткам")).toBeVisible();
  expect(redistributeInsurance).toHaveBeenCalledWith("p",expect.objectContaining({
    sources:[{member_id:"backup",capacity:0,idle_stock:1,release:1,loss_limit:"1"}],
    links:[{source_id:"backup",producer_id:"seller",transfer:true,substitute:false}],
  }));
  const prior=await vi.mocked(redistributeInsurance).mock.results[0]!.value;
  vi.mocked(redistributeInsurance).mockResolvedValue({...prior,sharing:{
    opening:"0",margin:"3",contributed:"2",wallet_need:"0",wallet_gap:"0",needed:"1",
    paid:"1",unpaid:"0",dividends:"0",balance:"1"},
    members:[{...prior.members[0],sharing:{contribution:"0",compensation:"1",dividend:"0",
      net:"1",protected:"0",wallet_gap:"0",unpaid:"0"}}]});
  await user.click(screen.getByLabelText("Распределить дополнительную выгоду"));
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(await screen.findByRole("heading",{name:"Итог после выплат"})).toBeVisible();
  expect(redistributeInsurance).toHaveBeenLastCalledWith("p",expect.objectContaining({
    sharing:{pool_bps:7500,protect_bps:10000,reserve_lots:2},
  }));
  const fixed = await vi.mocked(redistributeInsurance).mock.results.at(-1)!.value;
  vi.mocked(redistributeInsurance).mockResolvedValue({...fixed,dynamic:{
    target:"1",rate_bps:7500,fund_gap:"10",premium_room:"0",postponed:0,
    insurance:"0",buyer_support:"0",maker_support:"0",
  }});
  await user.click(screen.getByLabelText("Адаптивный резерв"));
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(await screen.findByText("Цель на месяц")).toBeVisible();
  expect(redistributeInsurance).toHaveBeenLastCalledWith("p",expect.objectContaining({
    sharing:expect.objectContaining({adaptive:{window:6,insurance_bps:2500,priority_bps:5000}}),
  }));
  await user.click(screen.getByLabelText("Перераспределить остатки"));
  expect(screen.queryByText("Предложение по остаткам")).toBeNull();
  await user.click(screen.getByRole("button",{name:"Добавить поставщика"}));
  expect(screen.queryByText(/Распределение бюджета/)).toBeNull();
  expect(screen.getAllByLabelText("Покупатель")).toHaveLength(2);
  await user.selectOptions(screen.getAllByLabelText("Производитель")[1]!, "seller");
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(screen.getByRole("alert")).toHaveTextContent("Выберите разные стороны");
  await user.click(screen.getAllByRole("button",{name:"Убрать заказ"})[1]!);
  await user.clear(price);
  await user.type(price,"5,99");
  await user.click(screen.getByRole("button",{name:"Рассчитать план"}));
  expect(screen.getByRole("alert")).toHaveTextContent("Цена должна покрывать");
  expect(coordinateInsurance).toHaveBeenCalledTimes(1);
  expect(proposeInsurance).not.toHaveBeenCalled();
});
