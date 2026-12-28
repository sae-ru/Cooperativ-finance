import {fireEvent, render, screen, within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {expect, it, vi} from "vitest";
import type {components} from "./api/schema";
import {StabilityFields, stabilityError, stabilityInput} from "./ForecastStability";
import {ContingencyComparison, IncidentReport} from "./ProductionIncidents";
import i18n from "./i18n";

it("keeps group events separate, validates group membership and submits explicit zeros", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  render(<form aria-label="trial">
    <input name="months" defaultValue="12"/>
    <input name="selection_lookback" defaultValue="8"/>
    <StabilityFields reset={vi.fn()}/>
  </form>);
  const data = () => new FormData(screen.getByRole<HTMLFormElement>("form"));
  await user.click(screen.getByLabelText("Проверять устойчивость выбора и доступность линий"));
  await user.click(screen.getByLabelText("Учитывать аварии оборудования и финансирование расширения"));
  const enable = screen.getByLabelText("Выбирать запасных поставщиков по ожидаемой выгоде");
  await user.click(enable);
  await user.click(screen.getByRole("button", {name:"Добавить общий объект"}));
  await user.click(screen.getByLabelText("Линия 2"));
  expect(stabilityError(data())).toBe("backup.invalid");
  await user.click(screen.getByLabelText("Линия 5"));
  await user.click(screen.getByRole("button", {name:"Добавить аварию на объекте"}));
  expect(stabilityError(data())).toBeNull();
  fireEvent.change(screen.getByLabelText("Длительность события, мес."), {target:{value:"2"}});
  expect(stabilityError(data())).toBe("backup.invalid");
  fireEvent.change(screen.getByLabelText("Месяц начала события"), {target:{value:"11"}});
  fireEvent.change(screen.getByLabelText("Доля покупателя в цене брони, б. п."), {target:{value:"0"}});
  fireEvent.change(screen.getByLabelText("Возврат авансов каждые N месяцев"), {target:{value:"0"}});
  await user.click(screen.getByLabelText("Задать цены запасных мест по линиям вместо общей ставки"));
  fireEvent.change(screen.getByLabelText("Линия 1, б. п. цены партии"), {target:{value:"12"}});
  expect(stabilityError(data())).toBeNull();
  const policy = stabilityInput(data()).contingency;
  expect(policy?.economics).toMatchObject({
    buyer_bps:0, refund_every:0, advance_units:1, groups:[{lines:[2,5],risk_bps:8000}],
    incidents:[{group:1,start:11,months:2,remaining:0}], standby_bps:[12,...Array(11).fill(5)],
  });
  expect(policy?.economics?.warnings).toBeUndefined();
  expect(policy?.incidents).toBeUndefined();
  await user.click(enable);
  expect(stabilityInput(data()).contingency?.economics).toBeUndefined();
});

it("explains quote refusals, buyer invoices and refunds separately from the realized gain", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  const emergency: components["schemas"]["Emergency"] = {
    installed:3,broken:0,physical_denied:0,unfunded:0,granted:1,cash_draw:3,paid:"0.8",credit:"0",
    standby:1,standby_lost:0,standby_cost:"0.04",made:1,received:1,
  };
  const totals: components["schemas"]["Allocation"] = {
    buyer:{fee:"0.016",paid:"0",draw:0,due:"0.016",change:"0"},
    maker:{fee:"0.024",paid:"0.024",draw:1,due:"0",change:"0.176"},
    cash_back:3,refunded:"2.2",rush_change:"0",
  };
  const economics = {totals,candidates:2,shared:1,rejected:1,selected_shared:0,expected_net:"1.16"};
  const quote = {buyer:1,lot:1,slot:1,maker:7,signal:"0.8",unmet:"0.5",ready:"1",survival:"1",
    groups:[],opportunity:"0",fee:"0.04",net:"1.16"};
  const issued: components["schemas"]["ForecastOutcome"] = {
    error:1,shortfall:1,produced:2,current:1,additional:0,recovered:0,waiting:0,lost:0,
    net_margin:"2.16",value:"6.16",emergency,economics,
    costs:{booking:"0.04",rush:"0.8",total:"0.84",idle:0,blocked:0,changes:0,
      over:0,under:1,unused:"0"},
  };
  render(<>
    <IncidentReport month={12} incident={{
      lines:[emergency],totals:emergency,routes:[],
      economics:{lines:[totals],totals,warnings:[],incidents:[1],decision:{
        samples:8,candidates:2,shared:1,rejected:1,selected:[quote],
        best_rejected:{...quote,maker:5,net:"-0.04",survival:"0",groups:[1]},
      }},
    }}/>
    <ContingencyComparison stress={{issued,static:issued,exact:issued,contingency:{
      reactive:{...issued,value:"7"},zero_budget:issued,external:issued,intact:issued,
      unfiltered:issued,blind:issued,retained:issued,producer_only:issued,
    }}}/>
  </>);
  await user.click(screen.getByText("Почему выбраны эти поставщики"));
  expect(screen.getByText(/Лучший вариант ниже/)).toHaveTextContent("-0,04");
  expect(screen.getByText(/Покупатель № 1, партия 1/)).toHaveTextContent("1,16");
  await user.click(screen.getByText("Расходы на бронь и возвраты по участникам"));
  const ledger = screen.getByRole("table",{name:"Расходы на бронь и возвраты по участникам"});
  expect(within(ledger).getByText("2,2")).toBeVisible();
  expect(screen.getByText(/Осталось оплатить за бронь/)).toHaveTextContent("0,016");
  expect(screen.getByText(/Фактическая разница/)).toHaveTextContent("-0,84");
  expect(screen.getByText("Без учёта общих рисков")).toBeVisible();
});
