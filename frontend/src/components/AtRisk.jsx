// AT RISK with how late the stop could be: the same in a van panel and in the map popup.
import Label, { atRiskExplanation } from "./Label.jsx";

export default function AtRisk({ stop, pct }) {
  if (stop.at_risk_late_min == null) return null;
  return (
    <div className="risk">
      <Label text="AT RISK" tone="warn" explanation={atRiskExplanation(pct)} />{" "}
      <span>could be {stop.at_risk_late_min} min late if traffic is {pct}% worse (window ends {stop.window_end})</span>
    </div>
  );
}
