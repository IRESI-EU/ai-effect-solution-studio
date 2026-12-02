"use client";

import { Check, Copy, KeySquare, Trash2 } from "lucide-react";
import { FormEvent, useEffect, useState } from "react";

type Token = { id: string; name: string; prefix: string; created_at: string; expires_at: string; last_used_at: string | null };

function day(value: string | null) {
  if (!value) return "never";
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat("en-IE", { day: "2-digit", month: "short", year: "numeric" }).format(date);
}

/** Account page: personal access tokens for scripts that use the run API. */
export function AccessTokens() {
  const [tokens, setTokens] = useState<Token[]>([]);
  const [maxDays, setMaxDays] = useState(365);
  const [available, setAvailable] = useState(true);
  const [name, setName] = useState("");
  const [days, setDays] = useState("90");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [created, setCreated] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);

  async function load() {
    const res = await fetch("/api/auth/tokens", { cache: "no-store", credentials: "include" });
    if (res.status === 404) return setAvailable(false);
    if (!res.ok) return;
    const data = await res.json();
    setTokens(data.tokens || []);
    setMaxDays(data.max_days || 365);
  }

  useEffect(() => { void load(); }, []);

  async function create(event: FormEvent) {
    event.preventDefault();
    setError("");
    setBusy(true);
    try {
      const res = await fetch("/api/auth/tokens", {
        method: "POST", headers: { "Content-Type": "application/json" }, credentials: "include",
        body: JSON.stringify({ name: name.trim(), expires_in_days: Number(days) }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "The token could not be created.");
      setCreated(data.token);
      setCopied(false);
      setName("");
      await load();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "The token could not be created.");
    } finally {
      setBusy(false);
    }
  }

  async function revoke(token: Token) {
    if (!window.confirm(`Revoke "${token.name}"? Scripts using it stop working straight away.`)) return;
    const res = await fetch(`/api/auth/tokens/${token.id}`, { method: "DELETE", credentials: "include" });
    if (res.ok || res.status === 404) setTokens((current) => current.filter((item) => item.id !== token.id));
  }

  async function copy() {
    if (!created) return;
    try {
      await navigator.clipboard.writeText(created);
      setCopied(true);
    } catch {
      setCopied(false);
    }
  }

  if (!available) return null;

  return (
    <section className="card access-tokens" style={{ padding: 25 }} aria-label="Access tokens">
      <div className="auth-form-icon"><KeySquare size={23} /></div>
      <h2>Access tokens</h2>
      <p style={{ color: "var(--ink-600)" }}>
        Let your own scripts run your solutions and fetch the results. A token can only use the run API: it cannot change your account,
        publish services or use administration. See the <a href="https://github.com/IRESI-EU/ai-effect-solution-studio/blob/main/docs/RUN_API.md" target="_blank" rel="noreferrer">run API guide</a>.
      </p>

      {created && (
        <div className="access-tokens__created" role="status">
          <strong>Copy your new token now. It will not be shown again.</strong>
          <div className="access-tokens__value">
            <code className="ae-mono">{created}</code>
            <button type="button" className="ae-btn ae-btn--secondary ae-btn--sm" onClick={copy}>
              {copied ? <Check size={14} aria-hidden="true" /> : <Copy size={14} aria-hidden="true" />} {copied ? "Copied" : "Copy"}
            </button>
          </div>
          <button type="button" className="ae-btn ae-btn--ghost ae-btn--sm" onClick={() => setCreated(null)}>I have saved it</button>
        </div>
      )}

      {tokens.length > 0 && (
        <ul className="access-tokens__list">
          {tokens.map((token) => (
            <li key={token.id}>
              <div>
                <strong>{token.name}</strong> <code className="ae-mono muted">{token.prefix}…</code>
                <div className="muted">Expires {day(token.expires_at)} · last used {day(token.last_used_at)}</div>
              </div>
              <button type="button" className="ae-btn ae-btn--ghost ae-btn--sm" onClick={() => revoke(token)} aria-label={`Revoke ${token.name}`}>
                <Trash2 size={14} aria-hidden="true" /> Revoke
              </button>
            </li>
          ))}
        </ul>
      )}

      <form className="auth-form access-tokens__form" onSubmit={create}>
        <label>Name<input required maxLength={100} value={name} onChange={(event) => setName(event.target.value)} placeholder="e.g. Benchmark notebook" /></label>
        <label>Expires after
          <select value={days} onChange={(event) => setDays(event.target.value)}>
            {[7, 30, 90, 180, 365].filter((value) => value <= maxDays).map((value) => <option key={value} value={value}>{value} days</option>)}
          </select>
        </label>
        {error && <div className="auth-error" role="alert">{error}</div>}
        <button type="submit" disabled={busy || !name.trim()}>{busy ? "Creating…" : "Create token"}</button>
      </form>
    </section>
  );
}
