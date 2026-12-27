"use client";

import { Loading } from "@/components/ui/states";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";
import { getDatasets, getLearnedSkills, type QueryTemplate } from "@/lib/api";
import { useExperience } from "@/lib/profiles";
import { useMe } from "@/lib/useMe";
import { Button } from "@/components/ui/button";
import { SelectField } from "@/components/ui/select";
import { Input } from "@/components/ui/input";

import styles from "./Coworker.module.css";

const Channels = dynamic(() => import("./Channels").then(m => m.Channels));
const Agents = dynamic(() => import("@/components/AgenticAgentsPanel").then(m => m.AgenticAgentsPanel));
const Schedules = dynamic(() => import("@/components/schedules/SchedulesPage").then(m => m.SchedulesPage));
const Discovery = dynamic(() => import("@/components/discover/Discovery").then(m => m.Discovery));
const Connectors = dynamic(() => import("@/components/IntegrationsPanel").then(m => m.IntegrationsPanel));
const Industries = dynamic(() => import("@/components/OrgIndustriesSection").then(m => m.OrgIndustriesSection));

type Props = {
  conn: string;
  view: string;
  connections: { id: string; name: string }[];
  onChat: (agent?: string, connection?: string, question?: string) => void;
};

function Skills({conn, schema}: {conn: string; schema?: string}) {
  const [rows, set] = useState<QueryTemplate[]>();
  const [failed, fail] = useState(false);
  const [query, search] = useState("");
  useEffect(() => {
    const read = new AbortController();
    getLearnedSkills(conn, schema, read.signal).then(list => { if (!read.signal.aborted) set(list); })
      .catch(() => { if (!read.signal.aborted) fail(true); });
    return () => read.abort();
  }, [conn, schema]);
  const matches = rows?.filter(s => [s.display_name, s.description, s.source_table]
    .some(value => value?.toLowerCase().includes(query.trim().toLowerCase())));
  return <div className={styles.content}>
    <Input aria-label="Search skills" placeholder="Search skills" value={query} onChange={e => search(e.target.value)} />
    <div className={styles.cards}>
      {failed ? <p role="alert">Couldn’t load skills.</p> : !matches ? <Loading what="skills" /> :
        matches.length ? matches.map(skill => <article className={styles.card} key={skill.id}>
          <strong>{skill.display_name}</strong><p>{skill.description}</p><p>{skill.source_table}</p>
        </article>) : <p>{query ? "No matching skills." : "No learned skills yet. Save a deep analysis as a skill to reuse its method."}</p>}
    </div>
  </div>;
}

function SkillsByDataset({conn, connections}: Props) {
  const [names, setNames] = useState<string[]>();
  const [selected, select] = useState("");
  const [failed, fail] = useState(false);
  useEffect(() => {
    const read = new AbortController();
    getDatasets(conn, read.signal).then(result => {
      if (!read.signal.aborted) setNames(result.schemas.filter(s => !s.off).map(s => s.name));
    }).catch(() => { if (!read.signal.aborted) fail(true); });
    return () => read.abort();
  }, [conn]);
  if (failed) return <p className={styles.content} role="alert">Couldn’t load datasets.</p>;
  if (!names) return <Loading className={styles.content} what="datasets" />;
  if (!names.length) return <p className={styles.content}>No active dataset for this connection.</p>;
  const label = connections.find(c => c.id === conn)?.name.toLowerCase();
  const schema = selected || names.find(n => n.toLowerCase() === label) || names[0];
  return <>
    {names.length > 1 && <div className={styles.tabs}><SelectField aria-label="Dataset" value={schema}
      onChange={event => select(event.target.value)}>
      {names.map(name => <option key={name} value={name}>{name}</option>)}
    </SelectField></div>}
    <Skills key={schema} conn={conn} schema={schema} />
  </>;
}

export function WorkspaceViews(props: Props) {
  const {conn, view, connections, onChat} = props;
  const {allows, workspace} = useExperience();
  const admin = useMe()?.permissions.includes("admin.manage_org");
  const [choice, choose] = useState("");
  if (view === "Collab") return allows("record") && allows("coworker") ? <Channels conn={conn} docked /> : null;
  if (view === "Agents" && allows("agentic-ops")) return (
    <Agents workspaceId={workspace} onChatWithAgent={onChat} />
  );
  if (view === "Schedules" && allows("schedules")) return <Schedules workspaceId={workspace} />;
  if (view === "Discover") return <Discovery key={workspace} conn={conn} connections={connections} onChat={onChat} />;
  const tabs = [...(allows("ontology") ? ["Skills"] : []), ...(allows("integrations") ? ["Connectors"] : []),
       ...(admin ? ["Industries"] : [])];
  const current = tabs.includes(choice) ? choice : tabs[0];
  return <>
    <div className={styles.tabs} role="group" aria-label={view}>
      {tabs.map(tab => <Button key={tab} variant="ghost" size="sm" aria-pressed={tab === current}
        onClick={() => choose(tab)}>{tab}</Button>)}
    </div>
    {current === "Connectors" && <Connectors />}
    {current === "Industries" && <div className={styles.content}><Industries /></div>}
    {current === "Skills" && <SkillsByDataset {...props} />}
  </>;
}
