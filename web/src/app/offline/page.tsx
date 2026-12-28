import Link from "next/link";

export const metadata = {
  title: "Нет сети — Hotaru",
  robots: { index: false },
};

// Показывается Service Worker'ом, когда нужной страницы нет в сохранённых и нет сети.
export default function OfflinePage() {
  return (
    <main className="shell flex flex-1 flex-col items-start gap-3 py-8">
      <h1 className="text-lg font-semibold">Нет сети</h1>
      <p className="max-w-prose text-base">
        Эта страница не сохранена. Откройте её, пока есть сеть: после этого она будет доступна без
        интернета.
      </p>
      <Link href="/" className="text-sm text-muted hover:text-foreground hover:underline">
        На главную
      </Link>
    </main>
  );
}
