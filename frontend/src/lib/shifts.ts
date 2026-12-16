import type { CashMovementType } from "./types";

export const MOVEMENT_LABEL: Record<CashMovementType, string> = {
  pay_in: "Pay-in",
  pay_out: "Pay-out",
  drop: "Drop to safe",
  refund: "Cash refund",
};

/** Notes and coins offered on the count screen (Pakistani rupee by default). */
export const DENOMINATIONS = [5000, 1000, 500, 100, 50, 20, 10, 5, 2, 1];
