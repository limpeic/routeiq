// "Compare with other options": one card per option, side by side.
import { rupiah, km } from "../format.js";

const CARD_ORDER = ["cost", "balanced", "fastest"];

export default function CompareCards({ choices, objectives, shownId, yoursName, onShow }) {
  const label = (name) => objectives.find((o) => o.name === name)?.label ?? name;
  const cards = CARD_ORDER.map((name) => ({ name, title: label(name), plan: choices.cards[name] }));
  if (choices.yours) {
    cards.push({ name: "yours", title: `Your plan (${yoursName})`, plan: choices.yours });
  }
  const titleOf = (name) => cards.find((card) => card.name === name)?.title;

  return (
    <section aria-labelledby="compare-title" className="compare">
      <h2 id="compare-title">Compare options</h2>
      <div className="cards">
        {cards.map(({ name, title, plan }) => {
          const showing = plan.plan_id === shownId;
          const same = choices.same_as[name];
          return (
            <article key={name} aria-labelledby={`card-${name}`} className={showing ? "card showing" : "card"}>
              <h3 id={`card-${name}`}>{title}</h3>
              <p className="cost">{rupiah(plan.total_cost)}</p>
              <p>{km(plan.total_km)}</p>
              <p>Back {plan.last_return}</p>
              {same && <p className="same">Same plan as {titleOf(same)}</p>}
              <button type="button" aria-pressed={showing} onClick={() => onShow(plan)}>
                {showing ? "Showing this plan" : "Show this plan"}
              </button>
            </article>
          );
        })}
      </div>
    </section>
  );
}
