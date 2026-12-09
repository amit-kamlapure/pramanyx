/**
 * The connection an answer was asked on, from whichever of its parts names it; "" when none does.
 *
 * The card's foot — 👍 👎, and "Schedule it / Keep on a dashboard / Make an agent from it" — is drawn for an answer on a
 * connection. `ask` names it as `connection`; an agent's answer (`ask_<agent>`) and an answer kept before the field
 * existed did not, and went without their foot (the audit, 2026-12-08). It is read here from wherever the answer does
 * say it: its own fields, its envelope, its receipt.
 */
export function connectionOf(answer) {
  if (!answer || typeof answer !== "object") return "";
  const env = answer.envelope && typeof answer.envelope === "object" ? answer.envelope : null;
  const prov = env && env.provenance && typeof env.provenance === "object" ? env.provenance : null;
  return String(answer.connection || answer.connection_id || env?.connection_id || prov?.connection_id
    || answer.receipt?.artifact?.conn_id || answer.receipt?.connection?.id || "");
}
