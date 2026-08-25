/**
 * The one place paise -> rupee display formatting happens in this app.
 * Everywhere else -- API responses, this file's own callers -- money stays
 * integer paise (backend AD-06: docs/architecture-decisions.md).
 */
export function formatPaiseAsRupees(paise: number): string {
  const rupees = paise / 100;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: Number.isInteger(rupees) ? 0 : 2,
  }).format(rupees);
}
