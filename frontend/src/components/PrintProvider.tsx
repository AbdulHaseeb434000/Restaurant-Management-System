"use client";

import { Printer } from "lucide-react";
import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { Modal, useToast } from "@/components/ui";
import { api, getToken } from "@/lib/api";
import type { PrintResult, ReceiptPrinterInfo } from "@/lib/types";

/**
 * Sends receipts and X/Z shift reports to the network receipt printer set up on the Devices screen.
 * With no network receipt printer the browser print page opens, as before. If the printer can't be
 * reached, a small dialog says why and offers the browser print page instead, so a receipt is never lost.
 */

interface ReceiptOptions {
  /** open the cash drawer wired to the printer (only right after taking a cash payment) */
  openDrawer?: boolean;
}

interface PrintApi {
  receipt: (orderId: number, opts?: ReceiptOptions) => Promise<void>;
  shift: (shiftId: number) => Promise<void>;
}

const PrintContext = createContext<PrintApi>({
  receipt: async (id) => void window.open(`/print/receipt/${id}`, "_blank"),
  shift: async (id) => void window.open(`/print/shift/${id}`, "_blank", "width=420,height=720"),
});

export function usePrint() {
  return useContext(PrintContext);
}

const INFO_TTL_MS = 60_000;

function browserUrl(kind: "receipt" | "shift", id: number) {
  return `/print/${kind}/${id}`;
}

function openBrowser(kind: "receipt" | "shift", id: number) {
  if (kind === "shift") window.open(browserUrl(kind, id), "_blank", "width=420,height=720");
  else window.open(browserUrl(kind, id), "_blank");
}

export function PrintProvider({ children }: { children: React.ReactNode }) {
  const toast = useToast();
  const info = useRef<{ value: ReceiptPrinterInfo; at: number } | null>(null);
  const [failed, setFailed] = useState<{ kind: "receipt" | "shift"; id: number; error: string; body: Record<string, unknown> } | null>(null);

  const loadInfo = useCallback(async () => {
    try {
      const value = await api.get<ReceiptPrinterInfo>("/printing/receipt-printer");
      info.current = { value, at: Date.now() };
    } catch {
      info.current = null;
    }
    return info.current?.value ?? null;
  }, []);

  useEffect(() => {
    if (getToken()) void loadInfo();
  }, [loadInfo]);

  const send = useCallback(
    async (kind: "receipt" | "shift", id: number, body: Record<string, unknown>) => {
      const cached = info.current && Date.now() - info.current.at < INFO_TTL_MS ? info.current.value : null;
      // Known to have no network printer: open the browser page right away, while the click still counts
      // as a user action (browsers block pop-ups opened after a slow request).
      if (cached && !cached.available) {
        openBrowser(kind, id);
        if (Date.now() - info.current!.at > 10_000) void loadInfo(); // pick up a printer added meanwhile
        return;
      }
      const path = kind === "receipt" ? `/orders/${id}/print-receipt` : `/shifts/${id}/print`;
      let result: PrintResult;
      try {
        result = await api.post<PrintResult>(path, body);
      } catch (e) {
        setFailed({ kind, id, body, error: e instanceof Error ? e.message : "Printing failed" });
        return;
      }
      if (result.printed) {
        const what = kind === "receipt" ? "Receipt" : "Shift report";
        toast(`${what} printed on ${result.device_name}${result.drawer_opened ? ", drawer opened" : ""}`);
        return;
      }
      if (result.reason === "no_printer") {
        info.current = { value: { available: false, device_id: null, name: "", paper_width: 80 }, at: Date.now() };
        const w = window.open(browserUrl(kind, id), "_blank");
        if (!w) setFailed({ kind, id, body, error: "" }); // pop-up blocked: let them open it with a click
        return;
      }
      setFailed({ kind, id, body, error: result.error || "The receipt printer did not answer" });
    },
    [loadInfo, toast],
  );

  const api_: PrintApi = {
    receipt: (orderId, opts) => send("receipt", orderId, { open_drawer: !!opts?.openDrawer }),
    shift: (shiftId) => send("shift", shiftId, {}),
  };

  return (
    <PrintContext.Provider value={api_}>
      {children}
      <Modal
        open={!!failed}
        onClose={() => setFailed(null)}
        title={failed?.error ? "Not printed" : "Print in the browser"}
        size="sm"
        footer={
          <>
            <button className="btn-secondary" onClick={() => setFailed(null)}>Close</button>
            {failed?.error && (
              <button
                className="btn-secondary"
                onClick={() => {
                  const f = failed;
                  setFailed(null);
                  void send(f.kind, f.id, f.body); // the failed job never reached the printer, so the drawer is still shut
                }}
              >
                Try again
              </button>
            )}
            <button
              className="btn-primary"
              onClick={() => {
                if (failed) openBrowser(failed.kind, failed.id);
                setFailed(null);
              }}
            >
              <Printer size={16} /> Print in browser
            </button>
          </>
        }
      >
        {failed?.error ? (
          <p className="text-sm text-slate-700">
            {failed.error}. Check that the printer is on, has paper and is on the same network, or print from the browser instead.
          </p>
        ) : (
          <p className="text-sm text-slate-700">No network receipt printer is set up, so this prints from the browser.</p>
        )}
      </Modal>
    </PrintContext.Provider>
  );
}
