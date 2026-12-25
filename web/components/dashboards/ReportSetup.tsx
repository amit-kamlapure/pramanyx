"use client";

import { useState } from "react";
import { useReport, type ReportProps } from "./ReportContent";
import { reportConfig } from "@/lib/reportElement";
import { MAX_LABEL } from "@/lib/dashboards/catalog";
import { FormDialog } from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Library } from "@/components/elements/Library";

export function ReportSetup(props: ReportProps & { set: (p: Record<string, unknown>, note: string) => void }) {
  const { ready, workspace, recipe } = useReport(props);
  const [open, toggle] = useState(false);
  const { connectionId, schema, label, set } = props;
  return <div className="grid min-w-0 gap-2">
    <Button size="sm" disabled={!ready || !workspace} onClick={() => toggle(true)}>
      {recipe ? "Edit report" : "Configure report"}
    </Button>
    <FormDialog title="Report" open={open} onOpenChange={toggle} width={720}
      description="Written text goes into the app. Each reader needs access to the data behind a chart or table.">
      {open && <div className="grid min-w-0 gap-3">
        <Library scope={{ connection: connectionId, schema, workspace }} busy={false}
          editing={recipe ? { recipe, name: label } : undefined}
          save={({name, recipe}) => {
            set({ report: reportConfig.parse(recipe), label: name.trim().slice(0, MAX_LABEL) }, "Configured report");
            toggle(false);
          }} />
      </div>}
    </FormDialog>
  </div>;
}
