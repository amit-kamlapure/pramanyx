"use client";

/**
 * Settings ▸ Appearance, redone to `pramanyx-v2/CLARITY.md`: two related sections — the theme (dark or light)
 * and the look (accent, grey, corners, scaling, `LookPanel`). It used to sit inline in `app/page.tsx` as a pair of
 * hand-styled buttons; the screen still owns the theme, so it hands the chosen one and its setter in, and choosing
 * calls that setter exactly as before (it writes the stored preference — `lib/themeSwitch.ts`).
 */
import { Card } from "@/components/clarity/kit";
import { LookPanel } from "@/components/LookPanel";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";

import { radioKeys } from "./radioKeys";
import styles from "./Settings.module.css";
import { Stack } from "./parts";

export type ThemeChoice = "dark" | "light";


const MODES: Array<{ id: ThemeChoice; icon: "moon" | "sun"; label: string; desc: string }> = [
  { id: "dark", icon: "moon", label: "Dark", desc: "Dark backgrounds, light text" },
  { id: "light", icon: "sun", label: "Light", desc: "White backgrounds, dark text" },
];

export function AppearancePanel({ theme, setTheme }: { theme: ThemeChoice; setTheme: (t: ThemeChoice) => void }) {
  return (
    <Stack testId="appearance-panel">
      <Card label="Theme">
        <div role="radiogroup" onKeyDown={radioKeys} aria-label="Theme" className={styles.theme}>
          {MODES.map(m => {
            const on = theme === m.id;
            return (
              <Button key={m.id} variant={on ? "secondary" : "outline"} role="radio" aria-checked={on} tabIndex={on ? 0 : -1}
                title={m.desc} onClick={() => setTheme(m.id)}>
                <Icon name={m.icon} size={14} />{m.label}
                {on && <Icon name="check" size={13} />}
              </Button>
            );
          })}
        </div>
      </Card>
      <LookPanel />
    </Stack>
  );
}
