// Numbers the Indonesian way: dots between thousands, a comma for decimals.
// Intl.NumberFormat is built into JavaScript; "id-ID" is Indonesian.
const whole = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 0 });
const oneDecimal = new Intl.NumberFormat("id-ID", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

export const rupiah = (amount) => `Rp ${whole.format(amount)}`; // 550453 -> "Rp 550.453"
export const km = (distance) => `${oneDecimal.format(distance)} km`; // 82.42 -> "82,4 km"
