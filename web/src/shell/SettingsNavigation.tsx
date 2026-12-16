import { useMemo, useState } from "react";
import { Search } from "lucide-react";
import { useTranslation } from "react-i18next";
import {
  settingsGroups,
  settingsSections,
} from "../router/workspaceNavigation";
import {
  settingsIndex,
  type SettingResult,
} from "../features/settings/settingsSearch";
import { tx } from "../i18n";
export function SettingsNavigation({
  active,
  dirty,
  go,
}: {
  active?: string;
  dirty: ReadonlySet<string>;
  go: (path: string) => void;
}) {
  const { t, i18n } = useTranslation("shell");
  const [query, setQuery] = useState("");
  const index = useMemo(settingsIndex, [i18n.language]);
  const needle = query.trim().toLowerCase();
  const hits = index.filter((r) => r.keywords.toLowerCase().includes(needle));
  const open = (r: SettingResult) => {
    const params = new URLSearchParams();
    if (r.field) params.set("field", r.field);
    if (r.tab) params.set("view", r.tab);
    go(r.path + (params.size ? "?" + params : ""));
  };
  const mark = (value: string) => {
    const i = value.toLowerCase().indexOf(needle);
    return !needle || i < 0 ? (
      value
    ) : (
      <>
        {value.slice(0, i)}
        <mark>{value.slice(i, i + needle.length)}</mark>
        {value.slice(i + needle.length)}
      </>
    );
  };
  return (
    <>
      <label className="settings-search">
        <Search size={15} />
        <input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          aria-label={t("workspace.findSettings")}
          placeholder={t("workspace.findSettings")}
        />
      </label>
      <nav className="studio-pages settings-navigation work-scroll-area">
        {settingsSections.map((section) => {
          const pages = section.pages.filter((id) =>
            hits.some((hit) => hit.id === id),
          );
          return (
            pages.length > 0 && (
              <section key={section.id}>
                <h2>{tx("shell:workspace." + section.id)}</h2>
                {pages.map((id) => {
                  const group = settingsGroups.find((g) => g.id === id)!;
                  const Icon = group.icon;
                  const label = tx("shell:workspace." + id);
                  return (
                    <div key={id}>
                      <button
                        type="button"
                        aria-label={label}
                        title={label}
                        aria-current={active === id ? "page" : undefined}
                        onClick={() => go(group.entries[0][0])}
                      >
                        <Icon size={15} />
                        <span>{mark(label)}</span>
                        {dirty.has(id) && (
                          <i
                            className="studio-dirty"
                            aria-label={t("config.unsaved")}
                          />
                        )}
                      </button>
                      {needle &&
                        hits
                          .filter((hit) => hit.id === id && hit.field)
                          .map((hit) => (
                            <button
                              type="button"
                              key={hit.field}
                              className="settings-hit"
                              onClick={() => open(hit)}
                            >
                              {mark(hit.label)}
                            </button>
                          ))}
                    </div>
                  );
                })}
              </section>
            )
          );
        })}
        {!hits.length && <p>{t("workspace.noResults")}</p>}
      </nav>
    </>
  );
}
