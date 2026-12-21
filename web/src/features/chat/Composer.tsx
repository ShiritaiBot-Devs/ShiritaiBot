import * as Menu from "@radix-ui/react-dropdown-menu";
import * as Popover from "@radix-ui/react-popover";
import { useQuery } from "@tanstack/react-query";
import {
  ArrowUp,
  ListOrdered,
  Paperclip,
  ShieldCheck,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { useId, useRef } from "react";
import { useTranslation } from "react-i18next";
import { PRESETS, SEND_MODES } from "../../lib/composer";
import { IconButton } from "../../ui/workspace";
import { ContextUsageDetails } from "../../components/ContextUsageDetails";
import { useFullAccessConfirmation } from "../../components/FullAccessConfirmation";
import { ChatAttachments } from "./ChatAttachments";
import { ComposerMenu, ComposerOptions } from "./ComposerMenu";
import { WorkspaceChip } from "./WorkspaceChip";
import { useComposer, type ComposerProps } from "./useComposer";
import "./thread-composer.css";

export function ContextGauge({
  client,
  session,
  budget,
}: Pick<ComposerProps, "client" | "session"> & { budget?: number }) {
  const { t } = useTranslation("composer");
  const { data, error } = useQuery({
    queryKey: ["chat-context", session],
    queryFn: () => client.chatContext(session),
    refetchInterval: 3000,
  });
  const ratio = data && data.limit > 0 ? data.used / data.limit : 0;
  return (
    <Popover.Root>
      <Popover.Trigger
        className="thread-chip thread-attach"
        aria-label={t("contextWindow")}
      >
        <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
          <circle
            cx="10"
            cy="10"
            r="8"
            fill="none"
            stroke="var(--border-strong)"
            strokeWidth="2"
          />
          <circle
            cx="10"
            cy="10"
            r="8"
            fill="none"
            stroke="var(--accent)"
            strokeWidth="2"
            pathLength="1"
            strokeDasharray={Math.min(1, ratio) + " 1"}
            transform="rotate(-90 10 10)"
          />
        </svg>
      </Popover.Trigger>
      <Popover.Portal>
        <Popover.Content
          className="thread-menu thread-context"
          sideOffset={8}
          align="end"
        >
          {error && <span role="alert">{error.message}</span>}
          {budget !== undefined && !data && (
            <span>{t("budgetValue", { count: budget })}</span>
          )}
          <ContextUsageDetails usage={data} />
        </Popover.Content>
      </Popover.Portal>
    </Popover.Root>
  );
}

export function Composer(props: ComposerProps) {
  const { t } = useTranslation(["composer", "permissions"]);
  const state = useComposer(props);
  const source = state.catalog?.policy_source;
  const { selectPreset, warningDialog } = useFullAccessConfirmation(
    props.session,
    state.choosePreset,
  );
  const fileInput = useRef<HTMLInputElement>(null);
  const commandsId = useId();
  const ready = Boolean(state.text.trim() || state.attachments.length);
  const stopping = props.running && !ready;
  return (
    <form
      className="thread-composer"
      inert={props.submitting || state.queue.sending}
      onSubmit={(event) => {
        event.preventDefault();
        state.send();
      }}
    >
      <ChatAttachments
        client={props.client}
        session={props.session}
        files={state.attachments}
        pending={state.pendingFiles}
        onRemove={(id) => {
          state.setAttachments((files) =>
            files.filter((file) => file.id !== id),
          );
          state.inputRef.current?.focus();
        }}
      />
      {state.queue.items.length > 0 && (
        <ul className="thread-draft-items" aria-label={t("queued")}>
          {state.queue.items.map((item) => {
            const summary = [
              item.text,
              ...item.attachments.map((file) => file.name),
            ]
              .filter(Boolean)
              .join(" · ");
            return (
              <li key={item.id}>
                <span>{summary}</span>
                <IconButton
                  label={t("removeQueued", { text: summary })}
                  onClick={() => void state.queue.remove(item.id)}
                >
                  <X size={14} />
                </IconButton>
              </li>
            );
          })}
        </ul>
      )}
      {state.matches.length > 0 && (
        <div
          role="listbox"
          className="thread-menu thread-commands"
          id={commandsId}
          aria-label={t("commands")}
        >
          {state.matches.map((command, index) => (
            <button
              type="button"
              role="option"
              tabIndex={-1}
              key={command.name}
              id={"command-option-" + index}
              aria-selected={index === state.active}
              onMouseDown={(event) => event.preventDefault()}
              onClick={() => state.pick(command.name)}
            >
              <strong>/{command.name}</strong>
              <small>{command.description}</small>
            </button>
          ))}
        </div>
      )}
      <textarea
        ref={state.inputRef}
        rows={1}
        value={state.text}
        aria-label={t("message")}
        aria-autocomplete="list"
        aria-controls={state.matches.length ? commandsId : undefined}
        aria-activedescendant={
          state.active >= 0 ? "command-option-" + state.active : undefined
        }
        placeholder={t("placeholder")}
        onChange={(event) => state.edit(event.target.value)}
        onKeyDown={state.onKeyDown}
      />
      <div className="thread-composer-bar">
        <div className="thread-composer-tools">
          <input
            ref={fileInput}
            type="file"
            multiple
            hidden
            onChange={(event) => {
              void state.upload(Array.from(event.currentTarget.files ?? []));
              event.currentTarget.value = "";
            }}
          />
          <IconButton
            label={t("attach")}
            disabled={state.uploading}
            onClick={() => fileInput.current?.click()}
          >
            <Paperclip size={16} />
          </IconButton>
          <WorkspaceChip
            client={props.client}
            act={props.act}
            session={props.session}
            disabled={Boolean(
              props.running || state.uploading || state.queue.items.length,
            )}
            data={state.workspace}
          />
          <ComposerMenu
            label={t("model")}
            display={state.modelLabel}
            icon={<Sparkles size={15} />}
          >
            <ComposerOptions
              options={[
                {
                  value: "",
                  label: t("defaultRoute"),
                  hint: t("defaultRouteHint"),
                },
              ]}
              value={state.model}
              select={state.chooseModel}
            />
            {state.modelGroups.map((group) => (
              <Menu.Group key={group.label}>
                <Menu.Label>{group.label}</Menu.Label>
                <ComposerOptions
                  options={group.options}
                  value={state.model}
                  select={state.chooseModel}
                />
              </Menu.Group>
            ))}
          </ComposerMenu>
          <ComposerMenu
            label={t("sendMode")}
            display={state.sendLabel}
            icon={<ListOrdered size={15} />}
          >
            <ComposerOptions
              options={SEND_MODES}
              value={state.sendMode}
              select={state.chooseSendMode}
            />
          </ComposerMenu>
          <ComposerMenu
            label={t("reviewMode")}
            warning={state.currentPreset === "full_access"}
            display={state.presetLabel}
            icon={<ShieldCheck size={15} />}
          >
            {source && (
              <Menu.Group>
                <Menu.Label>
                  {t("permissions:check.approval", {
                    source: t(`permissions:check.sources.${source}`),
                  })}
                  {state.catalog?.source === "dm_policy_overrides" &&
                    source !== "dm_policy_overrides" &&
                    " + " + t("permissions:check.sources.dm_policy_overrides")}
                </Menu.Label>
              </Menu.Group>
            )}
            <ComposerOptions
              options={PRESETS}
              value={state.currentPreset}
              warningValue="full_access"
              select={selectPreset}
            />
          </ComposerMenu>
          {warningDialog}
        </div>
        <div className="thread-composer-submit">
          <ContextGauge client={props.client} session={props.session} />
          <button
            className="thread-send"
            type={stopping ? "button" : "submit"}
            disabled={!stopping && (state.uploading || !ready)}
            aria-label={t(stopping ? "stop" : "send")}
            onClick={stopping ? state.stop : undefined}
          >
            {stopping ? (
              <Square size={14} fill="currentColor" />
            ) : (
              <ArrowUp size={18} />
            )}
          </button>
        </div>
      </div>
    </form>
  );
}
