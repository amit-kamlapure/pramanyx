import { Icon } from "@/components/ui/icon";
import { Input } from "@/components/ui/input";
import styles from "./Workspace.module.css";

export function ListSearch({ label, placeholder, value, onChange }: {
  label: string; placeholder: string; value: string; onChange: (value: string) => void;
}) {
  return (
    <Input className={styles.search} aria-label={label} type="search" placeholder={placeholder}
      leading={<Icon name="search" size={14} />} value={value} onChange={e => onChange(e.target.value)}
      onKeyDown={e => { if (e.key === "Escape" && value) { e.stopPropagation(); onChange(""); } }} />
  );
}
