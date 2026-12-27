import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import i18n from "./i18n";
import { newOutlook, outlookRequest, OutlookResults } from "./OutlookPlan";

describe("monthly production",()=>{
  it("requires explicit funding, finite caps and one known failure per month",()=>{
    const ctx={members:["aid","backup"],backers:["aid"],primary:{M1:"farm"},period:3};
    const draft=newOutlook();
    expect(outlookRequest(draft,ctx)).toBeUndefined();
    const supply={...draft.supply,enabled:true,fund:[{member:"aid",cap:"12,80"}],limit:"6,25"};
    const crisis={month:"20",material:"M1",supplier:"farm",accepted:"2500"};
    const active={...draft,supply,months:"24",monthly:"2,55",target:"8",premium:"250",diversify:true,crises:[crisis]};
    expect(outlookRequest(active,ctx)).toEqual({months:24,target:"8",monthly:"2.55",outage_days:84,
      limit:"6.25",fund:{aid:"12.80"},diversify:true,premium_bps:250,alternatives:[],
      crises:[{month:20,material:"M1",accepted_bps:2500,supplier:"farm"}]});
    const linked={...supply,alternatives:[{material:"M1",price:"2",days:"3",stages:[
      {member:"backup",capacity:"4",days:"1",external:"0",upstream:"1"},
      {member:"mill",capacity:"4",days:"1",external:"0",upstream:""}]}]};
    const upstream=outlookRequest({...active,supply:linked,crises:[{...crisis,supplier:"mill"}]},
      {...ctx,members:[...ctx.members,"mill"]});
    expect(upstream?.crises?.[0]?.supplier).toBe("mill");
    for (const change of [{months:"19"},{monthly:"0"},{target:""},{premium:"10001"},
      {crises:[crisis,crisis]},{crises:[{...crisis,supplier:"missing"}]}])
      expect(outlookRequest({...active,...change},ctx)).toBeNull();
  });

  it("distinguishes a paid order, an idle month and the final reserve release",async()=>{
    await i18n.changeLanguage("ru");
    const id=(x:string)=>x;
    const data={through:"2033-01-30",running:1,longest_pause:11,ready:false,readiness:"stock",sales:"12",lost_sales:"132",
      external:"1",wear:"0",funds:"92",deposited:"10",spent:"3",returned:"7",refills:1,
      deposits:{aid:"10"},contributions:{aid:"3"},budgets:{buyer:"0"},
      sources:{M1:{ordered:{farm:"4"},links:{farm:"4"},peak_bps:10000}},failures:[],skipped:[12],
      exposed:"0",refunded:"0",refund_due:"0",delayed:0,closing:{buyer:"20"},
      periods:[{month:12,start:"2032-12-31",through:"2033-01-30",action:"idle",reason:"budget",sales:"0",
        paths:{},purchased:{},cost:"0",premium:"0",stock:{M1:"8"},shortage:{},deposit:"0",grant:"0",reserve:"7",
        funds:"85",external:"1",wear:"0",old_arrears:"0",refund_due:"0",rejected:{budget:1}}]};
    render(<OutlookResults data={data} amount={id} name={id} money={id} units={{M1:"кг"}}/>);
    expect(screen.getByText(/Бюджет покупателя исчерпан/)).toBeInTheDocument();
    const period=screen.getByRole("button",{name:/Месяц 12 · Пауза/});
    fireEvent.click(period);
    expect(period).toHaveAttribute("aria-pressed","true");
    expect(screen.getByText(/Запас сырья ещё не восстановлен/)).toBeInTheDocument();
    expect(screen.getByText(/Срыв пропущен/)).toBeInTheDocument();
    expect(screen.getByText(/100 %/)).toBeInTheDocument();
  });
});
