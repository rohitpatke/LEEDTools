import { useEffect, useState } from "react";

export type Theme = "light" | "dark";
const system = matchMedia("(prefers-color-scheme: dark)");

/** Follows the device until the person picks a theme. The choice is not stored. */
export function useTheme(): [Theme, () => void] {
  const [device, setDevice] = useState<Theme>(system.matches ? "dark" : "light");
  const [choice, setChoice] = useState<Theme | null>(null);
  const theme = choice ?? device;
  useEffect(() => {
    const update = () => setDevice(system.matches ? "dark" : "light");
    system.addEventListener("change", update);
    return () => system.removeEventListener("change", update);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);
  return [theme, () => setChoice(theme === "dark" ? "light" : "dark")];
}
