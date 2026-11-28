// The objective buttons: Cheapest, Balanced, Fastest, and under "Advanced"
// Shortest distance and a custom mix with a slider.
//
// A React component is a function that gets "props" (its inputs, here the
// objectives, the current choice and a function to call on a change) and
// returns what to show, written in JSX (HTML-like tags inside JavaScript).
import { useState } from "react";
import { isAdvanced } from "../choice.js";

// children: more Advanced settings, shown below the advanced choices.
export default function ObjectiveChoice({ objectives, choice, onChange, children }) {
  // useState: a value React remembers for this component. Changing it with
  // setAdvancedOpen redraws the component. Advanced starts open when the
  // remembered choice is an advanced one.
  const [advancedOpen, setAdvancedOpen] = useState(isAdvanced(choice));
  const main = objectives.filter((o) => !o.advanced);
  const advanced = objectives.filter((o) => o.advanced);

  // One radio button, styled as a big button (see App.css).
  const option = (name, label) => (
    <label key={name} className="choice">
      <input type="radio" name="choice" value={name} checked={choice.choice === name}
             onChange={() => onChange({ choice: name })} />
      <span>{label}</span>
    </label>
  );

  return (
    <fieldset className="objectives">
      <legend>Plan for</legend>
      <div className="choices">{main.map((o) => option(o.name, o.label))}</div>

      <button type="button" className="link" aria-expanded={advancedOpen}
              onClick={() => setAdvancedOpen(!advancedOpen)}>
        Advanced
      </button>
      <div hidden={!advancedOpen} className="advanced">
        <div className="choices">
          {advanced.map((o) => option(o.name, o.label))}
          <label className="choice">
            <input type="radio" name="choice" value="custom" checked={choice.choice === "custom"}
                   onChange={() => onChange({ choice: "custom", balance: choice.balance ?? 50 })} />
            <span>Custom mix</span>
          </label>
        </div>
        {choice.choice === "custom" && (
          <label className="slider">
            Mix: {choice.balance} (0 = cheapest, 100 = fastest)
            <input type="range" min="0" max="100" step="5" value={choice.balance}
                   onChange={(e) => onChange({ choice: "custom", balance: Number(e.target.value) })} />
          </label>
        )}
        {children}
      </div>
    </fieldset>
  );
}
