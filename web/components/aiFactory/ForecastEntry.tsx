"use client";

import { useState } from "react";

import { Button } from "@/components/ui/button";
import { FormDialog } from "@/components/ui/dialog";
import { useExperience } from "@/lib/profiles";

import { StudyForm } from "./StudyForm";

/** Coworker uses the unsent question only. Never send the conversation or its attachments. */
export function ForecastEntry({ question }: { question: string }) {
  const { allows, workspace } = useExperience();
  const [open, setOpen] = useState(false);
  if (!allows("ai-factory") || !/\b(forecast|churn|predict|likely to leave|cancel|attrition)\b/i.test(question)) return null;
  return <>
    <Button size="xs" type="button" variant="secondary" onClick={() => setOpen(true)}>Propose forecast</Button>
    <FormDialog title="Review a forecast with Coworker" open={open} onOpenChange={setOpen}
      description="Confirm your question and the decision it supports. Only the details below go to AI Factory."
      width={870}>
      <StudyForm key={workspace} kind="forecast" question={question.trim()} />
    </FormDialog>
  </>;
}
