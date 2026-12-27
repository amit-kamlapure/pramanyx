"use client";

import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { Tooltip } from "@/components/ui/tooltip";

export function BriefingMetric({label}:{label:string}) {
  if (!/^gross margin( percentage)?$/i.test(label)) return <>{label}</>;
  return <span className="inline-flex items-center gap-1">{label}
    <Tooltip content="Gross margin is calculated once for the whole period, using the same definition as Metrics. It isn’t broken down by group.">
      <Button type="button" size="icon-xs" variant="ghost" aria-label="How gross margin is calculated">
        <Icon name="info" size={14} />
      </Button>
    </Tooltip>
  </span>;
}
