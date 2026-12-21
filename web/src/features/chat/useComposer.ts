import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { useChatQueue } from "../../hooks/useChatQueue";
import { accelerator, useShortcuts } from "../../lib/shortcuts";
import type { ApiClient } from "../../api/client";
import type { ChatAttachment } from "../../api/types";
import type { Action } from "../../pages/common";
import {
  configuredModelName,
  groupModels,
  modelNameById,
} from "../../lib/models";
import {
  composerHeight,
  draftKey,
  modelKey,
  PRESETS,
  readSendMode,
  readValue,
  SEND_MODES,
  stepIndex,
  writeSendMode,
  writeValue,
  type Preset,
  type SendMode,
} from "../../lib/composer";
import { policyPreset } from "../../lib/permissions";
import i18n from "../../i18n";

export interface ComposerProps {
  client: ApiClient;
  act: Action;
  session: string;
  running?: boolean;
  submitting?: boolean;
  onConfigure?: (command: string) => void;
  onSend: (text: string, attachments?: ChatAttachment[]) => void;
}

export function useComposer({
  client,
  act,
  session,
  running = false,
  onConfigure,
  onSend,
}: ComposerProps) {
  const [text, setText] = useState(() => readValue(draftKey(session)));
  const [lastSent, setLastSent] = useState("");
  const { bindings } = useShortcuts();
  const queue = useChatQueue(client, act, session, !onConfigure);
  const [attachments, setAttachments] = useState<ChatAttachment[]>(() =>
    queue.initial?.text === text.trim() ? queue.initial.attachments : [],
  );
  const [pendingFiles, setPendingFiles] = useState<File[]>([]);
  const uploading = pendingFiles.length > 0;
  const [sendMode, setSendMode] = useState<SendMode>(readSendMode);
  const [model, setModel] = useState(() => readValue(modelKey(session)));
  const [draftPreset, setDraftPreset] = useState<Preset>();
  const [dismissed, setDismissed] = useState(false);
  const [index, setIndex] = useState(0);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  const { data: workspace } = useQuery({
    queryKey: ["chat-workspace", session],
    queryFn: () => client.chatWorkspace(session),
  });
  // Uploads (including late responses and recovered drafts) belong to one directory.
  useEffect(() => {
    if (
      !workspace ||
      !attachments.some(
        (file) => file.workspace && file.workspace !== workspace.path,
      )
    )
      return;
    setAttachments((files) =>
      files.filter(
        (file) => !file.workspace || file.workspace === workspace.path,
      ),
    );
  }, [attachments, workspace]);

  const config = useQuery({
    queryKey: ["config"],
    queryFn: () => client.config(),
  });
  const tools = useQuery({
    queryKey: ["tools", session],
    queryFn: () => client.tools(session),
  });
  const commands = useQuery({
    queryKey: ["commands", session],
    queryFn: () => client.commands(session),
  });

  useEffect(() => {
    if (!onConfigure) writeValue(draftKey(session), text);
  }, [session, text, onConfigure]);

  useEffect(() => {
    const element = inputRef.current;
    if (!element) return;
    element.style.height = "auto";
    element.style.height = composerHeight(element.scrollHeight) + "px";
  }, [text]);

  const providers = new Set(
    (config.data?.providers ?? [])
      .filter((row) => row.enabled)
      .map((row) => row.id),
  );
  const models = (config.data?.models ?? []).filter(
    (row) => row.enabled && row.kind === "text" && providers.has(row.provider),
  );
  const modelGroups = [...groupModels(models)].map(([provider, group]) => ({
    label: provider,
    options: group.map((row) => ({
      value: row.id,
      label: configuredModelName(row),
      hint: row.id,
    })),
  }));
  const modelLabel = model
    ? modelNameById(config.data?.models ?? [], model)
    : i18n.t("composer:model");
  const serverPreset = tools.data?.policy?.risks
    ? policyPreset(tools.data.policy)
    : "balanced";
  const currentPreset = draftPreset ?? serverPreset;
  const presetLabel =
    currentPreset === "custom"
      ? i18n.t("composer:custom")
      : (PRESETS.find((row) => row.value === currentPreset)?.label ??
        i18n.t("composer:review"));
  const sendLabel =
    SEND_MODES.find((row) => row.value === sendMode)?.label ??
    i18n.t("composer:sendMode");

  const query = text.trimStart();
  const menuOpen =
    query.startsWith("/") &&
    !/\s$/.test(query) &&
    !dismissed &&
    Boolean(commands.data);
  const matches = menuOpen
    ? (commands.data ?? []).filter((command) =>
        command.name.startsWith(query.slice(1).toLowerCase()),
      )
    : [];
  const active = matches.length ? Math.min(index, matches.length - 1) : -1;
  useEffect(() => {
    if (active >= 0)
      document
        .getElementById(`command-option-${active}`)
        ?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function pick(name: string) {
    setText("/" + name + " ");
    setDismissed(true);
    setIndex(0);
    inputRef.current?.focus();
  }

  function stop() {
    onSend("/stop");
  }

  function send(value = text) {
    const message = value.trim();
    if (uploading || (!message && !attachments.length)) return;
    if (onConfigure) {
      writeValue(modelKey(session), model);
      onSend(message, attachments);
      return;
    }
    function clearDraft() {
      setLastSent(message);
      setText("");
      setAttachments([]);
      if (readValue(draftKey(session)).trim() === message)
        writeValue(draftKey(session), "");
      setDismissed(false);
    }
    if (queue.shouldQueue(sendMode, message, attachments)) {
      void queue.enqueue(message, attachments, clearDraft);
      return;
    }
    clearDraft();
    onSend(message, attachments);
  }

  function edit(value: string) {
    setText(value);
    setDismissed(false);
    setIndex(0);
  }

  async function upload(files: File[]) {
    if (uploading || !files?.length) return;
    setPendingFiles(files);
    try {
      await act(async () => {
        const limits = (config.data ?? (await client.config())).limits;
        if (attachments.length + files.length > limits.web_attachments)
          throw new Error(
            i18n.t("composer:attachmentCount", {
              limit: limits.web_attachments,
            }),
          );
        for (const file of files) {
          if (file.size > limits.web_attachment_mb * 1024 * 1024)
            throw new Error(
              i18n.t("composer:attachmentSize", {
                limit: limits.web_attachment_mb,
              }),
            );
          const item = await client.uploadChatAttachment(session, file);
          setAttachments((items) => [...items, item]);
          setPendingFiles((items) => items.slice(1));
        }
      }, "");
    } finally {
      setPendingFiles([]);
    }
  }

  function chooseModel(id: string) {
    setModel(id);
    const command = id ? `/model ${id}` : "/model default";
    if (onConfigure) return onConfigure(command);
    writeValue(modelKey(session), id);
    void act(() => client.sendMessage(command, session), "");
  }

  function choosePreset(value: Preset) {
    if (onConfigure) {
      setDraftPreset(value);
      return onConfigure(`/tools preset ${value}`);
    }
    void act(() => client.sendMessage(`/tools preset ${value}`, session), "");
  }

  function chooseSendMode(value: SendMode) {
    setSendMode(value);
    writeSendMode(value);
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLTextAreaElement>) {
    const native = event.nativeEvent as KeyboardEvent & {
      isComposing?: boolean;
    };
    if (native.isComposing || native.keyCode === 229) return;
    if (matches.length) {
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setIndex(stepIndex(active, 1, matches.length));
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setIndex(stepIndex(active, -1, matches.length));
        return;
      }
      if (
        event.key === "Tab" ||
        (event.key === "Enter" &&
          !event.shiftKey &&
          query !== "/" + matches[active].name)
      ) {
        event.preventDefault();
        pick(matches[active].name);
        return;
      }
      if (event.key === "Escape") {
        event.preventDefault();
        setDismissed(true);
        return;
      }
    }
    const key = accelerator(native);
    if (!key) return;
    if (key === bindings.stop) {
      if (running) {
        event.preventDefault();
        stop();
      }
      return;
    }
    if (key === bindings.recall && text === "" && lastSent) {
      event.preventDefault();
      setText(lastSent);
      return;
    }
    if (key === bindings.send) {
      event.preventDefault();
      send();
    }
  }

  return {
    text,
    edit,
    attachments,
    setAttachments,
    pendingFiles,
    uploading,
    workspace,
    queue,
    inputRef,
    model,
    modelLabel,
    modelGroups,
    sendMode,
    sendLabel,
    currentPreset,
    presetLabel,
    catalog: tools.data,
    matches,
    active,
    pick,
    send,
    stop,
    upload,
    chooseModel,
    choosePreset,
    chooseSendMode,
    onKeyDown,
  };
}
