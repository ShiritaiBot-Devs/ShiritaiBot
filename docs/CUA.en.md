# Computer use

[中文](CUA.md) · [Model-facing tool definition in Chinese](../examples/computer_use.tool.json) · [Example routes](../examples/cua.toml) · [Native entry point](../src/shiritaibot/cua/__init__.py)

In a private owner conversation in Agent mode, try “Read the current window without clicking anything.” For an action, name the window and describe an observable result. The desktop belongs to the machine running the bot. A remote service does not automatically connect to the computer that sent a chat message.

## How a request runs

The main agent discovers `computer_use` through the normal tool registry, including deferred `tool_search` and `tool_call`. [SubagentManager](../src/shiritaibot/subagent/__init__.py) schedules the work, records its status and handles cancellation. A regular turn, a private owner proactive turn or a scheduled task receives the result directly. An authorized native worker reuses its current slot so a pool of one cannot deadlock. A [long-running goal](../src/shiritaibot/agent/goals.py) gets a run ID and resumes when the result reaches its inbox.

The [runner](../src/shiritaibot/cua/runner.py) obtains a fresh observation for each step. It verifies the result before requesting further input and returns control to the caller on ambiguity, low probability, loss of access or exhausted budget. Success requires evidence. Waiting for a queued run is part of the task.

Group chats, non-owners, collaborative sessions and chat mode lack access. Workers still need the tool in their allowed set. Workspace isolation blocks the real desktop. Watch probes can notify a proactive turn but cannot operate the computer themselves.

## Tool arguments

The [stage schema](../src/shiritaibot/cua/plan.py) requires `goal`, `target` and `verify`. Each target has exactly one field. Cross-field rules and unknown properties are validated before execution.

```json
{
  "goal": "Read the visible text in the current window",
  "target": {"window": "active"},
  "verify": {"check": "observe"},
  "strategy": "dom"
}
```

```json
{
  "goal": "Click Run Sample in Native Sandbox and stop when Successful run appears",
  "target": {"window": "Native Sandbox"},
  "verify": {"check": "text", "expected": "Successful run"},
  "allow": {"actions": ["click"]},
  "max_steps": 2,
  "seconds": 45
}
```

| Field | Behavior |
| --- | --- |
| `target.window` | A unique title or title fragment focuses the matching window. Use `active` for the foreground window, or `list` with `observe` for visible titles. |
| `target.url` | Temporary Chromium profile. Only same-origin GET and HEAD to a public HTTPS site. No existing login session. Downloads and cross-site resources are restricted. |
| `verify.check` | `observe` reads, `window` focuses and verifies, `quote` extracts a visible passage and `text` checks visible text. Browser-only checks include `path` and `selected`. |
| `verify.expected` | Required for `text`, `path` and `selected`. Optional substring for `quote`. Choose a distinctive result. A condition that is already satisfied needs zero actions. |
| `verify.area`, `verify.persist` | Narrow `selected` to a row or region. Use `persist` to verify again after a browser reload. The temporary profile goes away after the call. |
| `allow.actions` | Defaults to click, scroll and wait, plus select and back in the browser. An empty list prevents input. Desktop double-click, right-click and drag require explicit inclusion. |
| `allow.fill`, `allow.hotkeys` | An authorized, non-secret single-line literal and an allowlist of desktop key chords. Include `fill` or `hotkey` when listing actions explicitly. A stage can insert the literal once. Desktop typing uses the focused field. |
| `max_steps`, `seconds` | Defaults of 12 actions and 180 seconds. Maximums of 40 and 600. Queue time and pauses count. The calling turn also has its own budget. |

## Decision and execution

[Decision](../src/shiritaibot/cua/decision.py) applies session overrides and picks the first enabled compatible model. Text choices use `cua`, then `light` and `agent`. Image input requires an image-capable model explicitly routed through `vision` or `cua`. No embedded weights or preset credentials are required. Replace provider URLs, model names and environment references in the example to suit your installation.

- `auto` uses available controls first. Missing controls, a desktop drag or a confident “none” may trigger vision.
- `dom` prohibits sending images. Browser observations use the DOM alone. On the desktop a local capture still guards against stale input. Labels, window titles and text may reach a model.
- `vision` requests one structured proposal from an image model. Qwen Chat Completions defaults to disabled thinking and caps output.
- `guided` is limited to the isolated diagnostic below.

[Candidates](../src/shiritaibot/cua/options.py) combine actions and targets into observation-local IDs. System One Choice and a text model can use the same candidates. The initial minimum selected probability is 0.60 and the minimum margin over the runner-up is 0.15. These are provisional guardrails. Neither measures task accuracy. Invalid distributions or lists above 255 choices are rejected.

The [internal visual proposal](../src/shiritaibot/cua/actions.py) accepts a single action key. A normalized point spans 0 to 1 on each axis from the current image's upper left.

```json
{"action":{"click":{"target":{"point":{"x":0.5,"y":0.25}},"button":"left","count":1}}}
```

A listed ID such as `{"action":{"choice":"k1"}}` can select an authorized chord. The model cannot supply arbitrary input text. Browser points must resolve to a unique live control. Unnamed desktop targets, canvas clicks and recognized risky actions such as sending, paying or deleting require one-time owner approval. Label-based risk detection can miss sensitive actions. Avoid unattended authentication and irreversible operations.

## Setup and limits

Run `uv sync` in the source tree. Use an installed Chromium browser, set `SHIRITAIBOT_CHROMIUM` to its executable or run `uv run playwright install chromium`. Run as a non-root user for the Linux Chromium sandbox.

The desktop needs an unlocked graphical session. Linux requires X11 and XTEST. Native Wayland is unsupported. With PyGObject and Atspi 2.0 in the system Python, Linux can read the active application's accessibility tree. Tesseract with the appropriate `eng` and `chi_sim` languages provides optional local OCR. X11 needs libxdo to type characters outside the current layout. Windows uses Win32. macOS uses Quartz and AppKit and requires Screen Recording and Accessibility permissions. Check permissions, display scaling and keyboard layouts on each target OS.

Desktop work defaults to the dangerous-tool policy. The bot allows one active computer task per instance. Pointer movement, held keys, focus and screen changes can invalidate a pending action. After a takeover or lost focus, the next window operation in the same bot process requires one-time owner approval. Sampling can miss brief key presses. Use `/stop` to stop, or `/goal pause`, `/goal resume` and `/goal clear` for long-running work. Resuming takes a new observation and discards old approvals. Input already sent cannot be withdrawn.

Images stay out of the task receipt. An enabled vision model can receive the entire target window. Task text, arguments, approvals and visible evidence may enter model requests, history or run logs. Sensitive content detection is imperfect.

## Diagnostic

After building the WebUI, the following task loads the real appearance component from an isolated browser origin. It checks the explicit pressed state and browser storage after a reload. The user's actual WebUI preference remains unchanged.

```json
{
  "goal": "Select dark explicitly in the isolated preview and verify it after reload",
  "target": {"url": "shiritai://appearance"},
  "verify": {"check": "selected", "expected": "dark", "persist": true},
  "strategy": "guided"
}
```

Use `dom` to compare text and Choice or `vision` to test visual targeting. Inspect `verified`, `untrusted_evidence`, `source`, `steps`, `reload_verified`, `failure` and `usage`. Evidence is untrusted data. Usage covers selector requests, image calls, tokens, estimated costs by currency and unpriced calls. Planning and final review are billed separately.

## References

[DeskDive v0.4.0 schemas](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L237-L306), [dispatch](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L420-L531) and [compatibility tests](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L817-L859) informed the single-key action object and normalized targets. ShiritaiBot keeps freshness checks local with pause generations, single-use references and input guards. It does not use DeskDive's daemon, overlay or local physical confirmation system.

The [public OpenAI guide](https://developers.openai.com/api/docs/guides/tools-computer-use/) describes action and observation loops. No private Skydive schema is assumed. The [TypeSafe Choice](https://docs.typesafe.ai/primitives/choice) and [confidence](https://docs.typesafe.ai/confidence) references inform selection thresholds. Box localization is outside this implementation.
