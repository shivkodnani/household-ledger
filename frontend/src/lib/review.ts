import type { Transaction } from "./types";

export function needsReview(item: Transaction) {
  return item.allocation === "Needs review" || item.ocr_amount_match === 0;
}

export function statementMonth(item: Transaction) {
  return item.statement_month || item.date?.slice(0, 7) || "";
}
