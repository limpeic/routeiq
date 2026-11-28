// What a stop's popup on the map says: who, which van, when, and links that
// open the route there in Google Maps or Waze (decision: free deep links).

export default function StopPopup({ number, stop, vanName }) {
  const wait = Math.round(stop.wait_min ?? 0);
  return (
    <div className="stop-popup">
      <strong>{number}. {stop.customer}</strong>
      <div>{vanName}</div>
      {wait > 0
        ? <div>Arrives {stop.arrived}, waits {wait} min, unloads from {stop.arrival}</div>
        : <div>Arrives {stop.arrival}</div>}
      <div>Window {stop.window}</div>
      <div className="links">
        {/* target="_blank": a new tab, so the plan stays open. rel="noopener
            noreferrer": the new tab can't reach back into this page. */}
        <a href={stop.google_maps} target="_blank" rel="noopener noreferrer">Google Maps</a>
        <a href={stop.waze} target="_blank" rel="noopener noreferrer">Waze</a>
      </div>
    </div>
  );
}
