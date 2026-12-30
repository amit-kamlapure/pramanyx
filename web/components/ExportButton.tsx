"use client";

/**
 * ExportButton — download a stored analysis as PDF, PowerPoint, Excel or Word. Excel carries every stored row.
 *
 * Hits GET /investigations/{id}/export?format=… (server-side serializer that
 * renders the report's prose, KPIs, charts and tables). The optional "AI
 * executive summary" toggle sets ?narrate=true (best-effort LLM detailing).
 */
import { useEffect, useRef, useState } from "react";
import { downloadInvestigationExport, type ExportFormat } from "@/lib/api";
import { Icon, type IconName } from "@/components/ui/icon";
import { Checkbox } from "@/components/ui/checkbox";
import { Button, menuRowStyle } from "@/components/ui/button";

const FORMATS: { fmt: ExportFormat; label: string; icon: IconName }[] = [
  { fmt: "pdf", label: "PDF document", icon: "brief" },
  { fmt: "pptx", label: "PowerPoint (.pptx)", icon: "chart" },
  { fmt: "xlsx", label: "Excel (.xlsx), every row", icon: "table" },
  { fmt: "docx", label: "Word (.docx)", icon: "brief" },
];

export function ExportButton({ invId, inline }: { invId: string; inline?: boolean }) {
  const [open, setOpen] = useState(false);
  const [narrate, setNarrate] = useState(false);
  const [busy, setBusy] = useState<null | ExportFormat>(null);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, [open]);

  const [failed, setFailed] = useState(false);
  const go = async (fmt: ExportFormat) => {
    setBusy(fmt);
    setFailed(false);
    try {
      await downloadInvestigationExport(invId, fmt, narrate);
      setOpen(false);
    } catch {
      setFailed(true);
    } finally {
      setBusy(null);
    }
  };

  const item: React.CSSProperties = {
    display: "flex", alignItems: "center", gap: 8, width: "100%",
    padding: "7px 10px", borderRadius: "var(--r1)", fontSize: 12,
    color: "var(--t2)", background: "transparent", border: "none",
    cursor: "pointer", textAlign: "left",
  };

  return (
    <div ref={ref} style={{ position: "relative" }}>
      <Button variant="plain" size="xs"
        onClick={() => setOpen(v => !v)}
        title="Download this analysis as PDF, PowerPoint, Excel or Word"
        aria-expanded={open}
        style={inline ? menuRowStyle : {
          display: "inline-flex", alignItems: "center", gap: 6,
          padding: "4px 10px", borderRadius: "var(--r2)", fontSize: 12,
          background: "var(--gray-a3)",
          color: "var(--t2)", cursor: "pointer", transition: "background-color .1s, color .1s",
        }}
        onMouseEnter={inline ? undefined : e => { e.currentTarget.style.color = "var(--t1)"; e.currentTarget.style.background = "var(--gray-a4)"; }}
        onMouseLeave={inline ? undefined : e => { e.currentTarget.style.color = "var(--t2)"; e.currentTarget.style.background = "var(--gray-a3)"; }}
      >
        {!inline && <Icon name="download" size={13} />}
        Export
        {inline ? <span style={{ marginLeft: "auto" }}><Icon name={open ? "chevd" : "chevr"} size={14} /></span>
          : <span style={{ fontSize: 11, opacity: 0.6 }}>▾</span>}
      </Button>

      {open && (
        <div style={{
          position: inline ? "static" : "absolute", right: 0, top: "calc(100% + 6px)", zIndex: 50,
          width: inline ? "100%" : 230, padding: 6, borderRadius: "var(--r2)",
          background: "var(--bg-1)", border: inline ? "none" : "1px solid var(--b2)",
          boxShadow: inline ? "none" : "var(--shadow-lg)",
        }}>
          {failed && <p role="alert" className="aug-fs-sm">Export failed. Check your access and try again.</p>}
          {FORMATS.map(f => (
            <button key={f.fmt} style={item} disabled={!!busy} onClick={() => go(f.fmt)}
              onMouseEnter={e => (e.currentTarget.style.background = "var(--bg-3)")}
              onMouseLeave={e => (e.currentTarget.style.background = "transparent")}>
              <span style={{ color: "var(--t3)", display: "inline-flex" }}><Icon name={f.icon} size={14} /></span>
              <span style={{ flex: 1 }}>{f.label}</span>
              {busy === f.fmt && <Spin />}
            </button>
          ))}
          <label style={{
            display: "flex", alignItems: "center", gap: 8, padding: "8px 10px 4px",
            marginTop: 8, fontSize: 11,
            color: "var(--t3)", cursor: "pointer",
          }}>
            <Checkbox checked={narrate} onChange={e => setNarrate(e.target.checked)} />
            Add AI executive summary
          </label>
        </div>
      )}
    </div>
  );
}

function Spin() {
  return (
    <span aria-hidden className="aug-pending">◐</span>
  );
}
