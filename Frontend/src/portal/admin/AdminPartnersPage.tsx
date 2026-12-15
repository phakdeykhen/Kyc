import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { get } from "../api";
import { useAsync } from "../useAsync";
import type { Paged, Partner } from "../types";
import { Empty, ErrorAlert, Loading, PageHead, Pagination, StatusBadge } from "../components/ui";
import { dateOnly, humanize } from "../format";

export default function AdminPartnersPage() {
  const navigate = useNavigate();
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(1);
  const { data, error, loading, reload } = useAsync((signal) =>
    get<Paged<Partner>>("/api/admin/partners", { status, search: query || undefined, page, page_size: 25 }, signal), [status, query, page]);

  return (
    <>
      <PageHead title="Partners" description="Every registered partner, its status and production access." />
      <div className="p-card">
        <form className="p-filters" onSubmit={(event) => { event.preventDefault(); setQuery(search.trim()); setPage(1); }}>
          <input className="p-input" placeholder="Search company or email" value={search} onChange={(event) => setSearch(event.target.value)} aria-label="Search" />
          <select className="p-select" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1); }} aria-label="Status">
            <option value="">All statuses</option>{["PENDING", "ACTIVE", "REJECTED", "SUSPENDED"].map((value) => <option key={value} value={value}>{humanize(value)}</option>)}
          </select>
          <button className="p-btn">Search</button>
        </form>
        <ErrorAlert error={error} onRetry={reload} />
        {loading && !data ? <Loading /> : data && (data.items.length === 0 ? <Empty title="No partners found" /> : (
          <>
            <div className="p-table-wrap">
              <table className="p-table">
                <thead><tr><th>Company</th><th>Country</th><th>Type</th><th>Status</th><th>Production</th><th>Plan</th><th>Registered</th></tr></thead>
                <tbody>
                  {data.items.map((row) => (
                    <tr key={row.id} className="clickable" onClick={() => navigate(`/admin/partners/${row.id}`)}>
                      <td><strong>{row.company_name}</strong><div className="p-small p-faint">{row.company_email}</div></td>
                      <td>{row.country}</td><td>{humanize(row.business_type)}</td>
                      <td><StatusBadge status={row.status} /></td><td><StatusBadge status={row.production_status} /></td>
                      <td className="p-small">{humanize(row.plan)}</td><td className="p-small">{dateOnly(row.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={data.page} pages={data.pages} total={data.total} onPage={setPage} />
          </>
        ))}
      </div>
    </>
  );
}
