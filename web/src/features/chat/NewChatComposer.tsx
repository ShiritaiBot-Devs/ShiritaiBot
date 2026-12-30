import { useEffect, useRef, useState } from "react";
import type { ChatAttachment } from "../../api/types";
import { useChatOutbox } from "../../hooks/useChatOutbox";
import type { PageProps } from "../../pages/common";
import { AgentTarget } from "./SubagentChat";
import { Composer } from "./Composer";

export function NewChatComposer({
  client,
  act,
  onCreateSession,
}: PageProps & { onCreateSession: (id: string) => void }) {
  // Uploads and workspace choices need the same scope as the eventual message.
  const [session] = useState(
    () =>
      "web:" +
      Array.from(crypto.getRandomValues(new Uint32Array(4)), (n) =>
        n.toString(16).padStart(8, "0"),
      ).join(""),
  );
  const commands = useRef(new Map<string, string>());
  const mounted = useRef(false);
  const submitting = useRef(false);
  const [busy, setBusy] = useState(false);
  const { send } = useChatOutbox(client, act, session);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  async function submit(text: string, attachments?: ChatAttachment[]) {
    if (submitting.current) return;
    submitting.current = true;
    setBusy(true);
    const accepted = await send(text, attachments, async () => {
      for (const command of commands.current.values()) {
        await client.sendMessage(command, session);
      }
    });
    if (accepted) {
      if (mounted.current) onCreateSession(session);
    } else {
      submitting.current = false;
      if (mounted.current) setBusy(false);
    }
  }

  return (
    <Composer
      client={client}
      act={act}
      session={session}
      submitting={busy}
      target={<AgentTarget client={client} act={act} session={session} />}
      onConfigure={(command) =>
        commands.current.set(command.split(" ", 1)[0], command)
      }
      onSend={submit}
    />
  );
}
