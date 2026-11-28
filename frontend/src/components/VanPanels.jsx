// One panel per van: when it leaves and is back, km, working time, cost, how
// full it is, and its stops in order with everything the driver needs.
import { vanColour } from "../mapData.js";
import { duration, km, rupiah, telHref } from "../format.js";
import Label, { atRiskExplanation } from "./Label.jsx";

function StopRow({ number, stop, highlighted, onClick, atRiskPct }) {
  const wait = Math.round(stop.wait_min ?? 0);
  return (
    <li className={highlighted ? "stop highlighted" : "stop"}>
      {/* The name is a button: clicking it highlights the stop on the map. */}
      <button type="button" className="stop-name" aria-pressed={highlighted} onClick={onClick}>
        {number}. {stop.customer}
      </button>
      <div>
        {wait > 0 ? `Arrives ${stop.arrived}, wait ${wait} min (window opens ${stop.arrival})` : `Arrives ${stop.arrival}`}
      </div>
      <div>Window {stop.window}</div>
      {stop.buffer_note && <div className="note">{stop.buffer_note}</div>}
      {stop.at_risk_late_min != null && (
        <div className="risk">
          <Label text="AT RISK" tone="warn" explanation={atRiskExplanation(atRiskPct)} />{" "}
          <span>
            could be {stop.at_risk_late_min} min late if traffic is {atRiskPct}% worse (window ends {stop.window_end})
          </span>
        </div>
      )}
      {/* Contact details: only the ones filled in. */}
      {stop.contact_name && <div>{stop.contact_name}</div>}
      {stop.phone && <div><a href={telHref(stop.phone)}>{stop.phone}</a></div>}
      {stop.items && <div>Items: {stop.items}</div>}
      {stop.notes && <div>Note: {stop.notes}</div>}
    </li>
  );
}

function LoadBar({ load, capacity }) {
  const pct = capacity ? Math.round((100 * load) / capacity) : 0;
  return (
    <div className="load">
      <div role="progressbar" aria-label="Load" aria-valuemin={0} aria-valuemax={capacity} aria-valuenow={load}
           className={pct >= 100 ? "bar full" : "bar"}>
        <div style={{ width: `${Math.min(pct, 100)}%` }} />
      </div>
      <span>{load} of {capacity} boxes ({pct}%)</span>
    </div>
  );
}

// highlight: { van, number } of the stop highlighted on the map, or null.
// onHighlight(van, number) is called when a stop's name is clicked.
export default function VanPanels({ plan, highlight, onHighlight }) {
  const atRiskPct = plan.confidence?.at_risk_worse_pct;
  return (
    <section aria-labelledby="vans-title" className="vans">
      <h2 id="vans-title">Vans</h2>
      <div className="van-grid">
        {plan.routes.map((route, index) => (
          <article key={route.vehicle_id ?? index} aria-labelledby={`van-${index}`} className="van">
            <h3 id={`van-${index}`}>
              <span className="swatch" style={{ background: vanColour(index) }} aria-hidden="true" />
              {route.name}
            </h3>
            {!route.used ? (
              <p className="muted">Not used today</p>
            ) : (
              <>
                <p>Leaves {route.depart}, back {route.return}</p>
                <p className="van-totals">
                  <span>{km(route.km)}</span>
                  <span>{duration(route.shift_min)}</span>
                  <span>{rupiah(route.cost)}</span>
                </p>
                <LoadBar load={route.load} capacity={route.capacity} />
                <ol className="stops">
                  {route.stops.map((stop, i) => (
                    <StopRow key={stop.order_id} number={i + 1} stop={stop} atRiskPct={atRiskPct}
                             highlighted={highlight?.van === index && highlight?.number === i + 1}
                             onClick={() => onHighlight(index, i + 1)} />
                  ))}
                </ol>
              </>
            )}
          </article>
        ))}
      </div>
    </section>
  );
}
