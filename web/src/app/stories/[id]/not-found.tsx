import Link from "next/link";

export default function StoryNotFound() {
  return (
    <main className="shell flex flex-1 flex-col items-start gap-3 py-8">
      <p className="max-w-prose text-base">
        Сюжет не найден.
      </p>
      <Link href="/" className="text-sm text-muted hover:text-foreground hover:underline">
        На главную
      </Link>
    </main>
  );
}
