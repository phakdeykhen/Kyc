import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Check, ChevronDown, Search } from "lucide-react";

export interface SelectOption {
  value: string;
  label: string;
  icon?: ReactNode;
  /** Extra words the search box matches, such as a country code. */
  keywords?: string;
}

interface Props {
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  searchable?: boolean;
  searchPlaceholder?: string;
  placeholder?: string;
  invalid?: boolean;
  required?: boolean;
  id?: string;
  "aria-label"?: string;
}

/** A listbox dropdown in the portal style: keyboard navigable, optional search, icons per option. */
export function Select({ value, onChange, options, searchable, searchPlaceholder = "Search", placeholder = "Select", invalid, required, id, ...rest }: Props) {
  const listId = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const list = useRef<HTMLUListElement>(null);
  const typed = useRef({ text: "", at: 0 });

  const shown = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return options;
    return options.filter((option) => `${option.label} ${option.keywords ?? ""} ${option.value}`.toLowerCase().includes(needle));
  }, [options, query]);
  const selected = options.find((option) => option.value === value);

  useEffect(() => {
    if (!open) return;
    const close = (event: MouseEvent) => { if (!root.current?.contains(event.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  useEffect(() => {
    if (open) list.current?.querySelector<HTMLElement>(`[data-index="${active}"]`)?.scrollIntoView({ block: "nearest" });
  }, [active, open]);

  const show = () => {
    setQuery("");
    setActive(Math.max(0, options.findIndex((option) => option.value === value)));
    setOpen(true);
    if (searchable) requestAnimationFrame(() => search.current?.focus());
  };
  const choose = (option: SelectOption | undefined) => {
    if (!option) return;
    onChange(option.value);
    setOpen(false);
    trigger.current?.focus();
  };

  const keys = (event: KeyboardEvent) => {
    if (!open) {
      if (["ArrowDown", "ArrowUp", "Enter", " "].includes(event.key)) { event.preventDefault(); show(); return; }
      if (!searchable && event.key.length === 1) {  // type-ahead on the closed button
        const now = Date.now();
        typed.current = { text: (now - typed.current.at < 700 ? typed.current.text : "") + event.key.toLowerCase(), at: now };
        const match = options.find((option) => option.label.toLowerCase().startsWith(typed.current.text));
        if (match) onChange(match.value);
      }
      return;
    }
    if (event.key === "ArrowDown") { event.preventDefault(); setActive((index) => Math.min(shown.length - 1, index + 1)); }
    else if (event.key === "ArrowUp") { event.preventDefault(); setActive((index) => Math.max(0, index - 1)); }
    else if (event.key === "Home") { event.preventDefault(); setActive(0); }
    else if (event.key === "End") { event.preventDefault(); setActive(shown.length - 1); }
    else if (event.key === "Enter") { event.preventDefault(); choose(shown[active]); }
    else if (event.key === "Escape") { event.preventDefault(); setOpen(false); trigger.current?.focus(); }
    else if (event.key === "Tab") setOpen(false);
  };

  return (
    <div className={`p-dropdown ${open ? "open" : ""}`} ref={root} onKeyDown={keys}>
      <button type="button" ref={trigger} id={id} className="p-input p-dropdown-trigger" aria-haspopup="listbox" aria-expanded={open}
        aria-controls={listId} aria-invalid={invalid || undefined} aria-required={required || undefined} aria-label={rest["aria-label"]}
        onClick={() => (open ? setOpen(false) : show())}>
        {selected ? <>{selected.icon}<span className="p-dropdown-value">{selected.label}</span></> : <span className="p-dropdown-value p-faint">{placeholder}</span>}
        <ChevronDown size={18} className="p-dropdown-chevron" aria-hidden />
      </button>
      {open && (
        <div className="p-dropdown-panel">
          {searchable && (
            <div className="p-dropdown-search">
              <Search size={16} aria-hidden />
              <input ref={search} value={query} placeholder={searchPlaceholder} aria-label={searchPlaceholder} aria-controls={listId}
                aria-activedescendant={shown[active] ? `${listId}-${active}` : undefined}
                onChange={(event) => { setQuery(event.target.value); setActive(0); }} />
            </div>
          )}
          <ul className="p-dropdown-list" role="listbox" id={listId} ref={list} tabIndex={-1}>
            {shown.map((option, index) => (
              <li key={option.value} id={`${listId}-${index}`} data-index={index} role="option" aria-selected={option.value === value}
                className={`${index === active ? "active" : ""} ${option.value === value ? "selected" : ""}`}
                onMouseEnter={() => setActive(index)} onMouseDown={(event) => event.preventDefault()} onClick={() => choose(option)}>
                {option.icon}<span>{option.label}</span>{option.value === value && <Check size={18} className="p-dropdown-check" aria-hidden />}
              </li>
            ))}
            {!shown.length && <li className="p-dropdown-empty" role="presentation">No matches</li>}
          </ul>
        </div>
      )}
    </div>
  );
}
