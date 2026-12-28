import {render, screen} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import {expect, it} from "vitest";
import type {components} from "./api/schema";
import {SelectionResults} from "./ForecastSelection";
import {StabilityEffects} from "./ForecastStability";
import i18n from "./i18n";

it("separates slot estimates, observed refusals and matched whole-period effects", async () => {
  await i18n.changeLanguage("ru");
  const user = userEvent.setup();
  const physical = {
    available:1, flexible:0, own:1, requested:2, granted:0, denied:2, rerouted:1,
    unmet:1, quota:0, used:0, earned:"0",
  };
  const issued = {
    error:2, shortfall:2, produced:2, current:1, additional:0, recovered:0, waiting:1, lost:0,
    net_margin:"0", value:"7", physical,
    costs:{booking:"0", total:"0", rush:"0", idle:0, blocked:0, unused:"0", changes:0, over:0, under:2},
  };
  const choice: components["schemas"]["ForecastChoice"] = {
    method:"WINDOW", months:4, switched:false, spare:{slots:8, value:"4"},
    scores:[{method:"WINDOW", value:"40"}, {method:"LAST", value:"43"}],
    review:{reason:"FRAGILE", wins:2, months_held:4, lead:"3", without_best:"1",
      early_lead:"0", late_lead:"3", hurdle:"0.4"},
    lines:[{predicted:1, reserved:1, lower:0, upper:3, samples:3, weights:[0,3,0,1],
      expected_cost:"0.005", blocked_value:"0",
      estimate:{slots:4, used:1, earned:"3", unit_value:"0.625", scenarios:4,
        denied_scenarios:1, expected_loss:"2"}}],
  };
  const audit: components["schemas"]["SelectionAudit"] = {
    evaluated:1, covered:1, sufficient:0, width:3, switches:0,
    timeline:[choice], next_month:choice, manual:issued, methods:[],
    stability:{unguarded:{...issued, value:"6"}, pooled:{...issued, value:"8"},
      unrestricted:{...issued, value:"12", produced:3}, unguarded_switches:1, prevented:1, fallbacks:0},
  };
  render(<>
    <SelectionResults audit={audit} index={0} lines={[physical]} />
    <StabilityEffects stress={{selection:audit, issued, static:issued, exact:issued}} />
  </>);
  expect(screen.getByText(/Преимущество не выдержало/)).toBeVisible();
  expect(screen.getByText(/Оценка места с учётом сети/)).toHaveTextContent("0,625");
  expect(screen.getByText("К выбору без защиты").nextElementSibling).toHaveTextContent("+1");
  expect(screen.getByText("К единой оценке места").nextElementSibling).toHaveTextContent("-1");
  expect(screen.getAllByText("Отказано в срочных местах")).toHaveLength(2);
  expect(screen.getByText("Линия 1 по итогам месяца 1")).toBeVisible();
  await user.click(screen.getByRole("button", {name:/После опыта/}));
  expect(screen.queryByText("Линия 1 по итогам месяца 1")).toBeNull();
  expect(screen.getAllByText("Отказано в срочных местах")).toHaveLength(1);
});
