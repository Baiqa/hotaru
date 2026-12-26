import Link from "next/link";

export default function ArticleNotFound() {
  return (
    <main className="shell flex flex-1 flex-col items-start gap-3 py-8">
      <p className="max-w-prose text-base">
        Статья не найдена.
      </p>
      <Link href="/" className="text-sm text-muted hover:text-foreground hover:underline">
        На главную
      </Link>
    </main>
  );
}
