import type { Metadata } from "next";
import "./style.css";

export const metadata: Metadata = {
  title: "TraceForge",
  description: "See every dependency. Understand every delay.",
};

export default function Layout({ children }: Readonly<{ children: React.ReactNode }>) {
  return <html lang="en"><body>{children}</body></html>;
}
