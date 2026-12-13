export function PagePlaceholder({
  title,
  description,
}: {
  title: string;
  description: string;
}) {
  return (
    <section className="mx-auto flex w-full max-w-3xl flex-col gap-6">
      <div className="flex max-w-2xl flex-col gap-2">
        <h1 className="text-h1 text-foreground">{title}</h1>
        <p className="text-body-lg text-muted-foreground">{description}</p>
      </div>
      <div className="rounded-xl border border-dashed border-border-strong bg-card px-6 py-14 shadow-sm">
        <p className="text-body text-muted-foreground">Nothing to show yet.</p>
      </div>
    </section>
  );
}
