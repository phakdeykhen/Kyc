import { Link, useOutletContext } from "react-router-dom";
import { get, post } from "../api";
import { useAsync } from "../useAsync";
import { Empty, ErrorAlert, Loading, PageHead } from "../components/ui";
import { dateTime } from "../format";

interface Inbox { unread: number; items: { id: string; kind: string; message: string; partner_id: string | null; created_at: string; read_at: string | null }[] }

export default function AdminNotificationsPage() {
  const { reloadInbox } = useOutletContext<{ reloadInbox: () => void }>();
  const { data, error, loading, reload } = useAsync((signal) => get<Inbox>("/api/admin/notifications", { limit: 100 }, signal), []);
  const read = async (id: string) => { await post(`/api/admin/notifications/${id}/read`); await reload(); reloadInbox(); };
  return (
    <>
      <PageHead title="Notifications" description={data ? `${data.unread} unread` : undefined} />
      <ErrorAlert error={error} onRetry={reload} />
      <div className="p-card">
        {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No notifications" /> : (
          <ul className="p-timeline">
            {data.items.map((item) => (
              <li key={item.id} style={{ opacity: item.read_at ? 0.6 : 1 }}>
                <div style={{ flex: 1 }}>
                  <div>{item.message}</div>
                  <div className="p-small p-faint">{dateTime(item.created_at)} · {item.kind.replace(/_/g, " ").toLowerCase()}</div>
                </div>
                {item.partner_id && <Link className="p-btn small" to={`/admin/partners/${item.partner_id}`}>Open</Link>}
                {!item.read_at && <button className="p-btn small ghost" onClick={() => read(item.id)}>Mark read</button>}
              </li>
            ))}
          </ul>
        ))}
      </div>
    </>
  );
}
