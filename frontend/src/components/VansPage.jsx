// "My vans": the vans entered once and used for every plan. Each van has an
// "available today" switch; vans can be added, edited, removed, or imported
// from a vans file (merged by van ID).
import { useState } from "react";
import { ApiError, addVan, changeVan, getVans, importVans, removeVan } from "../api.js";
import { ErrorMessage } from "./Message.jsx";

export const NO_VANS = "No vans yet. Add your vans on My vans, or import a vans file there.";
export const NONE_AVAILABLE = "No vans are available today. Switch on at least one van on My vans.";

// The form's fields: [column, label, input type]. All sent as typed; the
// server reads numbers (also with a decimal comma) and checks everything.
// Split in three so the "End point same as start" tick box sits between
// the start and the end.
const START_FIELDS = [
  ["vehicle_id", "Van ID", "text"],
  ["name", "Name", "text"],
  ["capacity", "Capacity (boxes)", "text"],
  ["start_lat", "Start latitude", "text"],
  ["start_lng", "Start longitude", "text"],
  ["start_maps_link", "Start: or a Google Maps link", "text"],
];
const END_FIELDS = [
  ["end_lat", "End latitude", "text"],
  ["end_lng", "End longitude", "text"],
  ["end_maps_link", "End: or a Google Maps link", "text"],
];
const OTHER_FIELDS = [
  ["shift_start", "Shift start", "time"],
  ["shift_end", "Shift end", "time"],
  ["cost_per_km", "Cost per km (Rp)", "text"],
  ["driver_cost_per_hour", "Driver cost per hour (Rp)", "text"],
  ["fixed_cost", "Fixed cost per day used (Rp)", "text"],
  ["max_hours", "Max working hours (blank: no limit)", "text"],
  ["driver_cost_per_day", "Day rate (Rp)", "text"],
];
const FIELDS = [...START_FIELDS, ...END_FIELDS, ...OTHER_FIELDS];
const PAY_MODES = [
  ["", "Per hour, from leaving to return"],
  ["hourly_fixed", "Per hour, from shift start"],
  ["daily", "Fixed day rate"],
];
const NEW_VAN = { shift_start: "07:00", shift_end: "17:00", fixed_cost: "0" };

// A van's values as form text ("" for blanks).
function asForm(van) {
  const values = {};
  for (const [column] of FIELDS) values[column] = van[column] == null ? "" : String(van[column]);
  values.pay_mode = van.pay_mode ?? "";
  return values;
}

// Does this saved van end where it starts? (A new van: yes, most vans come
// back to base.)
function endsAtStart(van) {
  if (!van) return true;
  return van.end_lat === van.start_lat && van.end_lng === van.start_lng;
}

function VanForm({ van, onSave, onCancel }) {
  const [values, setValues] = useState(() => asForm(van ?? NEW_VAN));
  // Ticked: the end fields are hidden and the end is saved as a copy of the
  // start. The typed end is kept, so unticking again shows it.
  const [sameEnd, setSameEnd] = useState(() => endsAtStart(van));
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);
  const set = (column) => (e) => setValues({ ...values, [column]: e.target.value });
  // One labelled text box.
  const field = ([column, label, type]) => (
    <label key={column}>
      <span>{label}</span>
      <input type={type} value={values[column]} onChange={set(column)} />
    </label>
  );

  async function save(event) {
    event.preventDefault();
    // Blanks are sent as null; a new van starts available today.
    const body = Object.fromEntries(Object.entries(values).map(([k, v]) => [k, v.trim() === "" ? null : v.trim()]));
    if (sameEnd) {
      body.end_lat = body.start_lat;
      body.end_lng = body.start_lng;
      body.end_maps_link = body.start_maps_link;
    }
    body.available = van ? van.available : true;
    setSaving(true);
    try {
      await onSave(body);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(String(err)));
    } finally {
      setSaving(false);
    }
  }

  return (
    <form aria-label="Van details" className="van-form" onSubmit={save}>
      <h3>{van ? `Edit ${van.name}` : "Add a van"}</h3>
      {error && <ErrorMessage error={error} />}
      <div className="fields">
        {START_FIELDS.map(field)}
        <label className="same-end">
          <input type="checkbox" checked={sameEnd} onChange={(e) => setSameEnd(e.target.checked)} />
          <span>End point same as start</span>
        </label>
        {!sameEnd && END_FIELDS.map(field)}
        {OTHER_FIELDS.map(field)}
        <label>
          <span>Driver pay</span>
          <select value={values.pay_mode} onChange={set("pay_mode")}>
            {PAY_MODES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
      </div>
      <div className="buttons">
        <button type="submit" className="primary" disabled={saving}>Save van</button>
        <button type="button" onClick={onCancel}>Cancel</button>
      </div>
    </form>
  );
}

// vans: the saved vans (from App); onChange(vans) gives App the new list.
export default function VansPage({ vans, onChange }) {
  const [editing, setEditing] = useState(null);     // null, "new", or the van being edited
  const [removing, setRemoving] = useState(null);   // the van asking "Remove ...?"
  const [importFile, setImportFile] = useState(null);
  const [notice, setNotice] = useState(null);       // e.g. "Imported: added V3."
  const [error, setError] = useState(null);

  // Do something on the server, then show the saved vans again.
  async function update(work) {
    setError(null);
    setNotice(null);
    try {
      await work();
      onChange((await getVans()).vans);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(String(err)));
    }
  }

  async function save(body) {
    // Errors here go back to the form (it shows them and keeps what was typed).
    if (editing === "new") await addVan(body);
    else await changeVan(editing.vehicle_id, body);
    onChange((await getVans()).vans);
    setEditing(null);
  }

  async function runImport(event) {
    event.preventDefault();
    if (!importFile) {
      setError(new ApiError("Choose a vans file first."));
      return;
    }
    setError(null);
    try {
      const answer = await importVans(importFile);
      const parts = [];
      if (answer.added.length) parts.push(`added ${answer.added.join(", ")}`);
      if (answer.updated.length) parts.push(`updated ${answer.updated.join(", ")}`);
      setNotice(`Imported: ${parts.join("; ") || "nothing to change"}.`);
      onChange(answer.vans);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(String(err)));
    }
  }

  return (
    <section aria-labelledby="vans-page-title" className="vans-page">
      <h2 id="vans-page-title">My vans</h2>
      <p className="muted">Your vans are saved here and used for every plan. Switch off a van that isn't available today.</p>
      {error && <ErrorMessage error={error} />}
      {notice && <p role="status" className="notice">{notice}</p>}

      {vans?.length === 0 && <p>No vans saved yet. Add one below, or import a vans file.</p>}
      <ul className="van-list">
        {(vans ?? []).map((van) => (
          <li key={van.vehicle_id} aria-label={van.name} className={van.available ? "van-row" : "van-row off"}>
            <div className="van-info">
              <strong>{van.name}</strong> <span className="muted">({van.vehicle_id})</span>
              <div>{van.capacity} boxes, {van.shift_start}-{van.shift_end}</div>
            </div>
            <label className="switch">
              <input type="checkbox" role="switch" checked={van.available}
                     onChange={() => update(() => changeVan(van.vehicle_id, { ...van, available: !van.available }))} />
              <span>Available today</span>
            </label>
            {removing === van ? (
              <div className="confirm">
                <span>Remove {van.name}?</span>
                <button type="button" onClick={() => { setRemoving(null); update(() => removeVan(van.vehicle_id)); }}>
                  Yes, remove
                </button>
                <button type="button" onClick={() => setRemoving(null)}>Keep</button>
              </div>
            ) : (
              <div className="buttons">
                <button type="button" onClick={() => setEditing(van)}>Edit</button>
                <button type="button" onClick={() => setRemoving(van)}>Remove</button>
              </div>
            )}
          </li>
        ))}
      </ul>

      {editing ? (
        <VanForm key={editing === "new" ? "new" : editing.vehicle_id} van={editing === "new" ? null : editing}
                 onSave={save} onCancel={() => setEditing(null)} />
      ) : (
        <button type="button" className="primary" onClick={() => setEditing("new")}>Add a van</button>
      )}

      <form className="import" onSubmit={runImport}>
        <h3>Import from a file</h3>
        <p className="muted">Vans in the file are added, or updated when their van ID is already saved. Other vans stay.</p>
        <label>
          <span>Vans file (CSV or Excel)</span>
          <input type="file" accept=".csv,.xlsx" onChange={(e) => setImportFile(e.target.files[0] ?? null)} />
        </label>
        <button type="submit">Import</button>
      </form>
    </section>
  );
}
