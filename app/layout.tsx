import type { Metadata } from "next";
import "./globals.css";
import { Header } from "@/components/Shell";
import { SessionProvider } from "@/lib/session";

export const metadata: Metadata = {
  title: "ExpenseCapture: AI receipt-to-claim agent",
  description: "Upload receipts, review what the AI read, convert currencies with real rates, and submit a policy-checked claim.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a href="#main" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2">Skip to content</a>
        <SessionProvider>
          <Header />
          <main id="main" className="mx-auto max-w-6xl px-4 py-8">{children}</main>
        </SessionProvider>
      </body>
    </html>
  );
}
