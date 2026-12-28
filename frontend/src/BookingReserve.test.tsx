import {fireEvent, render, screen, within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {expect, it, vi} from "vitest";
import {FundingFields, fundingInput, invalidPledges} from "./BookingFunding";
import {PoolComparison, PoolMonth} from "./BookingReserve";
import type {components} from "./api/schema";
import i18n from "./i18n";

it("separates reserve consent from direct gifts, including limits, zeroes and withdrawal", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  render(<form aria-label="policy"><FundingFields reset={vi.fn()}/></form>);
  const read = () => fundingInput(new FormData(screen.getByRole<HTMLFormElement>("form")));
  await user.click(screen.getByLabelText("Калибровать выгоду и подтверждать только оплаченную бронь"));
  expect(read()?.pool).toBeUndefined();
  const toggle = screen.getByLabelText("Накапливать добровольный фонд бронирования");
  await user.click(toggle);
  expect(read()?.pool?.contributors).toBeUndefined();
  const maker = screen.getByLabelText("Изготовитель № 2");
  await user.click(maker);
  fireEvent.change(screen.getByLabelText("Предел выплат за месяц, б. п. цели"), {target:{value:"0"}});
  fireEvent.change(screen.getByLabelText("По какой месяц включительно"), {target:{value:"10"}});
  await user.click(screen.getByRole("button",{name:"Добавить ограничение ликвидности"}));
  expect(read()?.pool).toMatchObject({
    target:12, floor:0, payout_bps:0, max_share_bps:2500, horizon:12,
    contributors:[{role:"maker",line:2,monthly:1,limit:4,start:1,through:10}],
    holds:[{start:8,months:3,blocked_bps:10000}],
  });
  expect(invalidPledges(read()!,9)).toBe(true);
  expect(invalidPledges(read()!,12)).toBe(false);
  await user.click(screen.getByRole("button",{name:"Добавить согласие участника"}));
  fireEvent.change(screen.getByLabelText("Номер линии"), {target:{value:"2"}});
  expect(invalidPledges(read()!,12)).toBe(true);
  await user.click(maker);
  expect(read()?.pool?.contributors).toBeUndefined();
  await user.click(screen.getByRole("button",{name:"Убрать последнее ограничение"}));
  expect(read()?.pool?.holds).toBeUndefined();
  await user.click(toggle);
  expect(read()?.pool).toBeUndefined();
});

it("shows a donor break, reserve balance and the actual recipient of a scarce seat", async () => {
  await i18n.changeLanguage("ru");
  render(<PoolMonth fmt={String} pool={{
    opening:"2", spent:"0.04", deposited:0, closing:"1.96", blocked_bps:10000,
    affected:1, common:true, budget:"1",
    donors:[{line:1,role:"maker",free:"8",allowed:0,deposit:0,resting:true,
      cumulative:2,remaining:1,streak:0}],
    claims:[{buyer:3,maker:7,lot:1,standby:true,protected:true,shortfall:"0.04",
      buyer_paid:"0.016",maker_paid:"0.024",demand:"1",rush_chance:"0",immediate:"0.1",
      follow_up:"0.1",persistence:"0.3",projected:"0.23"}],
  }}/>);
  fireEvent.click(screen.getByText("Баланс фонда и распределение денег"));
  expect(screen.getByText(/На открытии 2/)).toHaveTextContent("1.96");
  expect(screen.getByText(/Вне бюджета выплат осталось 1 /)).toHaveTextContent("бюджета — 0.96");
  expect(screen.getByText(/обязательная пауза/)).toBeVisible();
  expect(screen.getByText(/3 → 7/)).toBeVisible();
  expect(screen.getByRole("listitem")).toHaveTextContent("фонд внёс 0.04");
});

it("distinguishes the first skipped payout from a full replay without a reserve", async () => {
  await i18n.changeLanguage("ru");
  const account = {fee:"1",paid:"1",due:"0",draw:1,change:"0"};
  const totals = {buyer:account, maker:account, cash_back:0,refunded:"0",rush_change:"0"};
  const result: components["schemas"]["ForecastOutcome"] = {
    error:0,shortfall:0,produced:1,current:1,additional:0,recovered:0,waiting:0,lost:0,
    net_margin:"2",value:"2",costs:{booking:"2",unused:"0",rush:"0",total:"2",
      idle:0,blocked:0,changes:0,over:0,under:0},
    economics:{totals,candidates:1,shared:0,rejected:0,selected_shared:0,expected_net:"0.26",
      funding:{requested:2,reserved:1,declined_work:0,declined_fees:0,
        unfunded:"0.1",donated:"0",raw_net:"1.16",
        pool:{deposited:4,spent:"0.5",closing:"3.5",peak:"4",shortage_months:1,
          exhausted_months:0,rests:1,largest_donor:1,rescued:2,cancelled:1,
          avoided:"2.5",exposure:"1.4"}}},
  };
  render(<PoolComparison fmt={String} stress={{issued:result,static:result,exact:result,
    pool:{no_pool:{...result,value:"1.24"},immediate:result,rotation:{...result,value:"2.4"},cancellation:[
      {month:8,months:1,estimated:"1.2",realized:"-0.1",output:0,rush:"0.4"},
    ]}}}/>);
  expect(screen.getByRole("row",{name:/Без накопления/})).toHaveTextContent("0.76");
  expect(screen.getByText(/ротация без прогноза/)).toHaveTextContent("0.4 больше ценности");
  fireEvent.click(screen.getByText(/Что изменится при пропуске выплаты/));
  const table = screen.getByRole("table",{name:/Что изменится при пропуске выплаты/});
  expect(within(table).getByText("-0.1")).toBeVisible();
});
