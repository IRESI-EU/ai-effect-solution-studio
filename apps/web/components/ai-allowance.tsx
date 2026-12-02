"use client";

import { Hourglass, Send } from "lucide-react";
import { useState } from "react";

/** The part of /design-ai/status about a person's total AI allowance. */
export type AllowanceStatus = {
  total_limit: number | null;
  used_total: number;
  remaining_total: number | null;
  request_pending: boolean;
};

export function allowanceExhausted(status: Partial<AllowanceStatus> | null | undefined) {
  return Boolean(status && status.total_limit !== null && status.total_limit !== undefined && status.remaining_total === 0);
}

/** Error text for a failed AI call; understands the structured "allowance used up" answer. */
export function aiErrorMessage(detail: unknown, fallback: string) {
  if (typeof detail === "string") return detail;
  if (detail && typeof detail === "object" && "message" in detail) return String((detail as { message: unknown }).message);
  return fallback;
}

/** Shown instead of the AI input when the allowance is used up: ask an administrator for more. */
export function AllowanceNotice({ status, onChange }: { status: AllowanceStatus; onChange: (next: Partial<AllowanceStatus>) => void }) {
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function request() {
    setBusy(true);
    setError("");
    try {
      const response = await fetch("/api/design-ai/allowance-requests", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "include",
        body: JSON.stringify({ reason }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(aiErrorMessage(data?.detail, "The request could not be sent."));
      onChange({ request_pending: true });
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The request could not be sent.");
    } finally {
      setBusy(false);
    }
  }

  if (status.request_pending) {
    return (
      <div className="allowance-notice">
        <strong><Hourglass size={16} aria-hidden="true" /> Waiting for more AI requests</strong>
        <p>You have used your {status.total_limit} AI requests. Your request for more is with an administrator; you can continue as soon as it is approved.</p>
      </div>
    );
  }
  return (
    <div className="allowance-notice">
      <strong><Hourglass size={16} aria-hidden="true" /> You have used your AI allowance</strong>
      <p>Your {status.total_limit} AI requests are used up. Ask an administrator for more; a sentence on what you are working on helps.</p>
      <textarea className="ae-input" rows={2} value={reason} maxLength={500} onChange={(event) => setReason(event.target.value)}
        placeholder="e.g. Testing the Dutch benchmark with different loading levels" aria-label="Why you need more AI requests" />
      <button type="button" className="ae-btn ae-btn--primary" onClick={request} disabled={busy}>
        <Send size={15} aria-hidden="true" /> {busy ? "Sending…" : "Request more"}
      </button>
      {error && <p className="wizard-error" role="alert">{error}</p>}
    </div>
  );
}
