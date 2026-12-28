import {fireEvent, render, screen, within} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {expect, it, vi} from "vitest";
import type {components} from "./api/schema";
import {StabilityFields, stabilityError, stabilityInput} from "./ForecastStability";
import {ContingencyComparison, IncidentReport} from "./ProductionIncidents";
import i18n from "./i18n";

it("keeps warning and failure calendars separate and accepts a zero funding limit", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup(), reset = vi.fn();
  render(<form aria-label="trial">
    <input name="months" defaultValue="12" />
    <input name="selection_lookback" defaultValue="8" />
    <StabilityFields reset={reset} />
  </form>);
  const data = () => new FormData(screen.getByRole<HTMLFormElement>("form"));
  await user.click(screen.getByLabelText("Проверять устойчивость выбора и доступность линий"));
  expect(stabilityInput(data()).contingency).toBeUndefined();
  await user.click(screen.getByLabelText("Учитывать аварии оборудования и финансирование расширения"));
  expect(stabilityInput(data()).contingency).toEqual({anticipate:true,remember:true,rush_budget:1});
  await user.click(screen.getByRole("button", {name:"Добавить аварию"}));
  expect(stabilityInput(data()).contingency?.warnings).toBeUndefined();
  await user.click(screen.getByRole("button", {name:"Добавить предупреждение"}));
  expect(reset).toHaveBeenCalledTimes(2);
  fireEvent.change(screen.getByLabelText("Бюджет срочных мест на линию в месяц"), {target:{value:"0"}});
  const starts = screen.getAllByLabelText("Месяц начала события");
  fireEvent.change(starts[1]!, {target:{value:"11"}});
  expect(stabilityError(data())).toBe("incident.invalid");
  fireEvent.change(starts[1]!, {target:{value:"10"}});
  const lines = screen.getAllByLabelText("Затронуто линий подряд");
  fireEvent.change(lines[1]!, {target:{value:"12"}});
  await user.click(screen.getByLabelText("Учитывать отказ прошлого месяца"));
  expect(stabilityError(data())).toBeNull();
  expect(stabilityInput(data()).contingency).toEqual({
    anticipate:true, remember:false, rush_budget:0,
    warnings:[{start:9,months:3,first_line:1,lines:4,remaining:0}],
    incidents:[{start:10,months:3,first_line:1,lines:12,remaining:0}],
  });
  await user.click(screen.getByRole("button", {name:"Убрать последнюю аварию"}));
  expect(stabilityInput(data()).contingency?.incidents).toBeUndefined();
});

it("shows lost bookings, named routes and the distinction between cash and paid fees", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  const emergency: components["schemas"]["Emergency"] = {
    installed:2, broken:2, physical_denied:2, unfunded:1, granted:1, cash_draw:1, paid:"0.1",
    credit:"0.9", standby:1, standby_lost:1, standby_cost:"0.005", made:0, received:0,
  };
  const issued: components["schemas"]["ForecastOutcome"] = {
    error:3,shortfall:4,produced:1,current:0,additional:0,recovered:0,waiting:3,lost:0,
    net_margin:"-0.105",value:"3.895",emergency,
    costs:{booking:"0.005",rush:"0.1",total:"0.105",idle:1,blocked:1,changes:0,
      over:0,under:3,unused:"0.005"},
  };
  render(<>
    <IncidentReport month={9} incident={{
      lines:[emergency], totals:emergency, routes:[
        {buyer:2,maker:1,planned:1,delivered:0,status:"EQUIPMENT"},
      ],
    }}/>
    <ContingencyComparison stress={{issued, static:issued, exact:issued,
      contingency:{reactive:issued, intact:{...issued,produced:3}, zero_budget:issued, external:issued}}} />
  </>);
  expect(screen.getByText("2 / 3")).toBeVisible();
  await user.click(screen.getByText("Отказы и расчёты по каждой линии"));
  const ledger = screen.getByRole("table", {name:"Отказы и расчёты по каждой линии"});
  expect(within(ledger).getByRole("cell", {name:"0,9"})).toBeVisible();
  expect(within(ledger).getByRole("cell", {name:"0,1"})).toBeVisible();
  await user.click(screen.getByText("Заранее назначенные поставщики"));
  expect(screen.getByText("Поломка у запасного поставщика")).toBeVisible();
  expect(screen.getByText(/Покупатель № 2, линия № 1/)).toBeVisible();
  expect(screen.getByText(/производители выделили 1/)).toHaveTextContent("0,9");
  const table = screen.getByRole("table", {name:"Аварии, резервные поставщики и финансирование"});
  expect(within(table).getByText("Без раннего переноса")).toBeVisible();
  expect(within(table).getByText("Платит внешняя сторона")).toBeVisible();
  expect(within(table).getByText("Без поломок")).toBeVisible();
});
