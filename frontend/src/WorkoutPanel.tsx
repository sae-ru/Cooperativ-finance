import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { acceptFulfillment, agreeWorkout, getWorkout, submitFulfillment,
  type Fulfillment, type WorkoutAction } from "./api/exchange";
import { uploadEvidence } from "./api/inventory";
import type { ParticipantObligation } from "./api/participant";
import { userErrorMessage } from "./shared/api-error";
import { decimalCompare, decimalIsPositive, formatDecimal } from "./shared/decimal";

type Props = {
  id: string;
  unit: string;
  version: number;
  side: ParticipantObligation["direction"];
  participant?: {
    row: Pick<ParticipantObligation, "id"|"version"|"direction"|"unit_symbol"|"cooperative_id"|"fulfillment_place"|"evidence_required">;
    pending?: Fulfillment;
    refresh: () => Promise<void>;
  };
};

export function WorkoutPanel({id, unit, version, side, participant}: Props) {
  const { t, i18n } = useTranslation();
  const [open, setOpen] = useState(false);
  const [periods, setPeriods] = useState("");
  const [interval, setIntervalDays] = useState("");
  const client = useQueryClient();
  const key = ["debt-workout",id,side,version];
  const query = useQuery({queryKey:key, queryFn:() => getWorkout(id), enabled:open, gcTime:0});
  const view = query.data;
  const mutation = useMutation({
    mutationFn: (command: WorkoutAction) => agreeWorkout(id, command),
    onSettled: () => client.invalidateQueries({queryKey:key}),
  });
  const error = mutation.error ?? query.error;
  const amount = (value: string) => formatDecimal(value, i18n.language, {maximumFractionDigits:12}) + " " + unit;
  const progress = view?.progress;
  const hash = view?.proposal_hash;
  const busy = mutation.isPending || query.isFetching || query.isError;
  return <details className="workout" onToggle={e => setOpen(e.currentTarget.open)}>
    <summary>{t("workout.title")}</summary>
    {open && <div className="workout-body">
      {query.isFetching && <span role="status">{t("common.loading")}</span>}
      {error && <p role="alert" className="form-error">{userErrorMessage(error)}</p>}
      {view && <>
        <div className="workout-line">
          <strong>{t("workout." + view.status)}</strong>
          <span>{t("workout.remaining")} · {amount(view.remaining)}</span>
        </div>
        <p>{t("workout.terms")}</p>
        {view.can_propose && <form onSubmit={e => {
          e.preventDefault();
          mutation.mutate({expected_version:view.version, periods:Number(periods), interval_days:Number(interval)});
        }}>
          <label>{t("workout.periods")}<input type="number" min={2} max={12} required
            value={periods} onChange={e => setPeriods(e.target.value)} /></label>
          <label>{t("workout.interval")}<input type="number" min={1} max={90} required
            value={interval} onChange={e => setIntervalDays(e.target.value)} /></label>
          <button className="primary-button" disabled={busy}>{t("workout.propose")}</button>
        </form>}
        {progress && <>
          <p>{t("workout.agreement",{principal:amount(view.principal!),start:view.start,
            periods:view.periods, days:view.interval_days})}</p>
          <div className="workout-line">
            <span>{t("workout.paid")} · {amount(progress.paid)}</span>
            <strong className={decimalIsPositive(progress.due_now) ? "form-error" : ""}>
              {t("workout.due")} · {amount(progress.due_now)}
            </strong>
          </div>
          {progress.future.length > 0 && <div>
            <strong>{t("workout.future")}</strong>
            <dl>{progress.future.map(i => <div className="workout-line" key={i.due}>
              <dt>{i.due}</dt><dd>{amount(i.amount)}</dd>
            </div>)}</dl>
          </div>}
          {view.can_decide && hash && <div className="workout-actions">
            <button type="button" className="primary-button" disabled={busy}
              onClick={() => mutation.mutate({proposal_hash:hash,approve:true})}>{t("workout.accept")}</button>
            <button type="button" className="secondary-button" disabled={busy}
              onClick={() => mutation.mutate({proposal_hash:hash,approve:false})}>{t("workout.reject")}</button>
          </div>}
        </>}
        {participant && view.version === version && !query.isError &&
          (["ON_TRACK","WAITING","MISSED"].includes(view.status) || participant.pending) &&
          <RecordPayment {...participant} remaining={view.remaining} />}
      </>}
      <button type="button" className="secondary-button" disabled={query.isFetching}
        onClick={() => { mutation.reset(); void participant?.refresh(); void query.refetch(); }}>{t("workout.refresh")}</button>
    </div>}
  </details>;
}

// Use the ordinary two-party execution workflow, including documentary evidence.
function RecordPayment({row,pending,refresh,remaining}: NonNullable<Props["participant"]> & {remaining:string}) {
  const { t } = useTranslation();
  const [raw,setRaw] = useState("");
  const [proof,setProof] = useState<File | null>(null);
  const debtor = row.direction === "OWE";
  const proofRequired = !!pending || row.evidence_required;
  const quantity = pending?.quantity ?? raw.trim().replace(",",".");
  const valid = /^[0-9]{1,26}(\.[0-9]{1,12})?$/.test(quantity) &&
    decimalIsPositive(quantity) && decimalCompare(quantity,remaining) <= 0;
  const submit = useMutation({
    mutationFn: async () => {
      if ((proofRequired && !proof) || !valid) throw new Error("EVIDENCE_REQUIRED");
      const evidence_ids = proof
        ? [await uploadEvidence(row.cooperative_id, proof, pending ? "ACCEPTANCE_ACT" : "FULFILLMENT_ACT")]
        : [];
      if (pending) return acceptFulfillment(row,pending,{
        accepted_quantity:quantity,quality_status:"ACCEPTED_AS_AGREED",notes:t("workout.confirmed"),evidence_ids,
      });
      return submitFulfillment(row,{quantity,quality_claim:t("workout.recorded"),
        location_text:row.fulfillment_place,performed_at:new Date().toISOString(),logistics_order_id:null,
        source_redemption_id:null,evidence_ids});
    },
    onSuccess: refresh,
  });
  if (debtor === !!pending) return <p>{t(pending ? "workout.awaiting" : "workout.waitPayment")}</p>;
  return <div>
    <p>{t("workout.proofHint")}</p>
    <form onSubmit={e => { e.preventDefault(); submit.mutate(); }}>
      {pending ? <strong>{quantity} {row.unit_symbol}</strong> :
        <label>{t("workout.payment")}<input inputMode="decimal" required value={raw}
          onChange={e => setRaw(e.target.value)} aria-invalid={!!raw && !valid} /></label>}
      <label>{t("workout.proof")}<input type="file" required={proofRequired} onChange={e => setProof(e.target.files?.[0] ?? null)} /></label>
      <button className="primary-button" disabled={!valid || (proofRequired && !proof) || submit.isPending}>
        {t(pending ? "workout.confirm" : "workout.record")}
      </button>
    </form>
    {submit.error && <p role="alert" className="form-error">{userErrorMessage(submit.error)}</p>}
  </div>;
}
