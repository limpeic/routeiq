// The whole page. App keeps the page's "state" (what React remembers between
// redraws): the options from the server, the owner's choice, the form, the
// plan on screen, the Compare cards, and any waiting or error message.
// Every time a piece of state changes, React calls App() again and updates
// the page to match what it returns.
import { useEffect, useState } from "react";
import { ApiError, compareChoices, getOptions, getVans, planUpload } from "./api.js";
import {
  FALLBACK_OBJECTIVES, choiceOptions, compareMessageKey, loadChoice, planName, saveChoice,
} from "./choice.js";
import ObjectiveChoice from "./components/ObjectiveChoice.jsx";
import PlanSummary from "./components/PlanSummary.jsx";
import CompareCards from "./components/CompareCards.jsx";
import RouteMap from "./components/RouteMap.jsx";
import VanPanels from "./components/VanPanels.jsx";
import SkippedLists from "./components/SkippedLists.jsx";
import { ErrorMessage, Waiting, Warnings } from "./components/Message.jsx";
import VansPage, { NONE_AVAILABLE, NO_VANS } from "./components/VansPage.jsx";

// Today as YYYY-MM-DD in this computer's time zone (only used when the
// server's default can't be loaded).
function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 10);
}

export default function App() {
  const [info, setInfo] = useState(null);              // GET /api/options
  const [choice, setChoice] = useState(loadChoice);    // the remembered choice, or Cheapest
  const [ordersFile, setOrdersFile] = useState(null);
  const [vansFile, setVansFile] = useState(null);
  const [date, setDate] = useState("");
  const [traffic, setTraffic] = useState(true);
  const [waiting, setWaiting] = useState(null);        // waiting message while the server works
  const [error, setError] = useState(null);            // { message, problems }
  const [firstPlan, setFirstPlan] = useState(null);    // the plan made with Plan routes
  const [shown, setShown] = useState(null);            // the plan on screen (may be a Compare card)
  const [choices, setChoices] = useState(null);        // the Compare answer
  const [highlight, setHighlight] = useState(null);    // { van, number } of the stop picked in a panel

  // Show a plan (a new one, or a Compare card); a highlight belongs to the old one.
  function show(plan) {
    setShown(plan);
    setHighlight(null);
  }

  // Clicking a stop highlights it; clicking it again clears the highlight.
  function toggleHighlight(van, number) {
    setHighlight((current) => (current?.van === van && current?.number === number ? null : { van, number }));
  }

  const [tab, setTab] = useState("plan");             // "plan" or "vans" (My vans)
  const [vans, setVans] = useState(null);            // the saved vans (null until loaded)

  // useEffect runs code after the page is drawn; with [] only once, at the
  // start: load the objectives and defaults, and the saved vans.
  useEffect(() => {
    getVans().then((loaded) => setVans(loaded.vans)).catch(() => setVans(null));
    getOptions()
      .then((loaded) => {
        setInfo(loaded);
        setDate((current) => current || loaded.defaults.date);
      })
      .catch((err) => {
        setError(err instanceof ApiError ? err : new ApiError(String(err)));
        setDate((current) => current || today());
      });
  }, []);

  const objectives = info?.objectives ?? FALLBACK_OBJECTIVES;

  // Wait for the server; show the message meanwhile and any error after.
  async function withWaiting(message, work) {
    setError(null);
    setWaiting(message);
    try {
      await work();
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(String(err)));
    } finally {
      setWaiting(null);
    }
  }

  async function handlePlan(event) {
    event.preventDefault(); // a form would otherwise reload the page
    if (!ordersFile) {
      setError(new ApiError("Choose an orders file first."));
      return;
    }
    // No vans file for this plan, and no saved van available: say how to add vans.
    if (!vansFile && vans && !vans.some((v) => v.available)) {
      setError(new ApiError(vans.length ? NONE_AVAILABLE : NO_VANS));
      return;
    }
    saveChoice(choice); // remembered for next time
    const message = objectives.find((o) => o.name === choiceOptions(choice).objective)?.waiting_message;
    await withWaiting(message, async () => {
      const options = { ...choiceOptions(choice), date, traffic };
      const plan = await planUpload({ ordersFile, vansFile, options });
      setFirstPlan(plan);
      show(plan);
      setChoices(null); // cards from an earlier plan don't belong to this one
    });
  }

  async function handleCompare() {
    const message = info?.compare_waiting_messages?.[compareMessageKey(firstPlan)] ?? "Planning the other options";
    await withWaiting(message, async () => {
      setChoices(await compareChoices(firstPlan.plan_id));
    });
  }

  const busy = waiting !== null;
  const availableVans = vans?.filter((v) => v.available).length ?? 0;
  const goToVans = (label) => <button type="button" className="link" onClick={() => setTab("vans")}>{label}</button>;

  return (
    <main className="app">
      <h1>RouteIQ</h1>
      <div role="tablist" className="tabs">
        {[["plan", "Plan"], ["vans", "My vans"]].map(([name, label]) => (
          <button key={name} type="button" role="tab" aria-selected={tab === name} onClick={() => setTab(name)}>
            {label}
          </button>
        ))}
      </div>

      {/* Both tabs stay on the page (one hidden), so a chosen file or a plan
          isn't lost when switching. */}
      <div hidden={tab !== "vans"}>
        <VansPage vans={vans} onChange={setVans} />
      </div>

      <div hidden={tab !== "plan"}>
      <form onSubmit={handlePlan} className="plan-form">
        <label>
          <span>Orders file</span>
          <input type="file" accept=".csv,.xlsx" onChange={(e) => setOrdersFile(e.target.files[0] ?? null)} />
        </label>
        <div data-testid="vans-line" className="vans-line">
          {vansFile ? (
            <span>Vans: from {vansFile.name}, for this plan only (not saved)</span>
          ) : vans === null ? null : vans.length === 0 ? (
            <><span>{NO_VANS}</span> {goToVans("Go to My vans")}</>
          ) : availableVans === 0 ? (
            <><span>{NONE_AVAILABLE}</span> {goToVans("Go to My vans")}</>
          ) : (
            <><span>Vans: {availableVans} of {vans.length} available today</span> {goToVans("Manage vans")}</>
          )}
        </div>
        <label>
          <span>Date</span>
          <input type="date" value={date} onChange={(e) => setDate(e.target.value)} />
        </label>
        <label className="inline">
          <input type="checkbox" checked={traffic} onChange={(e) => setTraffic(e.target.checked)} />
          <span>Use traffic factors</span>
        </label>

        <ObjectiveChoice objectives={objectives} choice={choice} onChange={setChoice}>
          {/* Under Advanced: other vans for one plan (a demo file, a what-if); not saved. */}
          <label className="file-choice">
            <span>Use a different vans file for this plan only</span>
            <input type="file" accept=".csv,.xlsx" onChange={(e) => setVansFile(e.target.files[0] ?? null)} />
          </label>
        </ObjectiveChoice>

        <button type="submit" className="primary" disabled={busy}>Plan routes</button>
      </form>

      {waiting && <Waiting text={waiting} />}
      {error && <ErrorMessage error={error} />}

      {shown && (
        <PlanSummary plan={shown} title={`${planName(shown, objectives)} plan`}>
          <button type="button" onClick={handleCompare} disabled={busy}>Compare with other options</button>
        </PlanSummary>
      )}

      {shown && <Warnings warnings={shown.input_warnings} />}
      {shown && <RouteMap plan={shown} highlight={highlight} />}
      {shown && <VanPanels plan={shown} highlight={highlight} onHighlight={toggleHighlight} />}
      {shown && <SkippedLists plan={shown} />}

      {choices && (
        <CompareCards choices={choices} objectives={objectives} shownId={shown?.plan_id}
                      yoursName={planName(firstPlan, objectives)} onShow={show} />
      )}
      </div>
    </main>
  );
}
