"use client";

import { useEffect, useState } from "react";

/**
 * On a copy of the platform (e.g. staging) whose accounts are synced from the main
 * platform, the API reports the main platform's address. Sign-up and password changes
 * then happen there. Returns null on the main platform (or while loading).
 */
export function useAccountsManagedBy(): string | null {
  const [managedBy, setManagedBy] = useState<string | null>(null);
  useEffect(() => {
    fetch("/api/auth/config")
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => setManagedBy(data?.accounts_managed_by || null))
      .catch(() => setManagedBy(null));
  }, []);
  return managedBy;
}

export function hostOf(url: string) {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}
