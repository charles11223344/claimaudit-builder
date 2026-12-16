import type { AuditResponse } from "../types";

const HISTORY_STORAGE_KEY = "claimaudit_history_v1";
const MAX_HISTORY_ITEMS = 10;

export interface SavedAuditRecord {
  savedAt: string;
  audit: AuditResponse;
}

export function loadAuditHistory(): SavedAuditRecord[] {
  try {
    const raw = window.localStorage.getItem(HISTORY_STORAGE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as unknown;
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter(
        (item): item is SavedAuditRecord =>
          Boolean(item) &&
          typeof item === "object" &&
          typeof (item as SavedAuditRecord).savedAt === "string" &&
          Boolean((item as SavedAuditRecord).audit?.audit_id) &&
          typeof (item as SavedAuditRecord).audit?.document_title === "string"
      )
      .slice(0, MAX_HISTORY_ITEMS);
  } catch {
    return [];
  }
}

export function saveAuditToHistory(audit: AuditResponse): SavedAuditRecord[] {
  const sanitized: AuditResponse = {
    ...audit,
    model_used: null, // never persist raw backend model names locally
    inference: null,
  };
  const existing = loadAuditHistory().filter(
    (item) => item.audit.audit_id !== audit.audit_id
  );
  const next: SavedAuditRecord[] = [
    { savedAt: new Date().toISOString(), audit: sanitized },
    ...existing,
  ].slice(0, MAX_HISTORY_ITEMS);

  try {
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // Drop oldest entries if browser storage quota is tight
    try {
      window.localStorage.setItem(
        HISTORY_STORAGE_KEY,
        JSON.stringify(next.slice(0, 4))
      );
    } catch {
      // ignore private browsing quota limits
    }
  }
  return next;
}

export function removeAuditFromHistory(auditId: string): SavedAuditRecord[] {
  const next = loadAuditHistory().filter((item) => item.audit.audit_id !== auditId);
  try {
    window.localStorage.setItem(HISTORY_STORAGE_KEY, JSON.stringify(next));
  } catch {
    // ignore
  }
  return next;
}

export function clearAuditHistory(): void {
  try {
    window.localStorage.removeItem(HISTORY_STORAGE_KEY);
  } catch {
    // ignore
  }
}

export function formatRelativeTime(isoDate: string): string {
  const diffMs = Date.now() - new Date(isoDate).getTime();
  if (!Number.isFinite(diffMs) || diffMs < 0) return "just now";
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "just now";
  if (mins < 60) return `${mins}m ago`;
  const hrs = Math.floor(mins / 60);
  if (hrs < 24) return `${hrs}h ago`;
  const days = Math.floor(hrs / 24);
  if (days < 7) return `${days}d ago`;
  return new Date(isoDate).toLocaleDateString();
}
