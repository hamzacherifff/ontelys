import type { Metadata } from "next";
import { Shell } from "@/components/Shell";
import "./globals.css";

export const metadata: Metadata = {
  title: "ONTELYS - Decision intelligence for supply chains",
  description: "Open-source decision intelligence platform demo: ontology, ML, optimization, simulation and a grounded AI assistant over a synthetic supply chain.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <Shell>{children}</Shell>
      </body>
    </html>
  );
}
