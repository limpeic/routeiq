// The waiting message, the error message and the input warnings.
// role="status" and role="alert" tell screen readers to read them out, and
// let the checks find them.
import { useEffect, useState } from "react";
import { groupMessages } from "../problems.js";

// "12 s so far", "1 min 5 s so far"
function soFar(seconds) {
  const minutes = Math.floor(seconds / 60);
  return minutes ? `${minutes} min ${seconds % 60} s so far` : `${seconds} s so far`;
}

// The longest usual wait in a message like "usually 5 to 40 seconds" (40), or null.
function usualMaxSeconds(text) {
  const match = /to (\d+) seconds/.exec(text);
  return match ? Number(match[1]) : null;
}

export function Waiting({ text }) {
  const [seconds, setSeconds] = useState(0);
  // Count the seconds while this message is on screen. The function returned
  // from useEffect runs when the message goes away: stop the clock.
  useEffect(() => {
    const timer = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(timer);
  }, []);
  const usual = usualMaxSeconds(text);
  return (
    <p role="status" className="waiting">
      <span className="spinner" aria-hidden="true" />
      <span>
        {text}
        {seconds > 0 && ` (${soFar(seconds)})`}
        {usual !== null && seconds > usual && " Taking longer than usual, still working."}
      </span>
    </p>
  );
}

// Messages grouped by file, then by order or van (see problems.js).
function GroupedList({ messages }) {
  return groupMessages(messages).map((group) => (
    <div key={group.title} className="message-group">
      <h3>{group.title}</h3>
      <ul>
        {group.entries.map((entry, i) =>
          entry.who === null ? (
            <li key={`other-${i}`}>{entry.texts[0]}</li>
          ) : (
            <li key={entry.who}>
              <strong>{entry.who}</strong>
              <ul>
                {entry.texts.map((text, j) => <li key={j}>{text}</li>)}
              </ul>
            </li>
          ),
        )}
      </ul>
    </div>
  ));
}

export function ErrorMessage({ error }) {
  return (
    <div role="alert" className="error">
      <p>{error.message}</p>
      {error.problems?.length > 0 && <GroupedList messages={error.problems} />}
    </div>
  );
}

// Things worth checking that didn't stop planning (e.g. a phone number that
// lost its leading 0). Shown next to the plan, not as an error.
export function Warnings({ warnings }) {
  if (!warnings?.length) return null;
  return (
    <section aria-labelledby="warnings-title" className="warnings">
      <h2 id="warnings-title">Please check</h2>
      <p>The plan was made, but these look wrong in the files:</p>
      <GroupedList messages={warnings} />
    </section>
  );
}
