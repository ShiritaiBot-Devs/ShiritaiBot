import { useId, useState } from "react";
import { AlertCircle, Check, ChevronRight, Loader2 } from "lucide-react";
import { Collapse } from "../../ui/Collapse";
import { useTranslation } from "react-i18next";
import { stdoutDiff } from "../../lib/shellDiff";
import { toolFailure, type ToolItem } from "../../lib/timeline";
import { CopyButton } from "./CopyButton";
import { ShellDiff } from "./ShellDiff";
import { ToolCallIcon } from "./ToolCallIcon";

function parsed(text?: string): unknown {
  if (!text) return "";
  try {
    return JSON.parse(text);
  } catch {
    return text;
  }
}
function object(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
function pretty(value: unknown) {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}
export function ToolCallRow({ item: { call, result } }: { item: ToolItem }) {
  const { t, i18n } = useTranslation("chat");
  const [open, setOpen] = useState(false);
  const [visited, setVisited] = useState(false);
  const panel = useId();
  const shell = call.function.name === "shell";
  const args = parsed(call.function.arguments);
  const fields = object(args);
  const resultValue = parsed(result?.content);
  const payload = object(resultValue);
  const output = result?._shell_output ?? payload;
  const exit = output.exit_code;
  const failed =
    toolFailure(result) || (shell && typeof exit === "number" && exit !== 0);
  const status = !result ? "running" : failed ? "failed" : "done";
  const Status = !result ? Loader2 : failed ? AlertCircle : Check;
  const summary =
    shell && typeof fields.command === "string"
      ? fields.command
      : Object.entries(fields)
          .map(
            ([key, value]) =>
              key +
              "=" +
              (typeof value === "string" ? value : JSON.stringify(value)),
          )
          .join(" · ") || pretty(args);
  const elapsed = result?._tool_elapsed_ms;
  const statusLabel = t(`tools.${status}`);
  const transcript =
    visited && shell
      ? [
          "$ " + summary,
          output.stdout,
          output.stderr,
          payload.error,
          exit === undefined && !payload.error
            ? (payload.preview ?? result?.content)
            : "",
        ]
          .filter((value) => typeof value === "string" && value)
          .join("\n")
      : "";
  const patches =
    visited && shell
      ? result?._file_diffs?.length
        ? result._file_diffs
        : stdoutDiff(typeof output.stdout === "string" ? output.stdout : "")
      : [];
  return (
    <div className="thread-tool">
      <button
        className="thread-tool-toggle"
        type="button"
        title={summary}
        aria-expanded={open}
        aria-controls={panel}
        onClick={() => {
          setVisited(true);
          setOpen(!open);
        }}
      >
        <ChevronRight className="work-chevron" size={12} />
        <ToolCallIcon name={call.function.name} />
        <strong>{shell ? "Shell" : call.function.name}</strong>
        <code>{summary || t("tools.noArgs")}</code>
        {elapsed !== undefined && (
          <small>
            {new Intl.NumberFormat(i18n.language, {
              style: "unit",
              unit: "second",
              unitDisplay: "narrow",
              maximumFractionDigits: 2,
            }).format(elapsed / 1000)}
          </small>
        )}
        <Status
          size={14}
          data-status={status}
          aria-label={statusLabel}
          role="img"
        >
          <title>{statusLabel}</title>
        </Status>
      </button>
      <Collapse open={open} id={panel}>
        {visited && (
          <div className="thread-tool-body">
            {shell ? (
              <>
                <div className="thread-code">
                  <div className="thread-code-head">
                    <span>Shell</span>
                    <CopyButton text={transcript} label={t("shell.copyAll")} />
                  </div>
                  <pre tabIndex={0}>{transcript}</pre>
                  {typeof exit === "number" && (
                    <small>{t("shell.exitCode", { code: exit })}</small>
                  )}
                  {output.truncated === true && (
                    <small>{t("shell.outputTruncated")}</small>
                  )}
                </div>
                {patches.map((file, index) => (
                  <ShellDiff key={file.path + index} file={file} />
                ))}
              </>
            ) : (
              <>
                <small>{t("tools.args")}</small>
                <pre>{pretty(args)}</pre>
                {result && (
                  <>
                    <small>{t("tools.result")}</small>
                    <pre>{pretty(resultValue)}</pre>
                  </>
                )}
              </>
            )}
          </div>
        )}
      </Collapse>
    </div>
  );
}
