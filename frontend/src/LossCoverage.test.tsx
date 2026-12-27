import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it, vi } from "vitest";

import { type CoveragePlan, type RiskPolicy, stressLoss } from "./api/risk";
import i18n from "./i18n";
import { LossStress } from "./LossCoverage";

vi.mock("./api/risk", () => ({ stressLoss: vi.fn() }));

it("keeps the simulation separate and clears stale results when an input changes", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  const plan: CoveragePlan = {
    net: "100", waiting: false, layers: {}, limits: {},
    scenarios: [
      { order: "ROLE_FIRST_V1", role: "60", debtor: "30", surety: "10", uncovered: "0", amounts: {} },
      { order: "GUARANTEE_FIRST", role: "0", debtor: "30", surety: "70", uncovered: "0", amounts: {} },
    ],
  };
  vi.mocked(stressLoss).mockResolvedValueOnce(plan).mockResolvedValueOnce({...plan, waiting:true});
  render(
    <QueryClientProvider client={new QueryClient()}>
      <LossStress policies={[{id:"abc", denomination:"COOP", status:"ACTIVE"} as RiskPolicy]} />
    </QueryClientProvider>,
  );
  await user.click(screen.getByText("Стресс-тест покрытия убытков"));
  expect(stressLoss).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", {name:"Сравнить очередность"}));
  expect(await screen.findByText("Сначала должник и поручители")).toBeVisible();
  expect(screen.getByText("70")).toBeVisible();
  await user.click(screen.getByLabelText("Апелляция не завершена"));
  expect(screen.queryByText("70")).not.toBeInTheDocument();
  await user.click(screen.getByRole("button", {name:"Сравнить очередность"}));
  expect(stressLoss).toHaveBeenLastCalledWith("abc", expect.objectContaining({
    appeal_pending:true, sureties:["50","30"], returned:"20", loss:"120",
  }));
  expect(await screen.findByText(/до окончания апелляции/)).toBeVisible();
});
