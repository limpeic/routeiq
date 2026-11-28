// The waiting message and the error message.
// role="status" and role="alert" tell screen readers to read them out, and
// let the checks find them.

export function Waiting({ text }) {
  return (
    <p role="status" className="waiting">
      <span className="spinner" aria-hidden="true" /> {text}
    </p>
  );
}

export function ErrorMessage({ error }) {
  return (
    <div role="alert" className="error">
      <p>{error.message}</p>
      {error.problems?.length > 0 && (
        <ul>
          {error.problems.map((problem) => (
            <li key={problem}>{problem}</li>
          ))}
        </ul>
      )}
    </div>
  );
}
