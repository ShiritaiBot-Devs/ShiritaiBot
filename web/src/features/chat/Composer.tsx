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
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { composerHeight, PRESETS, SEND_MODES } from "../../lib/composer";
import { IconButton } from "../../ui/workspace";
import { ContextUsageDetails } from "../../components/ContextUsageDetails";
import { useFullAccessConfirmation } from "../../components/FullAccessConfirmation";
import { ChatAttachments } from "./ChatAttachments";
import { ComposerMenu, ComposerOptions } from "./ComposerMenu";
import { WorkspaceChip } from "./WorkspaceChip";
import { useVoiceInput } from "../../hooks/useVoiceInput";
import { VoiceButton, VoiceCaption } from "./VoiceCaption";
import { useComposer, type ComposerProps } from "./useComposer";
import { useInputPrediction } from "./useInputPrediction";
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

export function Composer(props: ComposerProps & { target?: React.ReactNode }) {
  const { t } = useTranslation(["composer", "permissions"]);
  const state = useComposer(props);
  const source = state.catalog?.policy_source;
  const { selectPreset, warningDialog } = useFullAccessConfirmation(
    props.session,
    state.choosePreset,
  );
  const fileInput = useRef<HTMLInputElement>(null);
  const commandsId = useId();
  const voiceStatus = useQuery({
    queryKey: ["stt-status"],
    queryFn: () => props.client.sttStatus(),
    refetchInterval: 5000,
  }).data;
  const ready = Boolean(state.text.trim() || state.attachments.length);
  const startedEmpty = useRef(false);
  const voice = useVoiceInput(
    props.client,
    voiceStatus,
    (text) => {
      const combined = [state.text.trimEnd(), text]
        .filter(Boolean)
        .join(" ")
        .slice(0, 32000);
      if (
        voiceStatus?.auto_send &&
        startedEmpty.current &&
        !ready &&
        !state.uploading &&
        !props.submitting &&
        !state.queue.sending
      )
        state.send(combined);
      else state.edit(combined);
      state.inputRef.current?.focus();
    },
    props.session,
  );
  const startVoice = {
    ...voice,
    start: () => {
      startedEmpty.current = !ready && !state.uploading;
      return voice.start();
    },
  };
  function cancelVoice() {
    voice.cancel();
    state.inputRef.current?.focus();
  }
  const [composing, setComposing] = useState(false);
  const prediction = useInputPrediction(
    props.client,
    props.session,
    props.replySeq,
    state.workspace?.path,
    state.predictionEnabled &&
      !props.onConfigure &&
      !props.running &&
      !props.submitting &&
      !props.predictionBlocked &&
      !composing &&
      !voice.active &&
      !state.text &&
      !state.uploading &&
      !state.attachments.length &&
      !state.queue.items.length &&
      !state.queue.sending,
  );
  useEffect(() => {
    const element = state.inputRef.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = composerHeight(element.scrollHeight) + "px";
  }, [state.text, prediction.text, state.inputRef]);

  const stopping = props.running && !ready && !voice.active;
  return (
    <form
      className="thread-composer"
      inert={props.submitting || state.queue.sending}
      onSubmit={(event) => {
        event.preventDefault();
        if (voice.active) void voice.stop();
        else state.send();
      }}
    >
      {props.target}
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
      <VoiceCaption voice={voice} onCancel={cancelVoice} />
      <textarea
        ref={state.inputRef}
        value={state.text}
        aria-label={t("message")}
        aria-autocomplete="list"
        aria-controls={state.matches.length ? commandsId : undefined}
        aria-activedescendant={
          state.active >= 0 ? "command-option-" + state.active : undefined
        }
        placeholder={prediction.text || t("placeholder")}
        rows={1}
        onCompositionStart={() => setComposing(true)}
        onCompositionEnd={() => setComposing(false)}
        onChange={(event) => state.edit(event.target.value)}
        onKeyDown={(event) => {
          if (
            prediction.text &&
            !event.nativeEvent.isComposing &&
            !event.ctrlKey &&
            !event.altKey &&
            !event.metaKey &&
            !event.shiftKey
          ) {
            const input = event.currentTarget;
            const accept =
              event.key === "Tab" ||
              (event.key === "ArrowRight" &&
                input.selectionStart === input.value.length &&
                input.selectionEnd === input.value.length);
            if (accept && !prediction.canAccept()) {
              prediction.dismiss();
              return;
            }
            if (accept || event.key === "Escape") {
              event.preventDefault();
              if (accept) state.edit(prediction.text);
              prediction.dismiss();
              return;
            }
          }
          if (voice.active && !event.nativeEvent.isComposing) {
            if (event.key === "Enter" && !event.shiftKey) {
              event.preventDefault();
              if (voice.canStop) void voice.stop();
              return;
            }
          }
          state.onKeyDown(event);
        }}
      />
      <div className="thread-composer-bar">
        <div className="thread-composer-tools">
          <input
            ref={fileInput}
            type="file"
            multiple
            hidden
            onChange={(event) => {
              const files = Array.from(event.currentTarget.files ?? []);
              if (files.length) {
                // An attachment selected during recording requires review even if removed later.
                startedEmpty.current = false;
                void state.upload(files);
              }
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
          {(voiceStatus?.ready || voice.active) && (
            <VoiceButton voice={startVoice} />
          )}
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
            disabled={!stopping && (state.uploading || !ready || voice.active)}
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
