import type { FinancialComparison } from "@/lib/assistant/structured";

export function ComparisonNotice({ comparison }: { comparison: FinancialComparison | null }) {
  if (!comparison) return null;
  const directlyComparable = comparison.comparable && comparison.variance_calculated;
  const alignedWithoutVariance = comparison.mode === "aligned" && !comparison.variance_calculated;
  const title = directlyComparable
    ? "Directly comparable"
    : alignedWithoutVariance
      ? "Same periods, not a variance"
      : "Not directly comparable";
  const tone = directlyComparable
    ? "border-border bg-surface-secondary"
    : "border-warning-border bg-warning-subtle";
  return (
    <section className={`mt-4 rounded-lg border px-3 py-3 ${tone}`} role="note">
      <h3 className="text-label text-muted-foreground uppercase">{title}</h3>
      <p className="mt-1 text-body-sm text-foreground">{comparison.reason}</p>
      {comparison.sign_convention ? (
        <p className="mt-1 text-body-sm text-foreground">{comparison.sign_convention}</p>
      ) : (
        <p className="mt-1 text-body-sm text-foreground">No variance was calculated.</p>
      )}
      {comparison.variance_calculated && !comparison.comparable ? (
        <p className="mt-1 text-body-sm text-foreground">A variance is shown only on rows marked comparable.</p>
      ) : null}
      <p className="mt-2 text-caption text-muted-foreground">
        {comparison.left_metric} from {comparison.left_dataset} ({comparison.left_date_dimension || "no date dimension"})
        {" · "}
        {comparison.right_metric} from {comparison.right_dataset} ({comparison.right_date_dimension || "no date dimension"})
      </p>
    </section>
  );
}
