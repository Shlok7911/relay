import { importsPageClass } from "@/components/imports/imports-layout";

function Block({ className }: { className: string }) {
  return <div className={`rounded-md bg-muted ${className}`} />;
}

export default function ImportJobLoading() {
  return (
    <div className={importsPageClass} aria-busy="true">
      <p className="sr-only">Loading import</p>
      <div className="motion-safe:animate-pulse flex flex-col gap-6">
        <Block className="h-8 w-64 max-w-full" />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <Block className="h-12" />
          <Block className="h-12" />
          <Block className="h-12" />
          <Block className="h-12" />
        </div>
        <Block className="h-10 w-full" />
        <Block className="h-48 w-full" />
      </div>
    </div>
  );
}
