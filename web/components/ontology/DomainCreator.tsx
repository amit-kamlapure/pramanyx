"use client";

import { Loading } from "@/components/ui/states";
import { useEffect, useId, useState } from "react";

import { PROSE_TEXT } from "@/components/definitions/DefinitionBody";
import { Button } from "@/components/ui/button";
import { IconPicker } from "@/components/ui/icon-picker";
import { Input } from "@/components/ui/input";
import { PeopleField } from "@/components/ui/people-field";
import { RichText } from "@/components/ui/rich-text";
import { SelectField } from "@/components/ui/select";
import { AREA_ICON_PICKER, DEFAULT_AREA_ICON, findAreaIcons } from "@/lib/areaIcons";
import { createArea, readAreas, type BusinessArea } from "@/lib/areas";

type Props = {
  connectionId: string;
  parent?: string;
  onCreated: (id: string) => void;
  onCancel: () => void;
};

const MAX_DESCRIPTION = 2000;
const field = { display: "grid", gap: 4, minWidth: 0, color: "var(--t2)" };
const problem = { color: "var(--red5)", margin: 0 };
const message = (error: unknown) => error instanceof Error ? error.message : String(error);

/** A domain is an organisation business area. Its source is the area id, never an access grant. */
export function DomainCreator(props: Props) {
  return <DomainForm key={JSON.stringify([props.connectionId, props.parent])} {...props} />;
}

function DomainForm({ connectionId, parent = "", onCreated, onCancel }: Props) {
  const prefix = useId();
  const [areas, setAreas] = useState<BusinessArea[] | null>(null);
  const [loadError, setLoadError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [icon, setIcon] = useState(DEFAULT_AREA_ICON);
  const [source, setSource] = useState<string>();
  const [name, setName] = useState("");
  const [subtitle, setSubtitle] = useState("");
  const [description, setDescription] = useState("");
  const [technical, setTechnical] = useState<string[]>([]);
  const [business, setBusiness] = useState<string[]>([]);
  const [parentId, setParentId] = useState(parent);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!connectionId) return;
    let live = true;
    readAreas(connectionId).then(({ areas }) => { if (live) setAreas(areas); })
      .catch((e) => { if (live) setLoadError(message(e)); });
    return () => { live = false; };
  }, [connectionId, attempt]);

  // Suggest an identifier until the person chooses their own.
  const id = source ?? name.toLowerCase().replace(/[^a-z0-9]+/g, "_").slice(0, 60).replace(/^_|_$/g, "");
  const idError = (id || name.trim()) && !/^[a-z0-9]+(_[a-z0-9]+)*$/.test(id)
    ? "Use lowercase letters and digits, with underscores between words."
    : id === "other" || areas?.some((area) => area.id === id) ? "This identifier is already in use." : "";
  const missingParent = !!areas && !!parentId && !areas.some((a) => a.id === parentId);
  const ready = areas && id && !idError && name.trim() && !missingParent && description.length <= MAX_DESCRIPTION;
  const create = async () => {
    if (!ready || busy) return;
    setBusy(true);
    setError("");
    let created: string;
    try {
      created = await createArea(connectionId, {
        id, icon, name: name.trim(), question: subtitle.trim(), description: description.trim(),
        technical_owners: technical, business_owners: business, parent: parentId,
      });
    } catch (e) {
      setError(message(e));
      setBusy(false);
      return;
    }
    onCreated(created);
  };

  return (
    <section role="form" aria-labelledby={prefix} aria-busy={busy} data-testid="domain-creator"
      className="aug-fs-sm" style={{ display: "flex", flexDirection: "column", minWidth: 0, height: "100%", minHeight: 0 }}>
      <h2 id={prefix} className="aug-fs-h2" style={{ margin: 0, padding: "16px 16px 12px" }}>Create domain</h2>
      <div inert={busy} style={{ display: "grid", alignContent: "start", gap: 14, overflowY: "auto", padding: "4px 16px 16px" }}
        onChange={() => setError("")}>
        <div style={{ display: "grid", gridTemplateColumns: "auto minmax(0, 1fr)", gap: 12 }}>
          <div style={{ ...field, justifyItems: "start", alignContent: "start" }}>
            <span>Icon</span>
            <IconPicker label="Icon" value={icon} onChange={setIcon} groups={AREA_ICON_PICKER} find={findAreaIcons} />
          </div>
          <div style={field}>
            <label htmlFor={prefix + "-source"}>Source</label>
            <Input id={prefix + "-source"} value={id} required maxLength={60} placeholder="customer_support"
              autoCapitalize="none" spellCheck={false} aria-invalid={!!idError} aria-describedby={prefix + "-hint"}
              onChange={(e) => setSource(e.target.value)} />
            <span id={prefix + "-hint"} className="aug-fs-xs" style={{ color: idError ? "var(--red5)" : "var(--t3)" }}>
              {idError || "A new tag that identifies this domain."}
            </span>
          </div>
        </div>
        <label style={field}>Display name
          <Input required value={name} maxLength={200} placeholder="Customer support" onChange={(e) => setName(e.target.value)} />
        </label>
        <label style={field}>Subtitle
          <Input value={subtitle} maxLength={200} placeholder="What questions does this domain answer?"
            onChange={(e) => setSubtitle(e.target.value)} />
        </label>
        <div style={field}>
          <span>Description</span>
          <RichText label="Description" kind={PROSE_TEXT} value={description} onChange={setDescription}
            placeholder="Describe what belongs in this domain" minHeight={96} max={MAX_DESCRIPTION} />
        </div>
        <div style={field}>
          <label htmlFor={prefix + "-technical"}>Technical contacts</label>
          <PeopleField acceptTypedContact id={prefix + "-technical"} label="Technical contacts" value={technical} onChange={setTechnical}
            placeholder="Type a name or email and press Enter" />
        </div>
        <div style={field}>
          <label htmlFor={prefix + "-business"}>Business contacts</label>
          <PeopleField acceptTypedContact id={prefix + "-business"} label="Business contacts" value={business} onChange={setBusiness}
            placeholder="Type a name or email and press Enter" />
        </div>
        <div style={field}>
          <label htmlFor={prefix + "-parent"}>Parent</label>
          <SelectField id={prefix + "-parent"} aria-label="Parent" value={parentId} disabled={!areas}
            onChange={(e) => { setParentId(e.target.value); setError(""); }}>
            <option value="">No parent</option>
            {missingParent && <option disabled value={parentId}>Unavailable ({parentId})</option>}
            {areas?.map((area) => <option key={area.id} value={area.id}>{area.name}</option>)}
          </SelectField>
          {missingParent && <span role="alert" style={problem}>Choose a parent available on this connection or select No parent.</span>}
        </div>
      </div>
      <div style={{ display: "grid", gap: 8, padding: "12px 16px", marginTop: "auto", borderTop: "1px solid var(--divide)" }}>
        {!connectionId ? <span role="alert" style={problem}>Choose a connection to create a domain.</span>
          : loadError ? <div role="alert" style={problem}>{loadError}{" "}
            <Button size="xs" variant="outline" onClick={() => { setLoadError(""); setAttempt(attempt + 1); }}>Retry</Button>
          </div> : !areas && <Loading inline what="domains" />}
        {error && <span role="alert" style={problem}>{error}</span>}
        <div style={{ display: "flex", justifyContent: "flex-end", gap: 8 }}>
          <Button type="button" variant="outline" disabled={busy} onClick={onCancel}>Cancel</Button>
          <Button type="button" disabled={!ready || busy} onClick={() => void create()}>{busy ? "Creating…" : "Create"}</Button>
        </div>
      </div>
    </section>
  );
}
