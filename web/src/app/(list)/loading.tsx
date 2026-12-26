import { EVENT_GRID, EVENT_GRID_LEAD } from "@/lib/event-grid";

// Скелетон вместо спиннера (раздел 2 CLAUDE.md). Живёт в route group (list),
// поэтому не оборачивает /articles/[id] в Suspense — иначе notFound() там
// превращается в мягкий 200 вместо настоящего 404 (см. память по проекту).
export default function Loading() {
  return (
    <main className="shell flex-1 pb-20 pt-10">
      <ul className={EVENT_GRID}>
        {Array.from({ length: 13 }, (_, i) => (
          <li
            key={i}
            className={`flex flex-col gap-3 border-t border-line pt-5 motion-safe:animate-pulse ${i === 0 ? EVENT_GRID_LEAD : ""}`}
          >
            <div className={`w-11/12 rounded bg-raised ${i === 0 ? "h-28" : "h-12"}`} />
            <div className={`w-full rounded bg-raised ${i === 0 ? "h-36" : "h-16"}`} />
            <div className="h-4 w-1/3 rounded bg-raised" />
          </li>
        ))}
      </ul>
    </main>
  );
}
