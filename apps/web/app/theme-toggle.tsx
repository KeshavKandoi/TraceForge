"use client";

import { Moon, Sun } from "lucide-react";
import { useEffect, useState } from "react";

export default function ThemeToggle() {
  const [dark, setDark] = useState(false);

  useEffect(() => {
    const preference = localStorage.getItem("traceforge-theme");
    const initial = preference === "dark" || (!preference && matchMedia("(prefers-color-scheme: dark)").matches);
    document.documentElement.dataset.theme = initial ? "dark" : "light";
    setDark(initial);
  }, []);

  return <button type="button" className="theme-toggle" aria-label={dark ? "Use light theme" : "Use dark theme"} onClick={() => {
    const theme = dark ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("traceforge-theme", theme);
    setDark(!dark);
  }}>{dark ? <Sun size={17}/> : <Moon size={17}/>}</button>;
}
