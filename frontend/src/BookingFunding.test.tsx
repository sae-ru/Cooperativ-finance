import {fireEvent, render, screen, within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {expect, it, vi} from "vitest";
import {BackupComparison} from "./BackupEconomics";
import {FundingReview} from "./BookingFunding";
import {StabilityFields, stabilityError, stabilityInput} from "./ForecastStability";
import type {components} from "./api/schema";
import i18n from "./i18n";

it("requires explicit donor entries and validates account scope, expiry and withdrawal", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  render(<form aria-label="trial">
    <input name="months" defaultValue="12"/>
    <input name="selection_lookback" defaultValue="8"/>
    <StabilityFields reset={vi.fn()}/>
  </form>);
  const data = () => new FormData(screen.getByRole<HTMLFormElement>("form"));
  const funding = () => stabilityInput(data()).contingency?.economics?.funding;
  await user.click(screen.getByLabelText("Проверять устойчивость выбора и доступность линий"));
  await user.click(screen.getByLabelText("Учитывать аварии оборудования и финансирование расширения"));
  await user.click(screen.getByLabelText("Выбирать запасных поставщиков по ожидаемой выгоде"));
  expect(funding()).toBeUndefined();
  const toggle = screen.getByLabelText("Калибровать выгоду и подтверждать только оплаченную бронь");
  await user.click(toggle);
  expect(funding()).toEqual({lookback:12, prior_bps:2500, prior_lots:2});
  const add = screen.getByRole("button", {name:"Добавить согласие участника"});
  const change = (label: string, value: string, index = 0) =>
    fireEvent.change(screen.getAllByLabelText(label)[index]!, {target:{value}});
  change("Начальная доля ожидаемой выгоды, б. п.", "0");
  for (let i=0;i<2;i++) {
    await user.click(add);
    change("Номер линии", "4", i);
    change("Лимит помощи в месяц", "2", i);
    change("Лимит помощи за весь срок", "5", i);
  }
  expect(stabilityError(data())).toBe("fund.invalid");
  change("Счёт добровольца", "buyer", 1);
  change("По какой месяц включительно", "13", 1);
  expect(stabilityError(data())).toBe("fund.invalid");
  change("По какой месяц включительно", "2", 1);
  change("С какого месяца", "3", 1);
  expect(stabilityError(data())).toBe("fund.invalid");
  change("По какой месяц включительно", "7", 1);
  expect(stabilityError(data())).toBeNull();
  await user.click(screen.getByRole("button", {name:"Исключить согласие № 1"}));
  expect(funding()).toEqual({
    prior_bps:0, prior_lots:2, lookback:12,
    pledges:[{role:"buyer",line:4,monthly:2,limit:5,start:3,through:7}],
  });
  await user.click(toggle);
  expect(funding()).toBeUndefined();
  await user.click(toggle);
  expect(funding()?.pledges).toBeUndefined();
});

it("explains calibration and shows grants only once per pair and seat type", async () => {
  await i18n.changeLanguage("ru");
  const gift = {role:"maker",line:1,recipient:"buyer",target:2,standby:true,amount:"0.016"} as const;
  render(<FundingReview fmt={String} month={{
    gifts:[gift,gift], calibration:{months:5,lots:2,expected:"2.4",realized:"0",factor:"0.125",
      positive_months:0,limited:false},
    lines:[{requested:2,reserved:1,buyer_charge:"0",buyer_room:"0",
      maker_room:"3",maker_charge:"0.1"}],
    declined_fees:1,declined_work:0,unfunded:"0.12",
  }}/>);
  fireEvent.click(screen.getByText("Проверка средств и калибровка"));
  expect(screen.getByText(/За 5 закрытых месяцев/)).toHaveTextContent("0.125");
  expect(screen.getByText(/Изготовитель № 1 → Покупатель № 2/)).toHaveTextContent("0.032");
  expect(within(screen.getByRole("table")).getByText("2")).toBeVisible();
});

it("compares the calibrated plan to its constant prior and shows carried debt separately", async () => {
  await i18n.changeLanguage("ru");
  const account = {fee:"1",paid:"1",due:"0",draw:1,change:"0"};
  const totals = {buyer:account, maker:account, cash_back:0,refunded:"0",rush_change:"0"};
  const economics = {totals,candidates:1,shared:0,rejected:0,selected_shared:0,expected_net:"0.26"};
  const issued: components["schemas"]["ForecastOutcome"] = {
    error:0,shortfall:0,produced:1,current:1,additional:0,recovered:0,waiting:0,lost:0,
    net_margin:"2",value:"2",costs:{booking:"2",unused:"0",rush:"0",total:"2",
      idle:0,blocked:0,changes:0,over:0,under:0},
    emergency:{installed:3,broken:0,physical_denied:0,unfunded:0,granted:0,cash_draw:0,paid:"0",
      credit:"0",standby:1,standby_lost:0,standby_cost:"0.04",made:1,received:1},
    economics:{...economics, funding:{requested:2,reserved:1,declined_work:0,
      declined_fees:1,unfunded:"0.1",donated:"0.2",raw_net:"1.16"}},
  };
  const invoiced = {...issued, economics:{...economics,
    totals:{...totals, buyer:{...account, paid:"0.5", due:"0.5"}}}};
  render(<BackupComparison stress={{issued,static:issued,exact:issued,contingency:{
    reactive:issued, zero_budget:issued, external:issued, intact:issued, invoiced,
    uncalibrated:issued, prior_only:issued, self_funded:issued,
  }}}/>);
  expect(screen.getByText(/Подтверждено основных мест/)).toHaveTextContent("1,16");
  expect(screen.getByText("Только начальная поправка")).toBeVisible();
  expect(screen.getByRole("row", {name:/С переносом неоплаченных счетов/})).toHaveTextContent("0,5");
});
