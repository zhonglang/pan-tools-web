import { useEffect, useId, useMemo, useRef, useState, type MouseEvent } from "react";

function CheckIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" fill="none" aria-hidden="true">
      <path d="M3.5 8.2 6.4 11l6.1-6.2" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function ClearIcon() {
  return (
    <svg width="8" height="8" viewBox="0 0 8 8" fill="none" aria-hidden="true">
      <path d="M1.5 1.5l5 5M6.5 1.5l-5 5" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

export type ClearableOption = { value: string; label: string };

export default function ClearableSelect({
  options,
  value,
  onChange,
  placeholder,
  ariaLabel,
  className = "min-w-40",
  searchable = false,
  searchPlaceholder = "搜索…",
  triggerClassName,
}: {
  options: ClearableOption[];
  value: string | null;
  onChange: (value: string | null) => void;
  placeholder: string;
  ariaLabel: string;
  className?: string;
  searchable?: boolean;
  searchPlaceholder?: string;
  triggerClassName?: string;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const searchRef = useRef<HTMLInputElement>(null);
  const listId = useId();
  const selected = options.find((option) => option.value === value) ?? null;

  const filtered = useMemo(() => {
    const keyword = query.trim().toLowerCase();
    if (!keyword) return options;
    return options.filter(
      (option) =>
        option.label.toLowerCase().includes(keyword) ||
        option.value.toLowerCase().includes(keyword),
    );
  }, [options, query]);

  useEffect(() => {
    if (!open) {
      setQuery("");
      return;
    }
    function close(event: globalThis.MouseEvent) {
      if (!root.current?.contains(event.target as Node)) setOpen(false);
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    document.addEventListener("mousedown", close);
    document.addEventListener("keydown", onKey);
    if (searchable) {
      queueMicrotask(() => searchRef.current?.focus());
    }
    return () => {
      document.removeEventListener("mousedown", close);
      document.removeEventListener("keydown", onKey);
    };
  }, [open, searchable]);

  function clear(event: MouseEvent) {
    event.stopPropagation();
    onChange(null);
    setOpen(false);
  }

  return (
    <div ref={root} className={`relative ${className}`}>
      <div
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-controls={listId}
        tabIndex={0}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={(event) => {
          if (event.key === "Enter" || event.key === " ") {
            event.preventDefault();
            setOpen((current) => !current);
          }
        }}
        className={[
          triggerClassName ??
            "flex h-10 cursor-pointer items-center gap-2 rounded-full border bg-white px-3",
          open ? "border-primary" : "border-line",
        ].join(" ")}
      >
        {selected ? (
          <span className="min-w-0 flex-1 truncate text-sm text-ink">{selected.label}</span>
        ) : (
          <span className="flex-1 text-sm text-ink/35">{placeholder}</span>
        )}
        <span className="ml-auto flex shrink-0 items-center">
          {selected ? (
            <button
              type="button"
              aria-label="清除"
              className="grid h-[14px] w-[14px] place-items-center rounded-full bg-[#c0c4cc] text-white transition-colors hover:bg-[#909399]"
              onClick={clear}
            >
              <ClearIcon />
            </button>
          ) : (
            <span aria-hidden="true" className="text-ink/40">
              ▾
            </span>
          )}
        </span>
      </div>
      {open ? (
        <div
          id={listId}
          role="listbox"
          className="absolute left-0 z-30 mt-1 max-h-72 w-full overflow-hidden rounded-xl border border-line bg-white py-1 shadow-sm"
        >
          {searchable ? (
            <div className="border-b border-line px-2 pb-2 pt-1">
              <input
                ref={searchRef}
                className="h-9 w-full rounded-lg border border-line bg-white px-3 text-sm outline-none focus:border-primary"
                value={query}
                placeholder={searchPlaceholder}
                aria-label={searchPlaceholder}
                onChange={(event) => setQuery(event.target.value)}
                onClick={(event) => event.stopPropagation()}
                onKeyDown={(event) => event.stopPropagation()}
              />
            </div>
          ) : null}
          <div className="max-h-56 overflow-y-auto">
            {filtered.length === 0 ? (
              <p className="px-3 py-2 text-sm text-ink/45">
                {options.length === 0 ? "暂无选项" : "无匹配项"}
              </p>
            ) : null}
            {filtered.map((option) => {
              const active = option.value === value;
              return (
                <button
                  key={option.value}
                  type="button"
                  role="option"
                  aria-selected={active}
                  className={`flex w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm ${
                    active ? "bg-muted text-primary-dark" : "text-ink hover:bg-canvas"
                  }`}
                  onClick={() => {
                    onChange(option.value);
                    setOpen(false);
                  }}
                >
                  <span className="truncate">{option.label}</span>
                  {active ? <CheckIcon /> : null}
                </button>
              );
            })}
          </div>
        </div>
      ) : null}
    </div>
  );
}
