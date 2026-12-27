import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import i18n from "./i18n";
import { continuityRequest, ContinuityResults, newContinuity } from "./ContinuityPlan";
import { newStages, RestartResults, stageRequest } from "./RestartPlan";

describe("protected production funding",()=>{
  it("restricts grants to independent contributors and keeps exact quantities",()=>{
    const context={members:["backup","aid"],backers:["aid"],primary:{M1:"farm"},period:1};
    const draft={...newContinuity(),enabled:true,limit:"2,15",fund:[{member:"aid",cap:"3,50"}]};
    expect(continuityRequest(draft,context)?.fund).toEqual({aid:"3.50"});
    expect(continuityRequest(draft,context)?.limit).toBe("2.15");
    expect(continuityRequest({...draft,fund:[...draft.fund,...draft.fund]},context)).toBeNull();
    expect(continuityRequest({...draft,fund:[{member:"farm",cap:"5"}]},context)).toBeNull();
    expect(continuityRequest({...draft,repeats:{2:{material:"M1",accepted:"2500",supplier:"farm"}}},
      {...context,period:2})).toBeNull();
    expect(continuityRequest({...draft,enabled:false},context)).toBeUndefined();
  });

  it("distinguishes an actual repeated shortfall from an unmatched failure",async()=>{
    await i18n.changeLanguage("ru");
    render(<ContinuityResults name={id=>id} amount={v=>v} money={v=>v+" ЕД"} units={{M1:"кг"}}
      data={{locked:{Артель:"12"},spent:"8",remaining:"4",contributions:{Артель:"8"},readiness:"stock",
        skipped:[3],windows:[2,3].map(period=>({period,paths:{M1:["Ферма","Склад"]},charges:{M1:"8"},
          grant:period===2?"8":"0",remaining:"4",checked:2,switched:["M1"],rejected:{outage:1}})),
        failures:[{period:2,day:"2030-02-01",supplier:"Ферма",material:"M1",
          order:{recipient:"Мельница",ordered:"4",accepted:"1",invoice:"8",earned:"2",prepaid:"4",
            held:"4",unlocked:"4",exposed:"2",covered:"0",refunded:"2",due:"0"}}]}}/>);
    expect(screen.getByText(/Артель · выделено 12 ЕД, израсходовано 8 ЕД/)).toBeInTheDocument();
    expect(screen.getByText(/Запас сырья ещё не восстановлен/)).toBeInTheDocument();
    expect(screen.getByText(/Повторный срыв · M1 · Ферма/)).toBeInTheDocument();
    expect(screen.getByText(/Повторный срыв пропущен/)).toBeInTheDocument();
    expect(screen.getAllByText(/Ферма ← Склад/)).toHaveLength(2);
  });

  it("validates parties, units and cover before submitting a partial delivery",()=>{
    const draft={...newStages(),enabled:true,accepted:"2000",pledges:[{member:"g",limit:"2,10"}]};
    expect(stageRequest(draft,[],"M1",true)).toBeNull();
    expect(stageRequest({...draft,pledges:[...draft.pledges,...draft.pledges]},["g"],"M1",true)).toBeNull();
    expect(stageRequest(draft,["g"],"goods",false)).toBeNull();
    const request=stageRequest(draft,["g"],"M1",false);
    expect(request?.stages?.pledges).toEqual({g:"2.10"});
    expect(request?.recovery?.immediate_cover).toBe(false);
    expect(stageRequest({...draft,immediate:true},["g"],"M1",true)?.recovery?.immediate_cover).toBe(true);
    expect(stageRequest(draft,["g"],"",true)?.recovery).toBeUndefined();
    expect(stageRequest({...draft,enabled:false},[],"goods",true)).toEqual({});
  });

  it("distinguishes release, participant payments, supplier debt and the reason for stopping",async()=>{
    await i18n.changeLanguage("ru");
    render(<RestartResults name={id=>id} money={x=>x+" ЕД"} amount={x=>x} product="шт" units={{M1:"кг"}}
      fault={{supplier:"Ферма",material:"M1",failed_at:"2030-02-09",ready_at:"2030-02-11",
        restarted:null,exposed:"2",covered:"1",refunded:"0",refund_due:"1",loan_due:"0",loan_paid:"0",
        covered_at:"2030-02-25",contributions:{"Артель":"1"},wear_gap:"0",replacement_cost:"6",repair_spent:"0",
        sales:"80",lost_sales:"40",stopped_sales:"80",stopped_arrears:"0",external:"40",wear:"0",
        delayed:0,closing:{},orders:[{recipient:"Мельница",accepted:"1",ordered:"4",invoice:"8",earned:"2",
          prepaid:"4",held:"4",unlocked:"4",exposed:"2",covered:"1",refunded:"0",due:"1"}],
        periods:[2,3].map(n=>({number:n,action:n===2?"incident":"idle",reason:n===2?null:"claims",
          through:n===2?"2030-02-25":"2030-03-25",sales:n===2?"40":"0",draw:"0",stock:{M1:"5"},
          shortage:{M1:"3"},old_arrears:"0",refund_due:"1",loan_due:"0",buyer_gap:"0",start_gap:"0",repair_gap:"2",reserved:"0",funds:"120",
          external:"40",wear:"0",repair_spent:"0"}))}}/>);
    expect(screen.getByText(/Мельница · принято 1 из 4 кг/)).toBeInTheDocument();
    expect(screen.getByText(/Всего разблокировано 4 ЕД/)).toBeInTheDocument();
    expect(screen.getByText(/Взнос на покрытие · Артель · 1 ЕД/)).toBeInTheDocument();
    expect(screen.getByText(/Осталось вернуть · 1 ЕД/)).toBeInTheDocument();
    expect(screen.getAllByText(/На восстановление недостаёт 2 ЕД/)).toHaveLength(2);
    expect(screen.getByText(/К началу периода остался долг/)).toBeInTheDocument();
  });
});
