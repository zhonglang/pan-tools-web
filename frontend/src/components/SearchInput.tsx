import { useRef } from "react";

function SearchIcon() {
  return (
    <svg viewBox="0 0 20 20" className="h-4 w-4 shrink-0 text-[#98a2b3]" fill="none" aria-hidden="true">
      <circle cx="9" cy="9" r="5.5" stroke="currentColor" strokeWidth="1.6" />
      <path d="m13.2 13.2 3.3 3.3" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" />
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

export default function SearchInput({
  value,
  onChange,
  onClear,
  onSubmit,
  onCompositionChange,
  placeholder,
  ariaLabel,
  disabled = false,
  className = "",
}: {
  value: string;
  onChange: (value: string) => void;
  onClear?: () => void;
  onSubmit?: () => void;
  onCompositionChange?: (composing: boolean) => void;
  placeholder: string;
  ariaLabel?: string;
  disabled?: boolean;
  className?: string;
}) {
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <div
      className={`flex h-9 items-center gap-2 rounded-lg border border-[#d8e0e8] bg-white px-3 transition-colors hover:border-[#b8c4d0] focus-within:border-primary focus-within:ring-2 focus-within:ring-primary/15 ${
        disabled ? "cursor-not-allowed bg-[#f7f9fb] opacity-60" : ""
      } ${className}`}
      onClick={() => inputRef.current?.focus()}
    >
      <SearchIcon />
      <input
        ref={inputRef}
        type="text"
        value={value}
        disabled={disabled}
        placeholder={placeholder}
        aria-label={ariaLabel || placeholder}
        onCompositionStart={() => onCompositionChange?.(true)}
        onCompositionEnd={(event) => {
          onCompositionChange?.(false);
          onChange(event.currentTarget.value);
        }}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === "Enter" && !event.nativeEvent.isComposing) {
            event.preventDefault();
            onSubmit?.();
          } else if (event.key === "Escape" && value) {
            event.preventDefault();
            if (onClear) onClear();
            else onChange("");
          }
        }}
        className="search-input h-full min-w-0 flex-1 bg-transparent text-sm text-[#1f2430] placeholder:text-[#98a2b3] disabled:cursor-not-allowed"
      />
      {value && !disabled ? (
        <button
          type="button"
          aria-label="清空"
          onMouseDown={(event) => event.preventDefault()}
          onClick={(event) => {
            event.stopPropagation();
            if (onClear) onClear();
            else onChange("");
            inputRef.current?.focus();
          }}
          className="grid h-4 w-4 shrink-0 place-items-center rounded-full bg-[#c0c4cc] text-white transition-colors hover:bg-[#909399]"
        >
          <ClearIcon />
        </button>
      ) : null}
    </div>
  );
}
