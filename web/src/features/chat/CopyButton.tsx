import { useState } from "react";
import { Check, Copy } from "lucide-react";
import { useTranslation } from "react-i18next";
import { IconButton } from "../../ui/workspace";
import { useNotice } from "../../hooks/useNotice";
import { copyText } from "../../lib/clipboard";

export function CopyButton({ text, label }: { text: string; label: string }) {
  const { t } = useTranslation("chat");
  const { fail } = useNotice();
  const [copied, setCopied] = useState(false);
  async function copy() {
    try {
      await copyText(text);
      setCopied(true);
    } catch {
      fail(t("shell.copyFailed"));
    }
  }
  return (
    <IconButton
      label={copied ? t("shell.copied") : label}
      onClick={(event) => {
        event.currentTarget.focus({ preventScroll: true });
        void copy();
      }}
      onBlur={() => setCopied(false)}
    >
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </IconButton>
  );
}
