import { useMemo } from "react";
import { countries } from "country-flag-icons";
import { Select, type SelectOption } from "./Select";

// Flag SVGs from country-flag-icons (MIT), emitted as separate files: each is fetched only when shown.
const FLAG_URLS = import.meta.glob<string>("/node_modules/country-flag-icons/3x2/*.svg", { query: "?url&no-inline", import: "default", eager: true });
const flagUrl = (code: string) => FLAG_URLS[`/node_modules/country-flag-icons/3x2/${code}.svg`];

export function Flag({ code }: { code: string }) {
  const url = flagUrl(code);
  return url ? <img className="p-flag" src={url} alt="" width={24} height={16} loading="lazy" /> : <span className="p-flag p-flag-empty" />;
}

/** Country picker: flag, name and ISO 3166 alpha-2 code, searchable by either. */
export function CountrySelect({ value, onChange, invalid, required }: { value: string; onChange: (code: string) => void; invalid?: boolean; required?: boolean }) {
  const options = useMemo<SelectOption[]>(() => {
    const names = typeof Intl !== "undefined" && "DisplayNames" in Intl ? new Intl.DisplayNames(["en"], { type: "region" }) : null;
    return countries
      .filter((code) => /^[A-Z]{2}$/.test(code))
      .map((code) => {
        let label = code;
        try { label = names?.of(code) ?? code; } catch { /* unknown region code */ }
        return { value: code, label, keywords: code, icon: <Flag code={code} /> };
      })
      .filter((option) => option.label !== option.value)
      .sort((a, b) => a.label.localeCompare(b.label));
  }, []);
  return <Select value={value} onChange={onChange} options={options} searchable searchPlaceholder="Search country or code"
    placeholder="Choose a country" invalid={invalid} required={required} aria-label="Country" />;
}
