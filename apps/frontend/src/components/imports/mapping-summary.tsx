import { secondaryActionClass } from "@/components/imports/imports-layout";
import { primaryActionClass } from "@/components/overview/overview-layout";
import { entityLabel } from "@/lib/imports/format";
import type { MappingReview, ReviewIssue } from "@/lib/imports/mapping";
import { formatCount } from "@/lib/overview/format";

export function MappingSummary({
  review,
  pendingSuggestions,
  submitting,
  error,
  onAcceptSuggestions,
  onConfirm,
  onJump,
}: {
  review: MappingReview;
  pendingSuggestions: number;
  submitting: boolean;
  error: string | null;
  onAcceptSuggestions: () => void;
  onConfirm: () => void;
  onJump: (issue: ReviewIssue) => void;
}) {
  const visible = review.issues.slice(0, 8);
  const hidden = review.issues.length - visible.length;
  const blocked = !review.ready || submitting;

  return (
    <aside aria-labelledby="mapping-review" className="flex flex-col gap-4 rounded-xl border border-card-border bg-card p-4 shadow-sm sm:p-5 lg:sticky lg:top-24">
      <div>
        <h2 id="mapping-review" className="text-h4 text-card-foreground">
          Review
        </h2>
        <p className="mt-2 text-body-sm text-muted-foreground">
          Accept all applies the canonical suggestions. Confirm saves them. A column stays here only when the catalog cannot tell which one owns the field.
        </p>
      </div>
      <dl className="grid grid-cols-2 gap-3">
        <Stat label="Sheets" value={formatCount(review.sheetCount)} />
        <Stat label="Source columns" value={formatCount(review.columnCount)} />
        <Stat label="Mapped" value={formatCount(review.mapped)} />
        <Stat label="Custom" value={formatCount(review.custom)} />
        <Stat label="Ignored" value={formatCount(review.ignored)} />
        <Stat label="Unresolved" value={formatCount(review.unresolved)} />
      </dl>
      <div aria-live="polite">
        {review.duplicates.length > 0 ? (
          <div className="rounded-lg border border-danger-border bg-danger-subtle px-3 py-3">
            <h3 className="text-body-sm text-foreground">Duplicate canonical destinations</h3>
            <ul className="mt-2 flex flex-col gap-2">
              {review.duplicates.map((duplicate) => (
                <li key={`${duplicate.sheetName}-${duplicate.canonicalField}`} className="text-body-sm text-foreground">
                  {entityLabel(duplicate.canonicalField)} on {duplicate.sheetName} is mapped from{" "}
                  {duplicate.sourceFields.map((sourceField, index) => {
                    const issue = review.issues.find(
                      (item) => item.sheetName === duplicate.sheetName && item.sourceField === sourceField,
                    );
                    return (
                      <span key={sourceField}>
                        {index > 0 ? ", " : ""}
                        {issue ? (
                          <button type="button" className="text-link" onClick={() => onJump(issue)}>
                            {sourceField}
                          </button>
                        ) : (
                          sourceField
                        )}
                      </span>
                    );
                  })}
                  .
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <p className="text-body-sm text-muted-foreground">No duplicate canonical destinations.</p>
        )}
        {visible.length > 0 ? (
          <div className="mt-3">
            <h3 className="text-body-sm text-foreground">Review these columns</h3>
            <ul className="mt-2 flex flex-col gap-2">
              {visible.map((issue) => (
                <li key={`${issue.sheetName}-${issue.sourceField}-${issue.message}`}>
                  <button
                    type="button"
                    className="text-left text-body-sm text-link"
                    onClick={() => onJump(issue)}
                  >
                    {issue.message}
                  </button>
                </li>
              ))}
            </ul>
            {hidden > 0 ? (
              <p className="mt-2 text-caption text-muted-foreground">And {formatCount(hidden)} more.</p>
            ) : null}
          </div>
        ) : null}
      </div>
      {error ? (
        <p role="alert" className="rounded-lg border border-danger-border bg-danger-subtle px-3 py-3 text-body-sm text-foreground">
          {error}
        </p>
      ) : null}
      {submitting ? (
        <p role="status" className="text-body-sm text-foreground">
          Confirming mappings…
        </p>
      ) : null}
      {pendingSuggestions > 0 ? (
        <button
          type="button"
          className={`${secondaryActionClass} w-full disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
          disabled={submitting}
          onClick={onAcceptSuggestions}
        >
          Accept all
        </button>
      ) : null}
      <button
        type="button"
        className={`${primaryActionClass} w-full disabled:cursor-not-allowed disabled:bg-disabled disabled:text-disabled-foreground`}
        disabled={blocked}
        aria-describedby="mapping-confirm-hint"
        onClick={onConfirm}
      >
        {submitting ? "Confirming…" : "Confirm mappings"}
      </button>
      <p id="mapping-confirm-hint" className="text-caption text-muted-foreground">
        {review.ready
          ? "This sends every decision to the server. Suggestions are not saved until confirmation succeeds."
          : "Unresolved decisions and duplicate canonical fields block confirmation."}
      </p>
    </aside>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-body text-foreground">{value}</dd>
    </div>
  );
}
