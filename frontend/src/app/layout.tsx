import type { Metadata, Viewport } from "next";
import Script from "next/script";
import { Inter, Newsreader, Geist_Mono } from "next/font/google";
import { Providers } from "@/components/providers";
import "./globals.css";

// Humanist sans — every functional surface (body, controls, tables).
const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
});

// Editorial serif — display + headings only (the warm Anthropic voice).
const newsreader = Newsreader({
  variable: "--font-newsreader",
  subsets: ["latin"],
  style: ["normal", "italic"],
});

// Monospace — code, logs, IDs, terminal surfaces.
const geistMono = Geist_Mono({
  variable: "--font-geist-mono",
  subsets: ["latin"],
});

export const metadata: Metadata = {
  title: "Neura",
  description: "Neura AI Agent Platform",
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#f0eee6" },
    { media: "(prefers-color-scheme: dark)", color: "#1a1916" },
  ],
};

// Applies the persisted theme before first paint to avoid a flash. Default is
// light (warm ivory); `system` follows the OS. See frontend/DESIGN.md.
const themeScript = `(function(){try{var t=localStorage.getItem('neura-theme');var d=t==='dark'||(t==='system'&&window.matchMedia('(prefers-color-scheme:dark)').matches);document.documentElement.classList.toggle('dark',d);}catch(e){}})();`;

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="en" suppressHydrationWarning>
      <body
        className={`${inter.variable} ${newsreader.variable} ${geistMono.variable} font-sans antialiased`}
      >
        <Script id="neura-theme-init" strategy="beforeInteractive">
          {themeScript}
        </Script>
        <Providers>{children}</Providers>
      </body>
    </html>
  );
}
