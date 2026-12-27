import { afterEach, describe, expect, it, vi } from "vitest";

import {
  getInsurance, stressInsurance, stressPremiums, stressJoint, forecastInsurance, coordinateInsurance, redistributeInsurance, proposeInsurance, decideInsurance,
  acceptExposure,
  getCoverage,
  stressLoss,
  addShareContribution,
  approveRiskPolicy,
  assessLiabilityCase,
  decideRelatedLink,
  getExposureCommitments,
  getLiabilityCases,
  getRelatedLinks,
  getReserve, getSupply, evaluateDemand, evaluateCycle,
  getRiskPolicies,
  getShareAccounts,
  getShareContributions,
  openLiabilityCase,
  openShareAccount,
  previewExposure,
  proposeExposure,
  proposeRelatedLink,
  proposeRiskPolicy,
  releaseExposure,
  type ExposureCommitment,
  type LiabilityCase,
  type RelatedLink,
  type RiskPolicy,
  type ShareAccount,
} from "./risk";

function envelope(data: unknown): Response {
  return new Response(JSON.stringify({ data }), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
}

const policy = {
  id: "policy-1",
  cooperative_id: "coop-1",
  terms_hash: `sha256:${"a".repeat(64)}`,
  version: 1,
} as RiskPolicy;
const account = { id: "account-1", version: 3 } as ShareAccount;
const link = { id: "link-1", version: 2 } as RelatedLink;
const commitment = {
  id: "commitment-1",
  terms_hash: `sha256:${"b".repeat(64)}`,
  version: 4,
} as ExposureCommitment;
const liability = { id: "case-1", version: 2 } as LiabilityCase;

describe("bounded risk API", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("keeps planned orders and simultaneous shocks out of URLs and caches", async () => {
    const submit = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch", submit);
    const orders = [{ member_id: "m", day: "2028-03-01", amount: "4.50" }];
    await forecastInsurance(policy.id, {orders});
    await stressJoint(policy.id, {raw_cut_bps: 4000});
    const primary = {
      stock:4,supply:3,discount_bps:2000,pace_bps:10000,storage:2,
      price:"10.00",raw:"4",wage:"2",orders:[{buyer_id:"a",producer_id:"b",lots:1,owned:0}],
    };
    await coordinateInsurance(policy.id, primary);
    await redistributeInsurance(policy.id, {...primary, storage_cost:"1", transfer_price:"2", freight:"1", sources:[], links:[]});
    expect(submit.mock.calls.map(([url])=>url)).toEqual(
      ["forecast","joint-stress","coordination","redistribution"].map(path => "/api/v1/risk/policies/policy-1/insurance/"+path),
    );
    expect(JSON.parse(submit.mock.calls[0]?.[1].body)).toEqual({orders});
    for (const [, request] of submit.mock.calls) {
      expect(request.method).toBe("POST");
      expect(request.cache).toBe("no-store");
    }
  });

  it("separates the mutual pool from liquidity, with an uncached simulation", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch", fetchMock);
    await getInsurance(policy.id);
    await stressInsurance(policy.id, {months:48});
    await stressPremiums(policy.id, {months: 24, income: 5});
    await proposeInsurance(policy.id, {operation:"ALLOCATE", snapshot_hash:"hash", evidence_id:"proof"});
    await decideInsurance(policy.id, "key", {proposal_hash:"hash", approve:false, evidence_id:"audit"});
    const path = "/api/v1/risk/policies/policy-1/insurance";
    expect(fetchMock.mock.calls.map(([url])=>url)).toEqual([path,path+"/stress",path+"/premiums/stress",path+"/proposals",path+"/key/decision"]);
    for (const [, init] of fetchMock.mock.calls.slice(0,3)) expect(init.cache).toBe("no-store");
    expect(JSON.parse(fetchMock.mock.calls[1]?.[1].body)).toEqual({months:48});
    expect(JSON.parse(fetchMock.mock.calls[2]?.[1].body)).toEqual({months: 24, income: 5});
    for (const [, init] of fetchMock.mock.calls.slice(3)) {
      expect(new Headers(init.headers).get("Idempotency-Key")).toBeTruthy();
    }
  });

  it("requests an uncached coverage book and keeps hypothetical losses out of the URL", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch", fetchMock);
    await getCoverage(liability.id);
    await stressLoss(policy.id, {
      loss:"1.01", returned:"0", role:"1", role_loss:null, debtor:"0", sureties:["1"],
      scale:2, fault:"NEGLIGENCE", appeal_pending:false,
    });
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/risk/liability-cases/case-1/coverage");
    expect(fetchMock.mock.calls[1]?.[0]).toBe("/api/v1/risk/policies/policy-1/loss-stress");
    for (const [, init] of fetchMock.mock.calls) expect(init.cache).toBe("no-store");
    expect(JSON.parse(fetchMock.mock.calls[1]?.[1].body).loss).toBe("1.01");
  });

  it("sends the exact refill and all stops only on a read-only crisis scenario", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch", fetchMock);
    const options = { waves: 12, refill: "0.000000000001" };
    await getReserve(policy.id, ["m1", "m2"], options);
    await getReserve(policy.id, [], options);
    const path = "/api/v1/risk/policies/policy-1/reserve";
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      path + "?stop=m1&stop=m2&waves=12&refill=0.000000000001", path,
    ]);
    for (const [, init] of fetchMock.mock.calls) expect(init.cache).toBe("no-store");
  });

  it("keeps the repayment interval and optional credit pause in the read-only URL", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch", fetchMock);
    await getReserve(policy.id, ["m"], { waves: 5, refill: "2.30", freeze: 2, relapse: 4, pause_credit: true, cashless:true });
    expect(fetchMock.mock.calls[0]?.[0]).toBe(
      "/api/v1/risk/policies/policy-1/reserve?stop=m&waves=5&refill=2.30&freeze=2&relapse=4&pause_credit=true&cashless=true"
    );
  });

  it("never caches hypothetical orders or puts private cash in the URL", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch",fetchMock);
    const body={orders:[{buyer_id:"m",original:"one",alternative:"two",quantity:"8",spare:"9"}],
      cash:{m:"5"},max_loss_bps:1000};
    await getSupply(policy.id);
    await evaluateDemand(policy.id,body);
    for(const [url,init] of fetchMock.mock.calls){
      expect(url).toBe("/api/v1/risk/policies/policy-1/demand");
      expect(init.cache).toBe("no-store");
    }
    expect(fetchMock.mock.calls[1]?.[1]).toMatchObject({method:"POST",body:JSON.stringify(body)});
  });

  it("only posts the production finances in a private request body", async () => {
    const fetchMock=vi.fn().mockImplementation(()=>Promise.resolve(envelope({})));
    vi.stubGlobal("fetch",fetchMock);
    const payload={route:"a",start:"2030-01-01",cash:{m:"23"},bids:[{buyer_id:"m",quantity:"1",budget:"12"}],
      terms:{materials:[{code:"M1",stock:"1",booked:"0",price:"1",unit:"kg"}],
        shift:{day:1,code:"E",minutes:30,booked:0,rate:"0"},
        job:{machine:"E",day:1,minutes:"1",setup:0,extra:"0",fixed:"0",parts:{M1:"1"}},
        restock:{M1:{price:"1",limit:"2",lead_days:1,return_bps:0}},wear_per_minute:"0",repeat_capacity:"1",
        advance_bps:0,line_limit:"0",fee_bps:0,own_limit:"0",require_buffer:false}};
    await evaluateCycle(policy.id,payload);
    expect(fetchMock.mock.calls[0]?.[0]).toBe("/api/v1/risk/policies/policy-1/cycle");
    expect(fetchMock.mock.calls[0]?.[1]).toMatchObject({method:"POST",cache:"no-store",body:JSON.stringify(payload)});
  });

  it("keeps workout controls out of the current portfolio", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({})));
    vi.stubGlobal("fetch", fetchMock);
    const scenario = {waves:5,refill:"0",freeze:2,workout_periods:3,credit_bps:5000,counter_demand:true};
    await getReserve(policy.id, ["m"], scenario);
    await getReserve(policy.id, [], scenario);
    const base = "/api/v1/risk/policies/policy-1/reserve";
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      base+"?stop=m&waves=5&refill=0&freeze=2&workout_periods=3&credit_bps=5000&counter_demand=true", base,
    ]);
  });

  it("reads every participant-scoped risk registry", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope([])));
    vi.stubGlobal("fetch", fetchMock);

    await getRiskPolicies();
    await getShareAccounts();
    await getShareContributions(account.id);
    await getRelatedLinks();
    await getExposureCommitments();
    await getLiabilityCases();

    expect(fetchMock.mock.calls.map((call) => call[0])).toEqual([
      "/api/v1/risk/policies",
      "/api/v1/risk/accounts",
      "/api/v1/risk/accounts/account-1/contributions",
      "/api/v1/risk/related-links",
      "/api/v1/risk/commitments",
      "/api/v1/risk/liability-cases",
    ]);
  });

  it("sends versions, exact terms hashes, and idempotency keys", async () => {
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(envelope({
      event_id: "event-result",
      object_id: "object-result",
      replayed: false,
    })));
    vi.stubGlobal("fetch", fetchMock);
    vi.stubGlobal("crypto", {
      randomUUID: () => "00000000-0000-4000-8000-000000000006",
    });

    await previewExposure({
      account_id: account.id,
      policy_id: policy.id,
      commitment_type: "DIRECT_OBLIGATION",
      amount_reserved: "10",
      max_loss: "8",
    });
    await proposeRiskPolicy({
      cooperative_id: policy.cooperative_id,
      denomination: "SHARE",
      max_member_exposure: "100",
      max_related_exposure: "150",
      max_guarantee_chain_depth: 3,
      protected_amount_rule: "Protected shares are excluded.",
      related_party_rule: "Related parties share one limit.",
      approval_reference: "BOARD-1",
      evidence_ids: ["evidence-1"],
    });
    await approveRiskPolicy(policy, ["evidence-2"]);
    await openShareAccount({
      policy_id: policy.id,
      member_id: "member-1",
      contour: "GUARANTEE",
      opening_balance: "100",
      protected_amount: "40",
      source_reference: "REGISTER-1",
      evidence_ids: ["evidence-3"],
    });
    await addShareContribution(account, {
      amount: "10",
      source_reference: "REGISTER-2",
      evidence_ids: ["evidence-4"],
    });
    await proposeRelatedLink({
      cooperative_id: policy.cooperative_id,
      member_a_id: "member-1",
      member_b_id: "member-2",
      relation_type: "RELATED",
      source_statement: "Common control.",
      evidence_ids: ["evidence-5"],
    });
    await decideRelatedLink(link, true, "Confirmed.", ["evidence-6"]);
    await proposeExposure({
      account_id: account.id,
      policy_id: policy.id,
      commitment_type: "DIRECT_OBLIGATION",
      risk_type: "DELIVERY",
      risk_id: "risk-1",
      debtor_member_id: "member-1",
      beneficiary_member_id: null,
      role_assignment_id: null,
      amount_reserved: "10",
      max_loss: "8",
      coverage_ratio: "0.8",
      starts_at: "2026-07-20T00:00:00Z",
      expires_at: "2027-07-20T00:00:00Z",
      release_condition: "Verified completion.",
      trigger_conditions: "Documented default.",
      exclusions: "Protected shares.",
    });
    await acceptExposure(commitment);
    await releaseExposure(commitment, "Completed.", ["evidence-7"]);
    await openLiabilityCase({
      commitment_id: commitment.id,
      incident_reference: "INCIDENT-1",
      affected_amount: "8",
      facts: "Documented facts.",
      causal_graph: { cause: "default", effect: "loss" },
      evidence_ids: ["evidence-8"],
    });
    await assessLiabilityCase(liability, {
      fault_class: "NEGLIGENCE",
      assessed_loss: "5",
      rationale: "Independent assessment.",
      appeal_until: "2026-08-20T00:00:00Z",
      evidence_ids: ["evidence-9"],
    });

    expect((fetchMock.mock.calls[0]?.[1]?.headers as Headers).get("Idempotency-Key"))
      .toBeNull();
    for (const call of fetchMock.mock.calls.slice(1)) {
      expect((call[1]?.headers as Headers).get("Idempotency-Key"))
        .toBe("00000000-0000-4000-8000-000000000006");
    }
    expect(JSON.parse(String(fetchMock.mock.calls[2]?.[1]?.body))).toMatchObject({
      terms_hash: policy.terms_hash,
      expected_version: policy.version,
    });
    expect(JSON.parse(String(fetchMock.mock.calls[4]?.[1]?.body))).toMatchObject({
      expected_version: account.version,
    });
    expect(JSON.parse(String(fetchMock.mock.calls[8]?.[1]?.body))).toMatchObject({
      terms_hash: commitment.terms_hash,
      expected_version: commitment.version,
    });
    expect(JSON.parse(String(fetchMock.mock.calls[11]?.[1]?.body))).toMatchObject({
      expected_version: liability.version,
    });
  });
});
