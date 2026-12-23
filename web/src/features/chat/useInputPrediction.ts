import { useEffect, useRef, useState } from "react";
import { draftKey, readValue } from "../../lib/composer";
import type { ApiClient } from "../../api/client";

export function useInputPrediction(
  client: ApiClient,
  session: string,
  seq: number | undefined,
  workspace: string | undefined,
  idle: boolean,
) {
  const draft = draftKey(session);
  const requested = useRef(0);
  const [suggestion, setSuggestion] = useState<{ key: string; text: string }>();
  const key =
    idle && seq && workspace ? JSON.stringify([session, seq, workspace]) : "";
  useEffect(() => {
    setSuggestion(undefined);
    if (!key || !seq || !workspace || seq <= requested.current) return;
    let current = true;
    function onStorage(event: StorageEvent) {
      if (event.key !== draft || !event.newValue) return;
      current = false;
      setSuggestion(undefined);
    }
    window.addEventListener("storage", onStorage);
    const timer = window.setTimeout(async () => {
      if (!current || document.hidden || readValue(draft)) return;
      requested.current = seq;
      try {
        const text = await client.predictInput(session, seq, workspace);
        if (current && text && !readValue(draft)) setSuggestion({ key, text });
      } catch {
        // Suggestions are optional. Do not retry on history polling.
      }
    }, 600);
    return () => {
      current = false;
      window.removeEventListener("storage", onStorage);
      window.clearTimeout(timer);
    };
  }, [client, draft, key, session, seq, workspace]);
  return {
    text: suggestion?.key === key ? suggestion.text : "",
    dismiss: () => setSuggestion(undefined),
    canAccept: () => !readValue(draft),
  };
}
