// What the owner plans for (decision G in CLAUDE.md), and remembering it.
//
// A "choice" is a small object: { choice: "cost" }, or for the custom mix
// { choice: "custom", balance: 70 }. It is kept in the browser's
// localStorage, a small store that stays between visits on this browser.

export const MAIN_CHOICES = ["cost", "balanced", "fastest"];
export const DEFAULT_CHOICE = { choice: "cost" };
const STORAGE_KEY = "routeiq.choice";
const CARD_BALANCE = 50; // the Balanced button (and card) mixes cost and finish 50/50

// Used when the server's list of objectives can't be loaded: the same
// labels, with a general waiting message.
export const FALLBACK_OBJECTIVES = [
  { name: "cost", label: "Cheapest", advanced: false },
  { name: "balanced", label: "Balanced", advanced: false },
  { name: "fastest", label: "Fastest", advanced: false },
  { name: "distance", label: "Shortest distance", advanced: true },
].map((o) => ({ ...o, waiting_message: "Planning routes, this can take up to a minute or two" }));

function isValid(stored) {
  if (!stored || typeof stored !== "object") return false;
  if (stored.choice === "custom") {
    return Number.isInteger(stored.balance) && stored.balance >= 0 && stored.balance <= 100;
  }
  return [...MAIN_CHOICES, "distance"].includes(stored.choice);
}

// The remembered choice, or Cheapest for a first visit (or anything odd stored).
export function loadChoice() {
  try {
    const stored = JSON.parse(localStorage.getItem(STORAGE_KEY));
    if (isValid(stored)) return stored;
  } catch {
    // Not JSON: fall through to the default.
  }
  return DEFAULT_CHOICE;
}

export function saveChoice(choice) {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(choice));
}

export function isAdvanced(choice) {
  return !MAIN_CHOICES.includes(choice.choice);
}

// The API options for a choice: only the chosen objective is planned.
export function choiceOptions(choice) {
  if (choice.choice === "balanced") return { objective: "balanced", balance: CARD_BALANCE };
  if (choice.choice === "custom") return { objective: "balanced", balance: choice.balance };
  return { objective: choice.choice };
}

// Which objective's waiting message to show while planning.
export function waitingObjective(choice) {
  return choiceOptions(choice).objective;
}

// A plan's name, from the plan itself (it may come from a Compare card).
export function planName(plan, objectives) {
  const label = (name) => objectives.find((o) => o.name === name)?.label ?? name;
  if (plan.objective === "balanced") {
    const slider = plan.balanced?.slider;
    return slider === CARD_BALANCE ? label("balanced") : `Custom mix (${slider})`;
  }
  return label(plan.objective);
}

// Which compare waiting message fits the plan on screen (see the API's
// COMPARE_WAITING_MESSAGES): what is left to plan depends on it.
export function compareMessageKey(plan) {
  if (plan.objective === "cost" || plan.objective === "fastest") return plan.objective;
  if (plan.objective === "balanced" && plan.balanced?.slider === CARD_BALANCE) return "balanced";
  return "other";
}
