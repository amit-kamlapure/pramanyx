"use client";

import { useCallback, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import { SelectField } from "@/components/ui/select";
import { MessagePreview, participantName } from "@/components/missions/ChannelMessages";
import { useChannelRead, useChannelRefresh } from "@/components/missions/channelState";
import { formatTimestamp } from "@/lib/format";
import { collabHub } from "@/lib/record";
import styles from "./Channels.module.css";

type Page = {items: {id:string;channel:string;title:string;sender:string;at:string;text:string;
  unread:boolean;followed:boolean;pos:string}[];more:boolean;limited:boolean};

export function Find({title,conn,workspace,jump,back,toggleList}:{
  title:string;conn:string;workspace:string;jump:(channel:string,id:string)=>void;back:()=>void;toggleList:ReactNode;
}) {
  const [criteria,set]=useState({query:"",sender:"",room:"",since:"",until:"",show:title==="Catch up"?"Unread":"All"});
  const [search,apply]=useState(criteria);
  const [pages,move]=useState<string[]>([]);
  const before=pages.at(-1);
  const load=useCallback((id:string,scope:string,signal:AbortSignal)=>
    collabHub<Page>(id,scope,"find",{...search,since:search.since||null,until:search.until||null,before},signal),
    [search,before]);
  const {data,error,loading,reload}=useChannelRead(load,conn);
  useChannelRefresh(reload,loading||!!error,30000);
  const current=error ? null : data;
  function run(next:typeof criteria) { set(next);apply({...next});move([]); }
  return <section className={styles.feed} aria-label={title} key={workspace}>
    <div className={styles.roomBar}>
      {toggleList}
      <Button variant="ghost" onClick={back} aria-label="Back"><Icon name="back"/></Button>
      <h2 className={styles.title}>{title}</h2>
      <Button variant="ghost" size="icon" aria-label="Refresh messages" disabled={loading} onClick={reload}><Icon name="refresh"/></Button>
    </div>
    <form className={styles.find} onSubmit={e=>{e.preventDefault();run(criteria);}}>
      <Input type="search" aria-label="Search across conversations" placeholder="Search across conversations"
        maxLength={256} value={criteria.query} onChange={e=>set({...criteria,query:e.target.value})}/>
      <SelectField aria-label="Message type" value={criteria.show} onChange={e=>run({...criteria,show:e.target.value})}>
        {["All","Unread","Following","Saved","Files","Evidence"].map(v=><option key={v}>{v}</option>)}
      </SelectField>
      <Button type="submit" variant="outline"><Icon name="search"/>Search</Button>
      <details><summary>Filter by sender, room or date</summary>
        <div>
          <Input placeholder="Sender" aria-label="Sender" value={criteria.sender} onChange={e=>set({...criteria,sender:e.target.value})}/>
          <Input placeholder="Room" aria-label="Room" value={criteria.room} onChange={e=>set({...criteria,room:e.target.value})}/>
          <label>From (UTC)<Input type="date" value={criteria.since} onChange={e=>set({...criteria,since:e.target.value})}/></label>
          <label>Through (UTC)<Input type="date" min={criteria.since} value={criteria.until} onChange={e=>set({...criteria,until:e.target.value})}/></label>
        </div>
      </details>
    </form>
    {error && <p role="alert">Couldn’t refresh conversations. <Button variant="outline" onClick={reload}>Retry</Button></p>}
    {current?.limited && <p role="status">Some conversations or older results are outside the search limit.</p>}
    {search.show==="Unread" && <p>Unread messages from unmuted rooms and threads you follow.</p>}
    <div className={styles.matches} aria-busy={loading}>
      {current?.items.map(item=><article key={item.id}>
        <div><strong>{item.title}</strong>{item.followed && <Icon name="bell" size={14}/>}
          <small>{participantName(item.sender)} · {formatTimestamp(item.at,"short")}</small></div>
        <MessagePreview text={item.text}/>
        <Button variant="link" onClick={()=>jump(item.channel,item.id)}>Open message</Button>
      </article>)}
      {!current?.items.length && !error && <p role="status">{loading?"Checking conversations…":
        search.show==="Unread"&&!search.query&&!current?.limited?"You’re caught up.":"No matching messages."}</p>}
      <div>
        {pages.length>0 && <Button variant="outline" onClick={()=>move(pages.slice(0,-1))}>Newer</Button>}
        {current?.more && <Button variant="outline" onClick={()=>move([...pages,current.items.at(-1)!.pos])}>Older</Button>}
      </div>
    </div>
  </section>;
}
