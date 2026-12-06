/**
 * SmartHire AI — Root Layout
 */
import type { Metadata } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";

const inter = Inter({
  subsets: ["latin"],
  weight: ["400", "500", "600", "700"],
  variable: "--font-inter",
  display: "swap",
});

const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  weight: ["400", "500"],
  variable: "--font-jetbrains-mono",
  display: "swap",
});

export const metadata: Metadata = {
  title: "SmartHire AI — ATS Resume Analyzer",
  description:
    "AI-powered ATS resume analyzer: score your resume, match jobs, generate cover letters and interview questions.",
  keywords: ["ATS", "resume analyzer", "job matching", "AI", "cover letter"],
  openGraph: {
    title: "SmartHire AI",
    description: "AI-powered ATS Resume Analyzer",
    type: "website",
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en" className={`${inter.variable} ${jetbrainsMono.variable}`}>
      <body>{children}</body>
    </html>
  );
}
