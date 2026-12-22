import type { Metadata, Viewport } from "next";
import { Golos_Text, Literata } from "next/font/google";
import Link from "next/link";
import { PwaClient } from "@/components/PwaClient";
import "./globals.css";

// Geist не содержит кириллицы, и весь русский текст показывался в Arial. Golos Text — интерфейс и
// подписи, Literata — чтение: заголовки и текст материала. У обеих есть кириллица.
const golos = Golos_Text({
  variable: "--font-golos",
  subsets: ["cyrillic", "latin"],
});

const literata = Literata({
  variable: "--font-literata",
  subsets: ["cyrillic", "latin"],
  axes: ["opsz"],
});

export const metadata: Metadata = {
  title: "Hotaru",
  description: "Новости как структура: факты с атрибуцией, а не пересказ статей.",
  appleWebApp: { capable: true, title: "Hotaru", statusBarStyle: "default" },
};

export const viewport: Viewport = {
  viewportFit: "cover",
  colorScheme: "light dark",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f8f9fc" },
    { media: "(prefers-color-scheme: dark)", color: "#171c34" },
  ],
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html
      lang="ru"
      className={`${golos.variable} ${literata.variable} h-full antialiased`}
    >
      <body className="min-h-full flex flex-col">
        <header className="border-b border-line py-4">
          <div className="mx-auto max-w-5xl px-4 sm:px-6">
            <Link href="/" className="text-lg font-bold text-foreground">
              Hotaru
            </Link>
          </div>
        </header>
        {children}
        <PwaClient />
      </body>
    </html>
  );
}
