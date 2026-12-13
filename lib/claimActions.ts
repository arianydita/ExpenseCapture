import { api } from "./api";
import type { Claim } from "./types";

type Removable = Pick<Claim, "id" | "purpose" | "last_rejection_comment" | "ever_submitted">;

/** Only drafts that never entered the approval chain can be deleted; anything submitted before is cancelled instead. */
export function wasSubmitted(c: Pick<Claim, "last_rejection_comment" | "ever_submitted">) {
  return !!c.ever_submitted || !!c.last_rejection_comment;
}

export function removeLabel(c: Pick<Claim, "last_rejection_comment" | "ever_submitted">) {
  return wasSubmitted(c) ? "Cancel claim" : "Delete claim";
}

export async function removeClaim(c: Removable) {
  const cancel = wasSubmitted(c);
  const msg = cancel
    ? `Cancel "${c.purpose}"?\n\nIt has already been through the approval process, so it cannot be deleted. It will be marked Cancelled and kept read-only for the audit trail.`
    : `Delete "${c.purpose}"?\n\nThe claim, its receipts and their images are removed permanently. This cannot be undone.`;
  if (!window.confirm(msg)) return null;
  return api<{ result: "deleted" | "cancelled" }>(`/claims/${c.id}`, { method: "DELETE" });
}

export async function withdrawClaim(c: Pick<Claim, "id" | "purpose">) {
  if (!window.confirm(`Withdraw "${c.purpose}" back to Draft?\n\nYour manager will no longer see it until you submit again.`)) return null;
  return api(`/claims/${c.id}/withdraw`, { method: "POST" });
}
