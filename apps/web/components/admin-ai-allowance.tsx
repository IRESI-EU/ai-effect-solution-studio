"use client";

import { Check, Sparkles, X } from "lucide-react";
import { useEffect, useState } from "react";

type AllowanceRequest = {
  id: string;
  user_name: string | null;
  user_email: string | null;
  reason: string;
  status: "pending" | "approved" | "declined";
  amount: number;
  created_at: string;
  total_limit: number | null;
  used_total: number;
};

/** Admin: requests for more AI, approved with an amount or declined. */
export function AiAllowanceRequests() {
  const [requests, setRequests] = useState<AllowanceRequest[]>([]);
  const [defaultTopUp, setDefaultTopUp] = useState(100);
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [loaded, setLoaded] = useState(false);

  async function load() {
    const response = await fetch("/api/admin/ai-allowance-requests?status=pending", { cache: "no-store" });
    if (!response.ok) return;
    const data = await response.json();
    setRequests(data.requests || []);
    setDefaultTopUp(data.default_top_up || 100);
    setLoaded(true);
  }

  useEffect(() => {
    void load();
  }, []);

  async function decide(request: AllowanceRequest, action: "approve" | "decline") {
    setBusyId(request.id);
    setError("");
    try {
      const amount = Number(amounts[request.id] || defaultTopUp);
      if (action === "approve" && (!Number.isInteger(amount) || amount < 1)) throw new Error("Enter a whole number of requests to add.");
      const response = await fetch(`/api/admin/ai-allowance-requests/${request.id}/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: action === "approve" ? JSON.stringify({ amount }) : undefined,
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "The decision could not be saved.");
      setRequests((current) => current.filter((item) => item.id !== request.id));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The decision could not be saved.");
    } finally {
      setBusyId(null);
    }
  }

  if (!loaded) return null;

  return (
    <section className="card admin-allowance" aria-label="Requests for more AI">
      <div className="admin-allowance__head">
        <h2 className="section__title"><Sparkles size={18} aria-hidden="true" /> Requests for more AI</h2>
        <p>
          People who used up their AI allowance can ask for more. Approving adds requests to their allowance straight away.
          {requests.length === 0 && " There are no open requests."}
        </p>
      </div>
      {requests.length > 0 && (
        <ul className="admin-allowance__list">
          {requests.map((request) => (
            <li key={request.id}>
              <div className="admin-allowance__who">
                <strong>{request.user_name || request.user_email}</strong>
                <span>{request.user_email} · used {request.used_total} of {request.total_limit ?? "unlimited"} · asked {new Date(request.created_at).toLocaleDateString()}</span>
                <p>{request.reason ? `“${request.reason}”` : "No reason given."}</p>
              </div>
              <div className="admin-allowance__actions">
                <label>
                  <span>Add</span>
                  <input className="ae-input" type="number" min={1} max={10000} value={amounts[request.id] ?? String(defaultTopUp)}
                    onChange={(event) => setAmounts((current) => ({ ...current, [request.id]: event.target.value }))} aria-label="Requests to add" />
                </label>
                <button type="button" className="ae-btn ae-btn--primary" disabled={busyId === request.id} onClick={() => decide(request, "approve")}>
                  <Check size={15} aria-hidden="true" /> Approve
                </button>
                <button type="button" className="ae-btn ae-btn--secondary" disabled={busyId === request.id} onClick={() => decide(request, "decline")}>
                  <X size={15} aria-hidden="true" /> Decline
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {error && <p className="wizard-error" role="alert">{error}</p>}
    </section>
  );
}
