// A label like AT RISK, MAYBE or flexible, with a short plain-language
// explanation that opens on tap (phones have no hover) or on hover.
import { useState } from "react";

export function atRiskExplanation(pct) {
  return `On time in the plan, but it would arrive late if traffic were ${pct}% worse than expected.`;
}

export function maybeExplanation(pct) {
  return `Skipped in the plan, but it would fit if traffic were ${pct}% lighter than expected.`;
}

export const FLEXIBLE_EXPLANATION =
  "A flexible order: when not everything fits, flexible orders are dropped before any must order.";

export default function Label({ text, explanation, tone }) {
  const [tapped, setTapped] = useState(false); // opened by a tap or click
  const [hovered, setHovered] = useState(false); // the mouse is over it
  const open = tapped || hovered;

  return (
    <span className="label-wrap">
      <button type="button" className={`label ${tone}`} aria-expanded={open}
              onClick={() => { setTapped(!tapped); setHovered(false); }}
              onMouseEnter={() => setHovered(true)} onMouseLeave={() => setHovered(false)}>
        {text}
      </button>
      {open && <span role="tooltip" className="explanation">{explanation}</span>}
    </span>
  );
}
