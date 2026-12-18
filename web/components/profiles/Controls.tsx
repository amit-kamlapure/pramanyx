import { Button } from "@/components/ui/button";
import { Icon, type IconName } from "@/components/ui/icon";
import s from "./ProfileEditor.module.css";


export function Action({ label, icon, onClick, disabled }: {
  label: string; icon: IconName; onClick: () => void; disabled?: boolean;
}) {
  return <Button type="button" title={label} aria-label={label} disabled={disabled}
    variant="ghost" size="icon-xs" onClick={onClick}><Icon name={icon} size={14} /></Button>;
}

export function Arrows({ label, up, down }: { label: string; up?: () => void; down?: () => void }) {
  return <span className={s.tools}>
    <Action label={`Move ${label} up`} icon="chevu" disabled={!up} onClick={() => up?.()} />
    <Action label={`Move ${label} down`} icon="chevd" disabled={!down} onClick={() => down?.()} />
  </span>;
}

export function move<T>(items: T[], from: number, to: number) {
  const next = items.slice();
  next.splice(to, 0, ...next.splice(from, 1));
  return next;
}

export function toggle(items: string[], id: string) {
  return items.includes(id) ? items.filter(item => item !== id) : [...items, id];
}
