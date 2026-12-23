import { useEffect, useRef, useState } from "react";
import type { ApiClient } from "../../api/client";

export function useInputPrediction(
  client: ApiClient,
  session: string,
  seq: number | undefined,
  workspace: string | undefined,
  idle: boolean,
) {
  const requested = useRef(0);
  const [suggestion, setSuggestion] = useState<{ key: string; text: string }>();
  const key =
    idle && seq && workspace ? JSON.stringify([session, seq, workspace]) : "";
  useEffect(() => {
    setSuggestion(undefined);
    if (!key || !seq || !workspace || seq <= requested.current) return;
    let current = true;
    const timer = window.setTimeout(async () => {
      if (document.hidden) return;
      requested.current = seq;
      try {
        const text = await client.predictInput(session, seq, workspace);
        if (current && text) setSuggestion({ key, text });
      } catch {
        // Suggestions are optional. Do not retry on history polling.
      }
    }, 600);
    return () => {
      current = false;
      window.clearTimeout(timer);
    };
  }, [client, key, session, seq, workspace]);
  return {
    text: suggestion?.key === key ? suggestion.text : "",
    dismiss: () => setSuggestion(undefined),
  };
}
