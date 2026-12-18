import { useState } from "react";
import { useTranslation } from "react-i18next";
import { ChevronRight, RotateCcw, Search, Wrench } from "lucide-react";
import type { PolicyTarget } from "../../../hooks/usePolicyTarget";
import {
  PERMISSIONS,
  RISK_META,
  RISK_ORDER,
  deriveTraceBadge,
  groupToolsByCategory,
  inheritedSource,
  toolRisk,
} from "../../../lib/permissions";
import type { ToolPermission, ToolRisk } from "../../../api/types";
import { ChoiceMenu } from "../../../ui/ChoiceMenu";
import { Collapse } from "../../../ui/Collapse";
import { EmptyState } from "../../../ui/EmptyState";
import { SectionHeader, Toolbar } from "../../../ui/primitives";
import { HelpPopover, IconButton, Switch } from "../../../ui/workspace";
import { LoadingBar } from "../../../components/LoadingBar";

export function ToolPermissions({ state }: { state: PolicyTarget }) {
  const { t } = useTranslation(["approvals", "common", "permissions"]);
  const [search, setSearch] = useState("");
  const [risk, setRisk] = useState<ToolRisk | "all">("all");
  const [custom, setCustom] = useState(false);
  // 记录普通浏览时的展开态，以及筛选态下用户主动折叠的分组。
  const [openGroups, setOpenGroups] = useState<Record<string, boolean>>({});
  const [closedWhileFiltering, setClosedWhileFiltering] = useState<
    Record<string, boolean>
  >({});

  const {
    tools,
    profile,
    target,
    mode,
    updateTool,
    updateCategory,
    resolvedStatus,
    catalog,
    refreshingConfig,
  } = state;

  const { groups, totalToolCount, customCount } = groupToolsByCategory({
    tools,
    profile,
    search,
    riskFilter: risk,
    onlyCustom: custom,
  });

  const permissionOptions = (inheritLabel: string) => [
    { value: "inherit" as const, label: inheritLabel },
    ...(Object.keys(PERMISSIONS) as ToolPermission[]).map((value) => ({
      value,
      label: PERMISSIONS[value],
    })),
  ];
  const filtering = Boolean(search.trim() || risk !== "all" || custom);

  function isGroupOpen(category: string): boolean {
    if (filtering) return !closedWhileFiltering[category];
    return Boolean(openGroups[category]);
  }

  function toggleGroup(category: string) {
    if (filtering) {
      setClosedWhileFiltering((prev) => ({
        ...prev,
        [category]: !prev[category],
      }));
      return;
    }
    setOpenGroups((prev) => ({ ...prev, [category]: !prev[category] }));
  }

  function setAllGroups(open: boolean) {
    if (filtering) {
      const next: Record<string, boolean> = {};
      if (!open) {
        for (const group of groups) next[group.category] = true;
      }
      setClosedWhileFiltering(next);
      return;
    }
    const next: Record<string, boolean> = {};
    if (open) {
      for (const group of groups) next[group.category] = true;
    }
    setOpenGroups(next);
  }

  const allOpen =
    groups.length > 0 && groups.every((group) => isGroupOpen(group.category));

  return (
    <section className="policy-tools">
      <SectionHeader
        title={t("toolTable")}
        actions={
          groups.length > 0 && (
            <button
              type="button"
              className="ui-quiet"
              onClick={() => setAllGroups(!allOpen)}
            >
              {t(allOpen ? "collapseAll" : "expandAll")}
            </button>
          )
        }
      />
      <Toolbar className="policy-filter">
        <label className="policy-search ui-control">
          <Search size={15} />
          <input
            type="search"
            aria-label={t("search.label")}
            placeholder={t("search.placeholder")}
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setClosedWhileFiltering({});
            }}
          />
        </label>
        <ChoiceMenu
          label={t("riskFilter")}
          value={risk}
          onChange={(value) => {
            setRisk(value);
            setClosedWhileFiltering({});
          }}
          options={[
            { value: "all" as const, label: t("allRisks") },
            ...RISK_ORDER.map((value) => ({
              value,
              label: RISK_META[value].label,
            })),
          ]}
        />
        <label>
          <Switch
            value={custom}
            label={t("onlyCustom", { count: customCount })}
            onChange={(v) => {
              setCustom(v);
              setClosedWhileFiltering({});
            }}
          />
          {t("onlyCustom", { count: customCount })}
        </label>
      </Toolbar>
      {catalog.error && (
        <p role="alert">{t("toolsFailed", { error: catalog.error.message })}</p>
      )}
      {(catalog.isPending || refreshingConfig) && (
        <LoadingBar label={t("loadingTools")} />
      )}
      {groups.length > 0 ? (
        <div className="policy-groups">
          {groups.map((group) => {
            const open = isGroupOpen(group.category);
            const groupInheritLabel = group.parentOverride
              ? t("groupInheritParent", {
                  permission: PERMISSIONS[group.parentOverride],
                })
              : t("groupInherit");
            return (
              <section
                className="policy-group ui-record"
                key={group.category}
                data-open={open}
              >
                <div className="policy-group-header">
                  <button
                    type="button"
                    className="policy-group-toggle"
                    aria-expanded={open}
                    aria-label={t(open ? "collapseGroup" : "expandGroup", {
                      group: group.title,
                    })}
                    onClick={() => toggleGroup(group.category)}
                  >
                    <ChevronRight
                      size={15}
                      className="policy-group-chevron"
                      aria-hidden="true"
                    />
                    <span className="policy-group-heading">
                      <span className="policy-group-title">{group.title}</span>
                      {group.code && group.code !== group.title && (
                        <code className="policy-group-code">{group.code}</code>
                      )}
                    </span>
                    <span className="policy-group-meta">
                      <span className="policy-pill">
                        {t("groupCount", {
                          count: group.isWildcardParent
                            ? group.totalCount
                            : group.items.length,
                        })}
                      </span>
                      {group.directOverride && (
                        <span className="policy-pill" data-tone="accent">
                          {t("groupConfigured")}
                        </span>
                      )}
                      {group.customToolCount > 0 && (
                        <span className="policy-pill" data-tone="accent">
                          {t("groupCustom", { count: group.customToolCount })}
                        </span>
                      )}
                    </span>
                  </button>
                  {group.canConfigureGroup && (
                    <div className="policy-group-choice">
                      <ChoiceMenu
                        disabled={state.fullAccess}
                        label={t("groupPermission", { group: group.title })}
                        value={group.directOverride ?? "inherit"}
                        onChange={(value) =>
                          updateCategory(group.category, value)
                        }
                        options={permissionOptions(groupInheritLabel)}
                      />
                      {group.directOverride && (
                        <IconButton
                          label={t("resetGroup", { group: group.title })}
                          onClick={() =>
                            updateCategory(group.category, "inherit")
                          }
                        >
                          <RotateCcw size={14} />
                        </IconButton>
                      )}
                    </div>
                  )}
                </div>
                <Collapse open={open}>
                  {group.items.length > 0 ? (
                    <ul className="policy-tool-list">
                      {group.items.map(({ name, tool }) => {
                        const label = t(`permissions:toolNames.${name}`, {
                          defaultValue: name,
                        });
                        const level = toolRisk(tool);
                        const inherited = inheritedSource(profile, tool);
                        const statusText = resolvedStatus(name, tool);
                        const traceBadge = deriveTraceBadge({
                          name,
                          tool,
                          profile,
                          target,
                          mode,
                          hasEffectiveCatalog: false,
                          dirtyPolicy: false,
                        });
                        return (
                          <li className="ui-record" key={name}>
                            <div className="policy-tool-info">
                              <div className="policy-tool-name-row">
                                <strong>{label}</strong>
                                <HelpPopover label={name}>
                                  <p>
                                    {tool?.description ||
                                      t(
                                        tool
                                          ? "noDescription"
                                          : "pluginNotLoaded",
                                      )}
                                  </p>
                                  <p>
                                    {t("sourcePlugin", {
                                      plugin: tool?.plugin ?? t("notLoaded"),
                                    })}
                                  </p>
                                </HelpPopover>
                                {tool?.read_only && (
                                  <span className="policy-pill">
                                    {t("readOnly")}
                                  </span>
                                )}
                                {traceBadge && (
                                  <span
                                    className="policy-pill"
                                    data-tone={traceBadge.tone}
                                    title={traceBadge.reason}
                                  >
                                    {traceBadge.label}
                                  </span>
                                )}
                              </div>
                              <small>
                                {label !== name && name + " · "}
                                {tool
                                  ? RISK_META[level].label
                                  : t("unknown")} · {t("col.status")} ·{" "}
                                {statusText}
                              </small>
                            </div>
                            <div className="policy-tool-choice">
                              <ChoiceMenu
                                disabled={state.fullAccess}
                                label={t("toolPermission", { name })}
                                value={profile.tools[name] ?? "inherit"}
                                onChange={(value) => updateTool(name, value)}
                                options={permissionOptions(
                                  t(
                                    inherited.fromCategory
                                      ? "followCategory"
                                      : "followPreset",
                                    {
                                      permission:
                                        PERMISSIONS[inherited.permission],
                                    },
                                  ),
                                )}
                              />
                              {Object.hasOwn(profile.tools, name) && (
                                <IconButton
                                  label={t("resetTool", { name })}
                                  onClick={() => updateTool(name, "inherit")}
                                >
                                  <RotateCcw size={14} />
                                </IconButton>
                              )}
                            </div>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <p className="policy-group-empty">
                      {group.isWildcardParent
                        ? t(
                            group.category === "mcp"
                              ? "groupWildcardMcp"
                              : "groupWildcardPlugin",
                          )
                        : t("groupOrphan")}
                    </p>
                  )}
                </Collapse>
              </section>
            );
          })}
        </div>
      ) : (
        !catalog.isPending &&
        !refreshingConfig &&
        !catalog.error && (
          <EmptyState
            icon={Wrench}
            text={t(totalToolCount || customCount ? "noMatch" : "noTools")}
          />
        )
      )}
    </section>
  );
}
