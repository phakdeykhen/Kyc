import { Link, useLocation } from "react-router-dom";
import { Construction } from "lucide-react";
import { Empty, PageHead } from "../components/ui";
import { ADMIN_ITEMS } from "./adminNav";

/** A menu entry whose page is not built yet: says what it will hold and links to what exists today. */
export default function AdminPlannedPage() {
  const { pathname } = useLocation();
  const item = ADMIN_ITEMS.find((row) => row.to === pathname);
  if (!item) return <Empty title="Page not found" />;
  const built = item.group.items.filter((row) => row.page);
  return (
    <>
      <PageHead title={item.label} description={item.group.label} />
      <div className="p-card">
        <Empty icon={<Construction size={22} />} title="Not available yet" action={item.see && <Link className="p-btn" to={item.see.to}>{item.see.label}</Link>}>
          {item.note}
        </Empty>
        {built.length > 0 && (
          <p className="p-small p-muted" style={{ textAlign: "center" }}>
            Available in {item.group.label}: {built.map((row, index) => <span key={row.to}>{index > 0 && " · "}<Link to={row.to}>{row.label}</Link></span>)}
          </p>
        )}
      </div>
    </>
  );
}
