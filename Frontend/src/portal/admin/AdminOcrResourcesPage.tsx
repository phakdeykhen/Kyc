import { useEffect, useMemo, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { Download, FileImage, RefreshCw, ScanText, Trash2, Upload } from "lucide-react";
import { del, get, patch, post, upload } from "../api";
import { useAsync } from "../useAsync";
import { Alert, Empty, ErrorAlert, Field, Loading, Modal, PageHead, Spinner, StatTile } from "../components/ui";
import { dateTime, number } from "../format";

const BASE = "/api/admin/console/ocr-resources";
const API_BASE = (import.meta.env.VITE_KYC_API_BASE as string | undefined) ?? "";
const KINDS: Record<string, string> = { ID_CARD: "ID card", PASSPORT: "Passport", DOCUMENT: "Printed document", OTHER: "Other" };

type Box = [number, number, number, number];
interface Line { index?: number; box: Box; text: string; score: number | null; label: string | null }
interface Summary {
  id: string; title: string; kind: string; width: number; height: number; lines: number; labelled: number; engine: string;
  created_at: string; updated_at: string | null; created_by: string | null;
}
interface Detail extends Summary { line_items: Line[] }
interface ListResult { items: Summary[]; total: number; summary: { label: string; value: number }[] }

const errorText = (caught: unknown) => (caught as Error).message || "That did not work. Try again.";

/** Superadmin OCR resource library: original photos, the text lines found on them and their checked text. */
export default function AdminOcrResources() {
  const [kind, setKind] = useState("");
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const list = useAsync((signal) => get<ListResult>(BASE, { kind: kind || undefined, q: query || undefined }, signal), [kind, query]);

  if (open) return <ResourceView id={open} onClose={() => { setOpen(null); list.reload(); }} />;
  return (
    <div className="p-stack" style={{ gap: 16 }}>
      <PageHead title="OCR resources"
        description="Keep original photos with the text lines the system finds on them. Check each line's text, then export the checked lines to test or train OCR."
        actions={<>
          <a className="p-btn" href={`${API_BASE}${BASE}/export${kind ? `?kind=${kind}` : ""}`} download><Download size={14} /> Export checked lines</a>
          <button className="p-btn primary" onClick={() => setAdding(true)}><Upload size={14} /> Add photo</button>
        </>} />
      <Alert tone="warning" title="Photos of real documents are personal data">
        Use your own documents, test cards or photos you have permission to keep. Photos are stored encrypted, without camera metadata, and are never linked to a verification.
      </Alert>
      {list.data && <div className="p-grid p-grid-4">{list.data.summary.map((tile) => <StatTile key={tile.label} label={tile.label} value={number(tile.value)} />)}</div>}
      <div className="p-row">
        <input className="p-input" style={{ maxWidth: 260 }} placeholder="Search titles" value={query} onChange={(event) => setQuery(event.target.value)} aria-label="Search titles" />
        <select className="p-input" style={{ width: 200 }} value={kind} onChange={(event) => setKind(event.target.value)} aria-label="Kind">
          <option value="">All kinds</option>
          {Object.entries(KINDS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </div>
      {list.error && <ErrorAlert error={list.error} onRetry={list.reload} />}
      {!list.data && !list.error && <Loading />}
      {list.data && (list.data.items.length === 0 ? (
        <Empty title="No photos yet" icon={<FileImage size={32} />}
               action={<button className="p-btn primary" onClick={() => setAdding(true)}><Upload size={14} /> Add photo</button>}>
          Add a photo of an ID card or a printed page. The system marks every text line it finds and reads it.
        </Empty>
      ) : (
        <div className="p-ocr-grid">
          {list.data.items.map((item) => (
            <button key={item.id} className="p-card p-ocr-card" onClick={() => setOpen(item.id)}>
              <img src={`${API_BASE}${BASE}/${item.id}/image`} alt="" loading="lazy" />
              <span className="p-ocr-card-body">
                <strong>{item.title}</strong>
                <span className="p-small p-muted">{KINDS[item.kind] ?? item.kind} · {item.lines} lines · {item.labelled} checked</span>
                <span className="p-small p-muted">{dateTime(item.created_at)}{item.created_by ? ` · ${item.created_by}` : ""}</span>
              </span>
            </button>
          ))}
        </div>
      ))}
      {adding && <AddPhoto onClose={() => setAdding(false)} onAdded={(id) => { setAdding(false); setOpen(id); }} />}
    </div>
  );
}

function AddPhoto({ onClose, onAdded }: { onClose: () => void; onAdded: (id: string) => void }) {
  const [file, setFile] = useState<File | null>(null);
  const [title, setTitle] = useState("");
  const [kind, setKind] = useState("ID_CARD");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const send = async () => {
    if (!file) return;
    setBusy(true);
    setError("");
    const form = new FormData();
    form.append("file", file);
    form.append("title", title.trim() || file.name);
    form.append("kind", kind);
    try {
      const created = await upload<Detail>(BASE, form);
      onAdded(created.id);
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Modal title="Add photo" onClose={onClose}
      footer={<><button className="p-btn" onClick={onClose}>Cancel</button>
        <button className="p-btn primary" disabled={!file || busy} onClick={send}>{busy ? <><Spinner /> Finding text lines…</> : "Add and find text"}</button></>}>
      <ErrorAlert error={error} />
      <div className="p-stack" style={{ gap: 12 }}>
        <Field label="Photo" hint="JPEG, PNG or WebP, up to 15 MB. The original is kept.">
          <input className="p-input" type="file" accept="image/jpeg,image/png,image/webp" onChange={(event) => setFile(event.target.files?.[0] ?? null)} />
        </Field>
        <Field label="Title" optional>
          <input className="p-input" value={title} maxLength={160} onChange={(event) => setTitle(event.target.value)} placeholder={file?.name ?? "Khmer ID card, front"} />
        </Field>
        <Field label="Kind">
          <select className="p-input" value={kind} onChange={(event) => setKind(event.target.value)}>
            {Object.entries(KINDS).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </Field>
      </div>
    </Modal>
  );
}

function ResourceView({ id, onClose }: { id: string; onClose: () => void }) {
  const resource = useAsync((signal) => get<Detail>(`${BASE}/${id}`, undefined, signal), [id]);
  const [lines, setLines] = useState<Line[]>([]);
  const [selected, setSelected] = useState<number | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [drawing, setDrawing] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);

  useEffect(() => {
    if (resource.data) {
      setLines(resource.data.line_items.map(({ box, text, score, label }) => ({ box, text, score, label })));
      setDirty(false);
    }
  }, [resource.data]);

  if (resource.error) return <ErrorAlert error={resource.error} onRetry={resource.reload} />;
  if (!resource.data) return <Loading />;
  const data = resource.data;

  const change = (index: number, update: Partial<Line>) => {
    setLines((current) => current.map((line, at) => at === index ? { ...line, ...update } : line));
    setDirty(true);
  };
  const remove = (index: number) => {
    setLines((current) => current.filter((_, at) => at !== index));
    setSelected(null);
    setDirty(true);
  };
  const run = async (label: string, action: () => Promise<Detail | unknown>) => {
    setBusy(label);
    setError("");
    try {
      const result = await action();
      if (result && typeof result === "object" && "line_items" in result) {
        const detail = result as Detail;
        setLines(detail.line_items.map(({ box, text, score, label: checked }) => ({ box, text, score, label: checked })));
        setDirty(false);
      }
    } catch (caught) {
      setError(errorText(caught));
    } finally {
      setBusy("");
    }
  };
  const save = () => run("save", () => patch<Detail>(`${BASE}/${id}`, { lines }));
  const readAgain = (index?: number) => run(index === undefined ? "read" : `read-${index}`, async () => {
    if (dirty) await patch<Detail>(`${BASE}/${id}`, { lines });
    return post<Detail>(`${BASE}/${id}/read-again${index === undefined ? "" : `?index=${index}`}`);
  });
  const checked = lines.filter((line) => line.label).length;

  return (
    <div className="p-stack" style={{ gap: 16 }}>
      <PageHead title={data.title}
        description={<>{KINDS[data.kind] ?? data.kind} · {data.width}×{data.height} px · {lines.length} lines · {checked} checked · {data.engine}</>}
        actions={<>
          <button className="p-btn" onClick={onClose}>Back to list</button>
          <button className="p-btn" disabled={!!busy} onClick={() => readAgain()}><RefreshCw size={14} /> Find lines again</button>
          <button className="p-btn danger" disabled={!!busy} onClick={() => setConfirmDelete(true)}><Trash2 size={14} /> Delete</button>
          <button className="p-btn primary" disabled={!dirty || !!busy} onClick={save}>{busy === "save" ? "Saving…" : "Save changes"}</button>
        </>} />
      <ErrorAlert error={error} />
      {busy === "read" && <Alert tone="info" title="Finding text lines…">This takes a few seconds.</Alert>}
      <div className="p-ocr-layout">
        <div className="p-card p-card-pad p-ocr-stage-card">
          <div className="p-row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
            <strong className="p-small">Original photo with the lines found</strong>
            <button className={`p-btn small${drawing ? " primary" : ""}`} onClick={() => setDrawing(!drawing)}>
              <ScanText size={14} /> {drawing ? "Drag on the photo…" : "Draw a missing line"}
            </button>
          </div>
          <PhotoWithBoxes id={id} width={data.width} height={data.height} lines={lines} selected={selected} drawing={drawing}
            onSelect={setSelected}
            onDrawn={(box) => {
              setLines((current) => [...current, { box, text: "", score: null, label: null }]);
              setSelected(lines.length);
              setDrawing(false);
              setDirty(true);
            }} />
        </div>
        <div className="p-card p-card-pad p-ocr-lines">
          {lines.length === 0 && <p className="p-small p-muted">No text lines. Draw one on the photo, or find lines again.</p>}
          {lines.map((line, index) => (
            <div key={`${line.box.join(",")}-${index}`} className={`p-ocr-line${selected === index ? " selected" : ""}`}
                 onMouseEnter={() => setSelected(index)}>
              <div className="p-ocr-line-head">
                <span className="p-small p-muted">#{index + 1}{line.score !== null ? ` · read ${Math.round(line.score * 100)}%` : ""}</span>
                <span className="p-row" style={{ gap: 4 }}>
                  <button className="p-btn small" disabled={!!busy || dirty} title={dirty ? "Save first" : "Read this line again"}
                          onClick={() => readAgain(index)}>{busy === `read-${index}` ? <Spinner /> : <RefreshCw size={12} />}</button>
                  <button className="p-btn small" onClick={() => remove(index)} title="Not a text line: remove"><Trash2 size={12} /></button>
                </span>
              </div>
              {!dirty && <img className="p-ocr-crop" src={`${API_BASE}${BASE}/${id}/lines/${index}/image`} alt={`Line ${index + 1}`} loading="lazy" />}
              <div className="p-small p-muted">System read: <span lang="km" className="p-ocr-text">{line.text || "—"}</span></div>
              <input className="p-input" lang="km" value={line.label ?? ""} placeholder="Correct text (leave empty if not checked)"
                     onChange={(event) => change(index, { label: event.target.value || null })} />
              {!line.label && line.text && <button className="p-btn small" onClick={() => change(index, { label: line.text })}>System text is correct</button>}
            </div>
          ))}
        </div>
      </div>
      {confirmDelete && (
        <Modal title="Delete this photo?" onClose={() => setConfirmDelete(false)}
          footer={<><button className="p-btn" onClick={() => setConfirmDelete(false)}>Cancel</button>
            <button className="p-btn danger" onClick={() => run("delete", async () => { await del(`${BASE}/${id}`); onClose(); })}>Delete photo and lines</button></>}>
          The original photo and its {lines.length} lines are deleted. Exports already downloaded are not affected.
        </Modal>
      )}
    </div>
  );
}

function PhotoWithBoxes({ id, width, height, lines, selected, drawing, onSelect, onDrawn }: {
  id: string; width: number; height: number; lines: Line[]; selected: number | null; drawing: boolean;
  onSelect: (index: number | null) => void; onDrawn: (box: Box) => void;
}) {
  const svg = useRef<SVGSVGElement | null>(null);
  const [start, setStart] = useState<[number, number] | null>(null);
  const [end, setEnd] = useState<[number, number] | null>(null);
  const stroke = useMemo(() => Math.max(2, Math.round(Math.max(width, height) / 400)), [width, height]);
  const point = (event: ReactPointerEvent): [number, number] => {
    const rect = svg.current!.getBoundingClientRect();
    return [Math.round((event.clientX - rect.left) / rect.width * width), Math.round((event.clientY - rect.top) / rect.height * height)];
  };
  return (
    <svg ref={svg} viewBox={`0 0 ${width} ${height}`} className={`p-ocr-stage${drawing ? " drawing" : ""}`} role="img"
         aria-label={`Photo with ${lines.length} text lines marked`}
         onPointerDown={(event) => { if (drawing) { setStart(point(event)); setEnd(point(event)); (event.target as Element).setPointerCapture?.(event.pointerId); } }}
         onPointerMove={(event) => { if (drawing && start) setEnd(point(event)); }}
         onPointerUp={() => {
           if (drawing && start && end) {
             const box: Box = [Math.min(start[0], end[0]), Math.min(start[1], end[1]), Math.max(start[0], end[0]), Math.max(start[1], end[1])];
             if (box[2] - box[0] >= 4 && box[3] - box[1] >= 4) onDrawn(box);
           }
           setStart(null);
           setEnd(null);
         }}>
      <image href={`${API_BASE}${BASE}/${id}/image`} width={width} height={height} />
      {lines.map((line, index) => {
        const [x0, y0, x1, y1] = line.box;
        return (
          <rect key={index} x={x0} y={y0} width={x1 - x0} height={y1 - y0} onMouseEnter={() => onSelect(index)}
                className={`p-ocr-box${line.label ? " checked" : ""}${selected === index ? " selected" : ""}`}
                strokeWidth={stroke} strokeDasharray={`${stroke * 4} ${stroke * 3}`} />
        );
      })}
      {start && end && <rect x={Math.min(start[0], end[0])} y={Math.min(start[1], end[1])} width={Math.abs(end[0] - start[0])}
                             height={Math.abs(end[1] - start[1])} className="p-ocr-box drawing" strokeWidth={stroke} />}
    </svg>
  );
}
