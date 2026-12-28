import { useTranslation } from "react-i18next";

type ChartProps = {
  values: [number, number, number][];
  label: string;
  sliderLabel?: string;
  index: number;
  select: (index: number) => void;
};

export function InsuranceChart({ values, label, index, select, sliderLabel }: ChartProps) {
  const { t, i18n } = useTranslation();
  const peak = Math.max(1, ...values.flat());
  const x = (i: number) => 4 + (i * 992) / Math.max(1, values.length - 1);
  const y = (value: number) => 140 - (value * 132) / peak;
  return (
    <div className="insurance-chart">
      <small>0 – {peak.toLocaleString(i18n.language)}</small>
      <svg viewBox="0 0 1000 148" preserveAspectRatio="none" role="img" aria-label={label}>
        <line x1={x(index)} x2={x(index)} y1="0" y2="144" stroke="currentColor" strokeDasharray="5 4" />
        {(["#187451", "#b35c18", "#356ab7"] as const).map((color, k) => (
          <polyline
            key={color}
            fill="none"
            strokeWidth="2.5"
            stroke={color}
            strokeDasharray={k === 2 ? "6 4" : undefined}
            vectorEffect="non-scaling-stroke"
            points={values.map((row, i) => x(i) + "," + y(row[k]!)).join(" ")}
          />
        ))}
      </svg>
      <input
        type="range"
        min={1}
        max={values.length}
        value={index + 1}
        aria-label={sliderLabel ?? t("insurance.month")}
        onChange={(e) => select(Number(e.target.value) - 1)}
      />
      <div>
        <span>1</span>
        <b>{t("insurance.month")} {index + 1}</b>
        <span>{values.length}</span>
      </div>
    </div>
  );
}
