// The same file draws the icons in the PDF report, so the two always match.
import modes from "../../src/transit_points/config/modes.json";

export const MODES: Record<string, { label: string; icon: string }> = modes;

/** Named for screen readers unless the name is already written next to it. */
export function ModeIcon({ mode, named = true }: { mode: string; named?: boolean }) {
  const { label, icon } = MODES[mode]!;
  return (
    <svg
      viewBox="0 0 24 24"
      className="mode"
      {...(named ? { role: "img", "aria-label": label } : { "aria-hidden": true })}
    >
      {named && <title>{label}</title>}
      <path fillRule="evenodd" d={icon} />
    </svg>
  );
}
