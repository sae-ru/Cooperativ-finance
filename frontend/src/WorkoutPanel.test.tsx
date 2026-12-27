import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, expect, it, vi } from "vitest";
import { WorkoutPanel } from "./WorkoutPanel";
import * as exchange from "./api/exchange";
import i18n from "./i18n";

vi.mock("./api/exchange", async (original) => ({
  ...await original<typeof import("./api/exchange")>(),
  getWorkout: vi.fn(), agreeWorkout: vi.fn(), submitFulfillment:vi.fn(),
}));

beforeEach(async () => {
  vi.clearAllMocks();
  await i18n.changeLanguage("ru");
});

function show() {
  return render(<QueryClientProvider client={new QueryClient()}>
    <WorkoutPanel id="debt" unit="TC" side="RECEIVE" version={2} />
  </QueryClientProvider>);
}

it("requests only an opened plan and pins the creditor decision to the displayed terms", async () => {
  const user = userEvent.setup();
  const hash = "sha256:" + "a".repeat(64);
  vi.mocked(exchange.getWorkout).mockResolvedValue({
    status:"PROPOSED", can_decide:true, can_propose:false, version:2, remaining:"12",
    start:"2030-01-01", periods:2, interval_days:7, principal:"12",proposal_hash:hash,
    progress:{status:"WAITING",paid:"0",due_now:"0",future:[
      {due:"2030-01-08", amount:"6"}, {due:"2030-01-15", amount:"6"},
    ]},
  });
  show();
  expect(exchange.getWorkout).not.toHaveBeenCalled();
  await user.click(screen.getByText("График погашения"));
  expect(await screen.findByText("2030-01-15")).toBeInTheDocument();
  expect(screen.queryByText("Предложить график")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button",{ name:"Согласовать график" }));
  await waitFor(() => expect(exchange.agreeWorkout).toHaveBeenCalledWith("debt",{approve:true,proposal_hash:hash}));
});

it("uses the version of the reviewed outstanding balance for a proposal", async () => {
  const user = userEvent.setup();
  vi.mocked(exchange.getWorkout).mockResolvedValue({
    status:"AVAILABLE",can_propose:true,can_decide:false,remaining:"24.25",version:3,
  });
  show();
  await user.click(screen.getByText("График погашения"));
  await user.type(await screen.findByLabelText("Число взносов"),"3");
  await user.type(screen.getByLabelText("Интервал в днях"),"10");
  await user.click(screen.getByRole("button",{name:"Предложить график"}));
  await waitFor(() => expect(exchange.agreeWorkout).toHaveBeenCalledWith("debt",{expected_version:3,periods:3,interval_days:10}));
});

it("records only a valid actual payment and honors the original evidence requirement", async () => {
  const user = userEvent.setup();
  vi.mocked(exchange.getWorkout).mockResolvedValue({
    status:"ON_TRACK",can_propose:false,can_decide:false,remaining:"24.25",version:3,
  });
  const refresh = vi.fn().mockResolvedValue(undefined);
  const row = {id:"debt",version:3,unit_symbol:"TC",direction:"OWE" as const,
    cooperative_id:"coop",fulfillment_place:"Desk",evidence_required:false};
  render(<QueryClientProvider client={new QueryClient()}>
    <WorkoutPanel id="debt" unit="TC" version={3} side="OWE" participant={{row,refresh}} />
  </QueryClientProvider>);
  await user.click(screen.getByText("График погашения"));
  const field = await screen.findByLabelText("Сумма платежа");
  const send = screen.getByRole("button",{name:"Предъявить платёж"});
  await user.type(field,"24,26");
  expect(send).toBeDisabled();
  await user.clear(field);
  await user.type(field,"4,25");
  expect(send).toBeEnabled();
  await user.click(send);
  await waitFor(() => expect(exchange.submitFulfillment).toHaveBeenCalledWith(row,expect.objectContaining({
    quantity:"4.25",evidence_ids:[],
  })));
  expect(exchange.agreeWorkout).not.toHaveBeenCalled();
});
