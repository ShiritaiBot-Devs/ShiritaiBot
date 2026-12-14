import type { InputHTMLAttributes, ReactNode } from "react";
import { Search } from "lucide-react";
import { Toolbar } from "../../ui/primitives";
import "./library.css";

export function LibraryToolbar({
  selector,
  action,
  search,
  onSearch,
}: {
  selector: ReactNode;
  action?: ReactNode;
  search: Pick<
    InputHTMLAttributes<HTMLInputElement>,
    "value" | "onChange" | "placeholder" | "maxLength" | "aria-label"
  >;
  onSearch: (value: string) => void;
}) {
  return (
    <Toolbar className="library-toolbar">
      {selector}
      <form
        role="search"
        onSubmit={(event) => {
          event.preventDefault();
          onSearch(String(search.value ?? "").trim());
        }}
      >
        <button
          type="submit"
          className="work-icon"
          aria-label={search["aria-label"]}
        >
          <Search size={16} aria-hidden="true" />
        </button>
        <input
          type="search"
          className="ui-control"
          enterKeyHint="search"
          {...search}
          onChange={(event) => {
            search.onChange?.(event);
            if (!event.target.value) onSearch("");
          }}
        />
      </form>
      {action}
    </Toolbar>
  );
}

export function LibraryFilters({
  children,
  summary,
}: {
  children?: ReactNode;
  summary?: ReactNode;
}) {
  return (
    <Toolbar className="library-filter-row">
      {children}
      {summary && <small>{summary}</small>}
    </Toolbar>
  );
}
