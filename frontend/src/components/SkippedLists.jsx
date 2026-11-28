// Orders the plan couldn't fit (skipped, with the reason and labels), and
// orders left out on purpose (include = no: "Not planned today").
import { boxes } from "../format.js";
import Label, { FLEXIBLE_EXPLANATION, maybeExplanation } from "./Label.jsx";

const describe = (order) => `${order.customer} (${order.order_id}), ${boxes(order.quantity)}, ${order.window}`;

export default function SkippedLists({ plan }) {
  const maybePct = plan.confidence?.maybe_lighter_pct;
  return (
    <>
      {plan.skipped.length > 0 && (
        <section aria-labelledby="skipped-title" className="lists">
          <h2 id="skipped-title">Skipped orders</h2>
          <ul>
            {plan.skipped.map((order) => (
              <li key={order.order_id}>
                <div>
                  {describe(order)}{" "}
                  {order.maybe && <Label text="MAYBE" tone="hope" explanation={maybeExplanation(maybePct)} />}{" "}
                  {order.priority === "flexible" && <Label text="flexible" tone="info" explanation={FLEXIBLE_EXPLANATION} />}
                </div>
                <div className="muted">{order.detail}</div>
              </li>
            ))}
          </ul>
        </section>
      )}
      {plan.not_planned.length > 0 && (
        <section aria-labelledby="not-planned-title" className="lists">
          <h2 id="not-planned-title">Not planned today</h2>
          <ul>
            {plan.not_planned.map((order) => <li key={order.order_id}>{describe(order)}</li>)}
          </ul>
        </section>
      )}
    </>
  );
}
