// Input problems and warnings from the server look like
//   "Order O01: lat 106.8, lng -6.2 is outside Greater Jakarta ..."
//   "Van V1: capacity must be a whole number ..."
//   "order_id O03 is used by 2 orders (each must be unique)"
// To make a long list readable, group them by file, then by order or van.

const WHO = /^((Order|Van) [^:]+): (.+)$/s;

// [{ title, entries: [{ who, texts: [...] }] }]; "who" is null for messages
// that aren't about one order or van. Groups with nothing in them are left out.
export function groupMessages(messages) {
  const groups = [
    { key: "Order", title: "In the orders file", entries: [] },
    { key: "Van", title: "In the vans file", entries: [] },
    { key: null, title: "Other", entries: [] },
  ];
  for (const message of messages) {
    const match = WHO.exec(message);
    if (!match) {
      groups[2].entries.push({ who: null, texts: [message] });
      continue;
    }
    const [, who, kind, text] = match;
    const group = groups.find((g) => g.key === kind);
    const entry = group.entries.find((e) => e.who === who);
    if (entry) entry.texts.push(text);
    else group.entries.push({ who, texts: [text] });
  }
  return groups.filter((g) => g.entries.length > 0);
}
