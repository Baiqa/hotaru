const MAX_LIGHTS = 5;

/** Огоньки: по одному на издание. Стоят на линии над событием; родителю нужен relative. */
export function Lights({ count }: { count: number }) {
  if (count === 0) return null;
  return (
    <span aria-hidden className="absolute left-0 top-0 flex -translate-y-1/2 gap-1 bg-background pr-2">
      {Array.from({ length: Math.min(count, MAX_LIGHTS) }, (_, i) => (
        <span key={i} className="size-[9px] rounded-full bg-firefly" />
      ))}
    </span>
  );
}
