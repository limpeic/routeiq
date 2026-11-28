// The totals of the plan on screen. (Van panels and the map come in items 6 and 7.)
import { km, rupiah } from "../format.js";

export default function PlanSummary({ plan, title, children }) {
  const delivered = plan.routes.reduce((sum, route) => sum + route.stops.length, 0);
  const total = delivered + plan.skipped.length; // orders planned today (not counting "not planned")

  return (
    <section aria-labelledby="plan-title" className="plan">
      <h2 id="plan-title">{title}</h2>
      <dl className="totals">
        {[
          ["Total cost", rupiah(plan.total_cost)],
          ["Distance", km(plan.total_km)],
          ["Last van back", plan.last_return],
          ["Delivered", `${delivered} of ${total}`],
          ["Skipped", plan.skipped.length],
          ["Not planned today", plan.not_planned.length],
        ].map(([label, value]) => (
          // Each label (dt) and its value (dd) stay together in one box.
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {children}
    </section>
  );
}
