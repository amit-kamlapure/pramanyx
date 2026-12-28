"use client";

import { DropdownMenu } from "@radix-ui/themes";
import { useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import styles from "./Access.module.css";

export function focusSection(id: string) {
  const target = document.getElementById(id);
  target?.focus({ preventScroll: true });
  target?.scrollIntoView?.({ block: "start", behavior: "instant" });
}

export function AccessJump({ invite, activity, recovery }: {
  invite: boolean; activity: boolean; recovery: boolean;
}) {
  const destination = useRef<string | null>(null);
  const sections = [
    ["access-roles", "Roles"], ["access-groups", "Groups"],
    ["access-assignments", "Role assignments"],
    ...(activity ? [["access-activity", "User activity"]] : []),
    ...(invite ? [["access-invite", "Invite a colleague"]] : []),
    ["access-people", "People"],
    ...(recovery ? [["access-recovery", "Backup and recovery"]] : []),
  ];
  return (
    <DropdownMenu.Root modal={false}>
      <DropdownMenu.Trigger>
        <Button variant="outline" size="xs">Jump to section <Icon name="chevd" size={12} /></Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content size="2" align="end" onCloseAutoFocus={event => {
        const target = destination.current;
        destination.current = null;
        if (!target) return;
        event.preventDefault();
        // Let the menu finish restoring the page before moving keyboard focus.
        requestAnimationFrame(() => focusSection(target));
      }}>
        {sections.map(([id, label]) => (
          <DropdownMenu.Item key={id} onSelect={() => { destination.current = id; }}>{label}</DropdownMenu.Item>
        ))}
      </DropdownMenu.Content>
    </DropdownMenu.Root>
  );
}

/** Role details toggle independently. Groups share a single selection and load on demand. */
export function AccessRow({ name, description, count, children, expanded, onToggle, testId }: {
  name: ReactNode; description?: ReactNode; count?: string; children: ReactNode;
  expanded?: boolean; onToggle?: () => void; testId?: string;
}) {
  const [open, setOpen] = useState(false);
  const shown = expanded ?? open;
  return (
    <div className={styles.item} data-expanded={shown}>
      <Button variant="plain" className={styles.row} aria-expanded={shown} data-testid={testId}
        onClick={onToggle ?? (() => setOpen(o => !o))}>
        <span className={styles.name}>
          {name}
          {description && <span className={styles.secondary}>{description}</span>}
        </span>
        {count && <span className={styles.count}>{count}</span>}
        <Icon name={shown ? "chevd" : "chevr"} size={14} />
      </Button>
      {shown && <div className={styles.detail}>{children}</div>}
    </div>
  );
}

// The API supplies the grants. Keep the identifier available for audits and
// show unknown permissions verbatim until the catalogue has a display label.
const permissionNames = new Map([
  ["resource.read", "View resources"],
  ["resource.write", "Create and edit resources"],
  ["resource.delete", "Delete resources"],
  ["resource.export", "Export resources"],
  ["connection.create", "Create connections"],
  ["connection.delete", "Delete connections"],
  ["analysis.run", "Run analyses"],
  ["admin.manage_profiles", "Manage profiles"],
  ["admin.manage_roles", "Assign and revoke roles"],
  ["admin.manage_org", "Manage organization settings"],
  ["admin.manage_billing", "Manage billing"],
]);

export function Permissions({ values }: { values: string[] }) {
  if (!values.length) return <span className={styles.secondary}>No permissions</span>;
  return (
    <ul className={styles.permissions}>
      {values.map(value => (
        <li key={value}>
          <span>{permissionNames.get(value) ?? value}</span>
          {permissionNames.has(value) && <code>{value}</code>}
        </li>
      ))}
    </ul>
  );
}
