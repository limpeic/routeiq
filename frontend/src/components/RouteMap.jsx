// The map (decision D: Leaflet with OpenStreetMap tiles), drawn with
// react-leaflet: each map piece is a React component (<Polyline>, <Marker>...).
import { useEffect, useRef } from "react";
import L from "leaflet";
import "leaflet/dist/leaflet.css";
import { MapContainer, Marker, Polyline, Popup, TileLayer, ZoomControl } from "react-leaflet";
import { allPoints, mapLayers } from "../mapData.js";
import StopPopup from "./StopPopup.jsx";

const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
// Popups at most this wide, so they fit inside the map on a phone.
const POPUP_WIDTH = 260;
// OpenStreetMap's tiles are free on the condition that they are credited.
const CREDIT = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors';

// A marker drawn with HTML (a "div icon") instead of Leaflet's blue pin:
// a coloured circle with the stop's number, or a Start / End label.
function stopIcon(number, colour, highlighted) {
  return L.divIcon({
    className: highlighted ? "stop-marker highlighted" : "stop-marker",
    html: `<span style="background:${colour}">${number}</span>`,
    iconSize: [26, 26],
    iconAnchor: [13, 13],
  });
}

function placeIcon(kind) {
  return L.divIcon({
    className: `place-marker ${kind}`,
    html: `<span>${kind === "start" ? "Start" : "End"}</span>`,
    iconSize: [44, 22],
    iconAnchor: [22, 11],
  });
}

// One stop's marker. When it becomes the highlighted stop (clicked in a van
// panel), it opens its popup; Leaflet then moves the map so the popup shows.
function StopMarker({ van, s, highlighted, atRiskPct }) {
  const marker = useRef(null); // useRef: a box holding the Leaflet marker itself
  useEffect(() => {
    if (highlighted) marker.current?.openPopup();
  }, [highlighted]);
  return (
    <Marker ref={marker} position={[s.lat, s.lng]} icon={stopIcon(s.number, van.colour, highlighted)}
            title={`${s.number}. ${s.stop.customer} (${van.name})`} zIndexOffset={highlighted ? 1000 : 0}>
      <Popup maxWidth={POPUP_WIDTH}>
        <StopPopup number={s.number} stop={s.stop} vanName={van.name} atRiskPct={atRiskPct} />
      </Popup>
    </Marker>
  );
}

// highlight: { van, number } of the stop to highlight, or null.
export default function RouteMap({ plan, highlight = null }) {
  const layers = mapLayers(plan);
  const section = useRef(null);

  // A stop picked lower down the page: bring the map into view first.
  useEffect(() => {
    if (highlight) section.current?.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
  }, [highlight]);

  return (
    <section ref={section} aria-labelledby="map-title" className="map">
      <h2 id="map-title">Map</h2>
      {layers.vans.length === 0 ? (
        <p>No deliveries to show on the map.</p>
      ) : (
        <>
          {layers.vans.filter((v) => v.note).map((v) => <p key={v.index} className="map-note">{v.note}</p>)}

          {/* key: a new plan gets a new map, zoomed to fit its own points. */}
          <MapContainer key={plan.plan_id} bounds={allPoints(layers)} boundsOptions={{ padding: [24, 24] }}
                        className="map-box" scrollWheelZoom={false} zoomControl={false}>
            <TileLayer url={TILES} attribution={CREDIT} />
            {/* Zoom buttons bottom right: top left they covered popups. */}
            <ZoomControl position="bottomright" />

            {layers.vans.map((van) => (
              // className is read once, when the line is made, so it is a prop of its own.
              <Polyline key={`line-${van.index}`} positions={van.line} className="van-line"
                        pathOptions={{ color: van.colour, weight: 4, opacity: 0.8,
                                       dashArray: van.straight ? "6 8" : null }} />
            ))}

            {layers.places.map((place) => (
              <Marker key={`${place.kind}-${place.lat},${place.lng}`} position={[place.lat, place.lng]}
                      icon={placeIcon(place.kind)} title={`${place.kind === "start" ? "Start" : "End"}: ${place.vans.join(", ")}`}>
                <Popup maxWidth={POPUP_WIDTH}>
                  <strong>{place.kind === "start" ? "Start" : "End"}</strong>
                  <div>{place.vans.join(", ")}</div>
                </Popup>
              </Marker>
            ))}

            {layers.vans.flatMap((van) => van.stops.map((s) => (
              <StopMarker key={`stop-${van.index}-${s.number}`} van={van} s={s}
                          atRiskPct={plan.confidence?.at_risk_worse_pct}
                          highlighted={highlight?.van === van.index && highlight?.number === s.number} />
            )))}
          </MapContainer>

          <ul aria-label="Vans on the map" className="legend">
            {layers.vans.map((van) => (
              <li key={van.index}>
                <span className="swatch" style={{ background: van.colour }} aria-hidden="true" />
                {van.name}: {van.stops.length} stops
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
