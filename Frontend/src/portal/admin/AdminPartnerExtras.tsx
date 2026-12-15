import type { PartnerDetail } from "./AdminPartnerPage";

/** Extension point for later phases: quota controls, Go Live review and billing on the partner page. */
export function AdminPartnerExtras(_: { partnerId: string; detail: PartnerDetail; onChange: () => void }) {
  void _;
  return null;
}
