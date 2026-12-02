import type { Metadata, Viewport } from "next";
import "./globals.css";

export const metadata: Metadata = { title: "Grokie", description: "Ask about Grovator sensors, kits, wiring, block code and projects" };
export const viewport: Viewport = { width: "device-width", initialScale: 1 };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
