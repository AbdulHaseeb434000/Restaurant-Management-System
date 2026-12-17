import { api, ApiError } from "./api";

type Confirm = (opts: { title: string; message?: string; confirmText?: string; danger?: boolean }) => Promise<boolean>;

/**
 * Seat a reservation or waitlist party. The server answers 409 with a warning when the table
 * is booked soon after or is too small; the host can then seat anyway (force).
 * Returns the server's answer, or null if the host chose not to seat.
 */
export async function seatParty<T>(path: string, tableId: number | null, confirm: Confirm): Promise<T | null> {
  try {
    return await api.post<T>(path, { table_id: tableId, force: false });
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      const ok = await confirm({ title: "Seat this party?", message: e.message, confirmText: "Seat anyway" });
      if (!ok) return null;
      return api.post<T>(path, { table_id: tableId, force: true });
    }
    throw e;
  }
}

/** "HH:MM" of a local Date, for <input type="time">. */
export function hhmm(d: Date = new Date()): string {
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}`;
}

/** Minutes from now until an ISO time (negative = already passed). */
export function minutesUntil(iso: string | null | undefined): number {
  if (!iso) return Infinity;
  return Math.round((new Date(iso).getTime() - Date.now()) / 60000);
}
