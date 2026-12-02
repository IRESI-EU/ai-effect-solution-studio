"use client";

import { FormEvent, useState } from "react";
import { hostOf, useAccountsManagedBy } from "../../lib/accounts-config";
import { KeyRound, UserRound } from "lucide-react";
import { nodeLabels, roleLabels, useAuth } from "../../components/auth-context";
import { useRouter } from "next/navigation";
import { AccessTokens } from "../../components/access-tokens";

export default function AccountPage() {
  const router = useRouter();
  const { user, logout } = useAuth();
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const accountsManagedBy = useAccountsManagedBy();

  async function changePassword(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (newPassword !== confirmPassword) {
      setError("The new passwords do not match.");
      return;
    }
    setSaving(true);
    try {
      const response = await fetch("/api/auth/change-password", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
      });
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        const detail = Array.isArray(data.detail) ? data.detail.map((item: { msg?: string }) => item.msg).filter(Boolean).join(". ") : data.detail;
        throw new Error(detail || "Password could not be changed.");
      }
      await logout();
      router.replace("/login");
      router.refresh();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Password could not be changed.");
    } finally {
      setSaving(false);
    }
  }

  if (!user) return <div className="page">Loading account…</div>;

  return <div className="page"><h1 className="page-header__title">Account and security</h1><p className="page-header__lead">Review your approved access and change your password.</p><div style={{ display: "grid", gridTemplateColumns: "minmax(280px,.75fr) minmax(340px,1fr)", gap: 20, marginTop: 24 }}><section className="card" style={{ padding: 25 }}><div className="auth-form-icon"><UserRound size={23} /></div><h2>{user.display_name}</h2><dl className="account-details"><div><dt>Email</dt><dd>{user.email}</dd></div><div><dt>Role</dt><dd>{roleLabels[user.role]}</dd></div><div><dt>Node</dt><dd>{user.node ? nodeLabels[user.node] : "Not assigned"}</dd></div><div><dt>Status</dt><dd>{user.status}</dd></div></dl></section><section className="card" style={{ padding: 25 }}><div className="auth-form-icon"><KeyRound size={23} /></div><h2>Change password</h2>{accountsManagedBy ? <div className="managed-accounts-note"><p>This is a test copy of the platform, and your account comes from <strong>{hostOf(accountsManagedBy)}</strong>. Change your password there; the new password works here from the next day.</p><a className="ae-btn ae-btn--secondary" href={`${accountsManagedBy.replace(/\/$/, "")}/account`}>Open {hostOf(accountsManagedBy)}</a></div> : <><p style={{ color: "var(--ink-600)" }}>Changing your password signs out every active session, including this one.</p><form className="auth-form" onSubmit={changePassword}><label>Current password<input required type="password" autoComplete="current-password" value={currentPassword} onChange={(event) => setCurrentPassword(event.target.value)} /></label><label>New password<input required type="password" minLength={12} autoComplete="new-password" value={newPassword} onChange={(event) => setNewPassword(event.target.value)} /><small>At least 12 characters with uppercase, lowercase and a number.</small></label><label>Confirm new password<input required type="password" minLength={12} autoComplete="new-password" value={confirmPassword} onChange={(event) => setConfirmPassword(event.target.value)} /></label>{error && <div className="auth-error" role="alert">{error}</div>}<button type="submit" disabled={saving}>{saving ? "Changing password…" : "Change password"}</button></form></>}</section></div><div style={{ marginTop: 20, maxWidth: 820 }}><AccessTokens /></div></div>;
}
