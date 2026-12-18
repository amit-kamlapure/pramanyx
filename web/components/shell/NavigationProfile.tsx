"use client";

import { SelectField } from "@/components/ui/select";
import { toast } from "@/components/ui/toast";
import { useExperience } from "@/lib/profiles";

export function ProfilePicker() {
  const { choices, profile, choose } = useExperience();
  if (choices.length < 2) return null;
  return <div style={{ margin: "6px 10px" }}>
    <SelectField aria-label="Navigation profile" value={profile.id} style={{ width: "100%" }}
      onChange={e => { void choose(e.target.value).catch(error => toast.error(error.message)); }}>
      {choices.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
    </SelectField>
  </div>;
}
