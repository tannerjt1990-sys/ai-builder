import type { Metadata } from "next";
import "./styles.css";

export const metadata: Metadata = {
  title: "AI Builder",
  description: "Local AI Builder command center",
};

export default function RootLayout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
