// Numbers the Indonesian way: dots between thousands, a comma for decimals.
// Intl.NumberFormat is built into JavaScript; "id-ID" is Indonesian.
const whole = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 0 });
const oneDecimal = new Intl.NumberFormat("id-ID", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export const rupiah = (amount) => `Rp ${whole.format(amount)}`; // 550453 -> "Rp 550.453"
export const km = (distance) => `${oneDecimal.format(distance)} km`; // 82.42 -> "82,4 km"

// Minutes as hours and minutes: 175 -> "2 h 55 min", 45 -> "45 min", 120 -> "2 h".
export function duration(minutes) {
  const total = Math.round(minutes);
  const hours = Math.floor(total / 60);
  const rest = total % 60;
  if (hours === 0) return `${rest} min`;
  return rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
}

// A phone number as a tap-to-call link: only digits and a leading +.
// "0812-0000-0108" -> "tel:081200000108", "+62 812-0000-0103" -> "tel:+6281200000103".
export const telHref = (phone) => `tel:${String(phone).replace(/[^\d+]/g, "")}`;

// "1 box", "20 boxes"
export const boxes = (count) => `${count} ${count === 1 ? "box" : "boxes"}`;
