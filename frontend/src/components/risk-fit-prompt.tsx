"use client";

/**
 * "Set your Risk Fit", inline where the score is. Until the user confirms a
 * risk level the score is measured against a neutral baseline, so the question
 * belongs next to the number rather than on another page. Answering it is the
 * only way to dismiss it. Hidden when the preferences service is unavailable.
 */

import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { RiskFitForm } from "@/components/copilot-preferences";
import { useCopilotPreferences } from "@/lib/queries";
import { isRiskFitConfirmed } from "@/lib/risk-fit";

export function RiskFitPrompt() {
  const prefs = useCopilotPreferences();
  const confirmed = isRiskFitConfirmed(prefs.data);
  const unanswered = Boolean(prefs.data) && !prefs.isError && !confirmed;
  // Saving flips `confirmed` before the form's own success handler runs, so
  // the form must stay mounted until it reports back.
  const [asked, setAsked] = useState(false);
  const [saved, setSaved] = useState(false);
  const statusRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (unanswered) setAsked(true);
  }, [unanswered]);
  // The form the user was in is gone; keep keyboard focus on what replaced it.
  useEffect(() => {
    if (saved) statusRef.current?.focus();
  }, [saved]);

  if (saved) {
    return (
      <p ref={statusRef} tabIndex={-1} role="status" className="text-sm text-muted-foreground">
        Risk Fit saved. Your score will refresh to use the level you chose.
      </p>
    );
  }
  if (!unanswered && !asked) return null;

  return (
    <Card className="border-primary/30 bg-primary/[0.04]" data-testid="risk-fit-prompt">
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Set your Risk Fit</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-sm text-muted-foreground">
          This score assumes a balanced risk level until you choose your own. You can change it
          any time.
        </p>
        <RiskFitForm prefs={prefs.data} onSaved={() => setSaved(true)} />
      </CardContent>
    </Card>
  );
}
