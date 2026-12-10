"use client";

/**
 * "Set your Risk Fit", inline where the score is. Until the user confirms a
 * risk level the score is measured against a neutral baseline, so the question
 * belongs next to the number rather than on another page. Answering it is the
 * only way to dismiss it. Hidden when the preferences service is unavailable.
 * Links to #risk-fit (Today) put the cursor on the question.
 */

import { useEffect, useRef, useState } from "react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { RiskFitForm } from "@/components/copilot-preferences";
import { useCopilotPreferences } from "@/lib/queries";
import { isRiskFitConfirmed } from "@/lib/risk-fit";

export function RiskFitPrompt() {
  const prefs = useCopilotPreferences();
  const asking = Boolean(prefs.data) && !isRiskFitConfirmed(prefs.data);
  const [saved, setSaved] = useState(false);
  const cardRef = useRef<HTMLDivElement>(null);
  const statusRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => {
    if (asking && window.location.hash === "#risk-fit") {
      cardRef.current?.querySelector("select")?.focus();
    }
  }, [asking]);
  // The form the user was in is gone, so focus is nowhere: put it on what
  // replaced the form. If they have already moved on, leave them alone.
  useEffect(() => {
    if (saved && document.activeElement === document.body) {
      statusRef.current?.focus({ preventScroll: true });
    }
  }, [saved]);

  if (saved) {
    return (
      <p ref={statusRef} tabIndex={-1} role="status" className="text-sm text-muted-foreground">
        Risk Fit saved. New scores will use the level you chose.
      </p>
    );
  }
  if (!asking) return null;

  return (
    <Card
      ref={cardRef}
      id="risk-fit"
      className="border-primary/30 bg-primary/[0.04]"
      data-testid="risk-fit-prompt"
    >
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Set your Risk Fit</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-sm text-muted-foreground">
          Your score assumes a balanced risk level until you choose your own. You can change it
          any time.
        </p>
        <RiskFitForm prefs={prefs.data} onSaved={() => setSaved(true)} />
      </CardContent>
    </Card>
  );
}
