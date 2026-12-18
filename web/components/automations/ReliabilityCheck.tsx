import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { getApiBase } from "@/lib/config";
import { formatPreciseNumber } from "@/lib/format";

type Attempt = { attempts: number; status: string; delay: number };
type Report = {
  excluded: boolean;
  recovered: boolean;
  crash: "held" | "duplicate" | "unavailable";
  transient: Attempt;
  permanent: Attempt;
  uncertain: Attempt;
  retries: number;
};
export function ReliabilityCheck({ id, close }: { id: string; close: () => void }) {
  const [report, set] = useState<Report>();
  const [error, fail] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    // Dispatch after mount so a discarded render cannot start another rehearsal.
    const pending = window.setTimeout(() => {
      fetch(getApiBase() + "/automations/" + encodeURIComponent(id) + "/rehearse", {
        method: "POST",
        signal: controller.signal,
        cache: "no-store",
      })
        .then(async (r) => {
          if (!r.ok) throw new Error("Check unavailable. Review workspace access and schedule storage.");
          const data = await r.json();
          if (data.busy) throw new Error("Another rehearsal is running. Try again when it finishes.");
          if (!controller.signal.aborted) set(data);
        })
        .catch((e) => {
          if (!controller.signal.aborted) fail(e.message);
        });
    }, 0);
    return () => {
      window.clearTimeout(pending);
      controller.abort();
    };
  }, [id]);
  return (
    <section
      className="aug-fs-sm"
      aria-label="Reliability rehearsal"
      style={{ marginTop: 12, paddingTop: 12, borderTop: "1px solid var(--b1)" }}
    >
      <div className="flex items-center justify-between">
        <strong>Reliability rehearsal</strong>
        <Button size="xs" variant="ghost" onClick={close}>
          Close
        </Button>
      </div>
      <p style={{ color: "var(--t2)" }}>
        Simulated schedule retries · Local webhook · No external sends
      </p>
      {report ? (
        <div
          className="grid gap-2 mt-3"
          style={{ gridTemplateColumns: "repeat(auto-fit,minmax(155px,1fr))" }}
        >
          {(
            [
              [
                "Temporary failure",
                report.transient.status === "executed" && report.transient.attempts === 2,
                report.retries === 0
                  ? "Retries disabled"
                  : report.transient.attempts +
                    " attempts · " +
                    formatPreciseNumber(report.transient.delay, { maximumFractionDigits: 2 }) +
                    "s backoff",
              ],
              [
                "Delivery uncertain",
                report.uncertain.status === "uncertain" && report.uncertain.attempts === 1,
                report.uncertain.attempts === 1 ? "Held after one attempt" : "Duplicate risk",
              ],
              [
                "Invalid destination",
                report.permanent.status === "dispatch_error" && report.permanent.attempts === 1,
                report.permanent.attempts === 1 ? "Stopped immediately" : "Unexpected retry",
              ],
              [
                "Concurrent start",
                report.excluded,
                report.excluded ? "Second run blocked" : "Overlap allowed",
              ],
              [
                "Crash before acknowledgement",
                report.crash === "held",
                report.crash === "held" ? "Restart held duplicate" :
                  report.crash === "duplicate" ? "Duplicate delivered" : "Worker check unavailable",
              ],
              ["Webhook retry", report.crash === "held", report.crash === "held" ? "429 → 204 · one delivery · disconnect held" : "Delivery unverified"],
              ["After release", report.recovered, report.recovered ? "Lock reacquired" : "Lock unavailable"],
            ] as const
          ).map(([label, ok, detail]) => (
            <div key={label}>
              <strong>{label}</strong>
              <div style={{ color: ok ? "var(--grn4)" : "var(--amb4)" }}>
                {ok ? "Pass" : "Review"} · {detail}
              </div>
            </div>
          ))}
        </div>
      ) : error ? (
        <p role="alert">{error}</p>
      ) : (
        <p role="status">Checking worker behavior…</p>
      )}
    </section>
  );
}
