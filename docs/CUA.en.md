# Computer use

[简体中文](CUA.md) · [Tool schema](../examples/computer_use.tool.json) · [Route configuration](../examples/cua.toml) · [Native entry point](../src/shiritaibot/cua/__init__.py) · [Design and test handoff (Chinese)](CUA-HANDOFF.md)

In a private Agent conversation, try “List the controls in Calculator without taking a screenshot” or “Use Calculator to add 7 and 5 and check the displayed result.” The deferred `computer_use` tool uses the existing registry, approvals, subagent scheduler and monitor. Each call handles a verifiable stage or a bounded workflow. The desktop belongs to the computer running the bot. A remote server has no automatic access to the device sending the message.

## Installation

Run `uv run shiritaibot run --extra cua --home data` from source. To prepare dependencies only, run `uv run shiritaibot sync --extra cua --home data`. Keep `--extra cua` on subsequent starts and repeat `--extra` for other groups. Applications embedding the package directly can use `uv sync --extra cua`. Other deployments may omit the group. No bundled model or API key is required.

| Surface | Requirements and limitations |
| --- | --- |
| Browser | Install a Chromium-based browser, set `SHIRITAIBOT_CHROMIUM` or run `uv run --extra cua playwright install chromium`. A non-root Linux account enables the Chromium sandbox. The temporary profile forwards only GET and HEAD to the pinned public HTTPS origin. No bot credentials, original cookies or system proxy are forwarded. Cross-origin redirects, downloads, popups, WebSockets and private networks are blocked. Login flows, cross-origin dependencies and iframes may be unavailable. |
| Linux desktop | Use an unlocked X11 session with XTEST. Native Wayland is unsupported. `/usr/bin/python3` should have PyGObject and Atspi 2.0. The target app must expose accessibility data. For approved local OCR install Tesseract with `eng` and `chi_sim`. Characters missing from the current layout temporarily use unassigned keycodes, restored on exit or cancellation. |
| Windows and macOS | **No validation on physical devices yet.** Windows uses UI Automation and Win32. macOS uses AX and Quartz, requiring Accessibility and, for screenshots, Screen Recording. Start with read-only checks of the app, scaling and input method. |

On Linux, the optional system `python3-dbus` package speeds up batched AT-SPI queries. The reader can fall back to Gio. Incomplete batches need a fresh read. The reader checks the process, window and client area even for a background inspection. GTK shadow margins affect geometry matching only.

For windows without controls, `SHIRITAIBOT_CUA_OCR=auto` prefers Tesseract for dense text. For sparse or stylized labels, start with `uv run shiritaibot run --extra cua --extra cua-ocr --home data`. Keep both extras when syncing dependencies or restarting the managed runtime. This package supplies its own CPU models. The tool never downloads models at runtime. Set the variable to `tesseract` or `rapidocr` to choose a backend. If RapidOCR is unavailable or finds nothing, the reader tries Tesseract. Small crops and field readback still need Tesseract.

## Access and safety

- Only the owner has built-in access. Administrators can separately grant `computer_use:browser` for disposable browsers and `computer_use:desktop` for reading and controlling the host desktop to trusted users or roles on the existing permissions page. User rules take priority over role rules. Within either layer, the specific scope takes priority over the legacy `computer_use` and `computer` rules. Grant just the browser scope for public browsing.
- Group, collaborative, interjection and regular chat contexts cannot use the tool. Workspace isolation blocks real desktops. Native workers are also subject to their allowlist and read-only restrictions. Watch probes cannot invoke the tool. The registry checks the requested surface and rechecks identity, authorization and policy at runtime.
- Listing windows and inspecting titles in an interactive owner session use normal risk. Reading desktop content, acting on the desktop and possible image uploads use dangerous risk. Direct, interactive owner requests skip duplicate review only when the tool call and the specific proposed action both resolve to allow. This includes forwarding, sending, payments, deletion and coordinate actions. Set the applicable session policy to manual to require review. One-time approvals do not become standing permission. Background jobs, goals, delegated workers and other users still require individual review for flagged actions.
- You can approve on the same desktop. The executor waits for the mouse and keys to settle, reactivates the same window and checks its target again. Losing focus while inspecting a window does not block the next call. A physical takeover stops the current attempt. A fresh message from the same owner in the same conversation can start a new task under its regular policy. Replays, background jobs and other sessions still require confirmation to resume input. A shell or new delegation after desktop observation in the same turn requires human review. Never bypass a denial or takeover.
- Screenshots remain in memory. Set `SHIRITAIBOT_CUA_NO_SCREENSHOTS=1` to prohibit CUA captures. Titles, task descriptions, text changes, controls, approved input and evidence can still appear in requests and logs. Sensitive-field checks cannot detect every secret.

Entry approval happens before queueing and holds no running slot or desktop lease. An owner who wants to skip repeated desktop confirmations can explicitly allow tool `computer_use` with action prefix `computer:desktop` in the relevant execution policy. This covers screen reading and input, including actions with external consequences. Session overrides and denials still apply. Window binding, capture restrictions, secret checks, takeover and workspace isolation remain in force. On a Linux desktop, `notify-send` can alert the owner to a WebUI approval without taking focus or exposing the window contents.

## Windows and dialogs

- A named target binds to a native handle and process for the turn. Updates to unrelated rows need not invalidate a decision. The executor checks identity, focus, new dialogs and native hits before input, and recomputes the position of a tracked row when it moves.
- For a single chain of nested dialogs, `scope=dialog` restricts the text, controls and hits to the innermost dialog. Privacy checks still cover the whole window. Unordered sibling dialogs stop the operation. A workflow encountering a modal returns control to the planner.
- Repeated, equally sized, non-overlapping clickable rows can expose two native text lines as a `control` and an `area`. Use the complete subtitle to distinguish matching names. Ask the user when the choice remains ambiguous. Position, order, similar labels and `sender_hint` cannot establish identity on their own.
- The main model plans and verifies. Exact targets resolve locally. In a desktop workflow, `choose` passes only the short list of alternatives to the selector. Older inventories are folded at turn boundaries. The original history remains stored. Use a named `control`, `actions=["right_click"]` and `transition` to open a context menu. The executor can wait for a delayed popup without repeating input. A transition alone does not establish delivery.

For interactive owner requests limited to GUI tasks with a named window and an existing allow policy, Linux can passively collect native controls before planning. An explicit request such as “allow local screen reading” also permits local recognition on an already active window without native content. Previews never activate windows. The model receives untrusted observations. Previous layouts cannot authorize input in a new turn.

## Planning verifiable stages

[Plan](../src/shiritaibot/cua/plan.py) requires `goal`, `target` and `verify`. Use exactly one destination. Use `window` for a unique title fragment, `url` for a public HTTPS page in the isolated browser, or `open_url` with `verify.check=launch` for the default browser. The latter requires an interactive owner and desktop access. The browser may have an active login. A `launch_accepted` receipt proves only that the system accepted the request. `active` refers to the foreground window. Use `list` only with `observe`. These calls demonstrate four stages in a synthetic contacts app. Inspect each receipt before continuing.

```json
{"goal":"Inspect available controls","target":{"window":"Contacts Lab"},"verify":{"check":"controls"}}
```

```json
{"goal":"Search for Jules","target":{"window":"Contacts Lab"},"allow":{"control":"Search contacts","fill":"Jules"},"verify":{"check":"field","expected":"Jules"}}
```

```json
{"goal":"Open the exact contact and verify the new header","target":{"window":"Contacts Lab"},"allow":{"control":"Jules"},"verify":{"check":"transition","expected":"Chat with Jules"}}
```

```json
{"goal":"Enter a draft only","target":{"window":"Contacts Lab"},"allow":{"require_text":"Chat with Jules","control":"Message","fill":"test"},"verify":{"check":"field","expected":"test"}}
```

Copy just the control value from each JSON line in controls or the untrusted_controls returned by observe. For a unique native name, `allow.control` enables local resolution without another model call. Missing, duplicate and truncated inventories stop the operation. Omit `actions` to focus and fill an empty desktop editor automatically. Explicit `actions=["fill"]` permits typing only. `require_text` requires an exact visible line or title at every step. A draft confirms only the text entered.

| Check | Evidence |
| --- | --- |
| `observe`, `window`, `controls` | Use observe once for a known window’s title, text and controls. Use window for the title alone, with optional exact expected. Omit `allow`. Filter controls with `expected` or `area`. |
| `changes` | Read-only additions, removals and movement. Filter events with `expected`. No matching event yields `unverified`. |
| `watch` | Read-only semantic matching. Describe the event in `expected`. The model selects historical evidence. Recheck the current state before taking action. |
| `launch` | Check that the system accepted a request to open the default browser. |
| `transition` | Click the named control once and inspect new content. Set `expected` to require a specific result. Without it, inspect the returned change before claiming success. |
| `text`, `control`, `selected`, `field`, `path` | Require `expected` for an independent visible line after input, one enabled widget, selection, the complete focused desktop editor value or a web path. Use `area` for widget checks. OCR cannot prove widget state. `already_satisfied=true` means the check passed before input. |
| `quote`, `persist` | Select and recheck a visible passage, or reload and recheck a temporary browser page. |

For a single `native` or `dom` desktop `text` check without `allow`, the tool searches visible text in the window or region once, including text inside widgets such as timestamps. A miss returns `unverified` without model calls, clicks or scrolling. To act first, supply `allow.control` or `allow.actions`. A postcondition still requires an independent line.

A named row can own a nested click handler. Binding requires a unique direct child, identical bounds, matching two-line captions and live hits on both nodes. A button inside the row retains its own action. After typing has ended, a single-line field can change width only for a read-only echo check with unchanged identity, position, height, focus and exact value.

On a pane or dialog change, `untrusted_view_text` can include new captions and live status hints. It never satisfies a check on its own. When a dialog closes only live hints are added, so previously visible details do not look like a new result. Cross-check the target, time and content.

For other actions the defaults include click, scroll and wait, plus select and back on the web. Explicit lists must agree with `fill` and `hotkeys`. Only the authorized non-sensitive single line and allowlisted shortcuts are available. Double-click, right-click and drag require explicit opt-in. Drag requires vision. `allow.actions=["wait"]` watches a known condition locally. The default budget is 12 steps and 180 seconds, with maxima of 40 steps and 600 seconds. Session limits also apply.

## Locating controls and running short workflows

Prefer an existing authorized application tool, API, MCP or CLI when it covers the task. For GUI work, inspect `controls` or use `locate` with an exact name.

```json
{"goal":"Check the label source","target":{"window":"Workspace"},"verify":{"check":"locate","expected":"Preview"}}
```

The read-only result reports `target_kind`. A `control` has a name, a `descendant` gets its name from a unique caption in its own subtree, a `native_label` is OS text, and an `ocr_label` comes from local recognition. A text match alone does not establish clickability. Narrow the search with `region` or specify the exact group in `allow.area`.

When a native snapshot is available, `controls` and `locate` include `coverage` counts for the requested region before name filtering. The `named` count includes `disabled_named` and `derived_names`. Separate fields count `unnamed` controls and web `canvas` elements. For full views with named controls, `named_by_region` counts their centers in five overlapping crops. Do not add these counts together. For empty areas check native labels or application interfaces. Missing items are inconclusive when `incomplete=true`. These counts never grant permission to click.

On Linux, a named native read can match the inactive application by PID, title and geometry without raising the window. Streaming and input still check the foreground window. If native_status is app_not_registered, check that the application has joined AT-SPI. Some Electron apps require a restart with `--force-renderer-accessibility` after enabling accessibility.

The default path uses no pixels. For one desktop click, explicitly set `allow.control` and `allow.click_label=true` to permit a unique native text hit when the named control is absent. With screenshot permission, `strategy=dom` or `auto` enables local OCR for this lookup and desktop `locate`, even if the app exports some controls. Recognition covers the chosen region or the entire target window by default. These lookups send no image to a model. Only a narrow set of exact navigation labels such as Search can reuse an existing grant in an interactive owner transition on a named window. Other inferred targets are evaluated under the action policy. Ambiguity, conflicting widgets, truncation or occlusion stop the action. Never infer editability, selection or identity from OCR.

Use a single `workflow` for known steps in one window or same-origin page. Replace these example labels and conditions with observed ones.

```json
{
  "goal": "Choose a view and verify the preview",
  "target": {"window": "Workspace"},
  "workflow": [
    {"op": "click", "control": "View", "until": {"check": "control", "expected": "Compact"}},
    {"op": "choose", "question": "Which view suits comparing many rows?", "choices": ["Compact", "Spacious"], "until": {"check": "control", "expected": "Preview"}},
    {"op": "click", "control": "Preview", "require_text": "Workspace"}
  ],
  "verify": {"check": "text", "expected": "Preview ready"}
}
```

- Supply 1 to 12 `native` steps. Omit `allow` and `persist`. Use top-level `verify` for the last step and `until` for earlier ones. A desktop `fill` can omit `until` to verify the full value of the same editor. Check `text`, `control`, `selected`, `field` after a desktop fill, or a web `path`. Use evidence that distinguishes the new state. Satisfied checks skip input.
- Name an exact `control` for `click` and `fill`. Supply the single-line `fill` literal for an empty editor. Automatic focus and typing each count as an input. Use `require_text` for a stable title or independent line that remains visible throughout a fill. Use `wait` for observation only. Use `choose` for a bounded decision. Supply a `question` and 2 to 12 exact names in `choices`. Only visible, enabled matches can be chosen.
- All steps share a grant scope, one lease, `max_steps` and `seconds`. Flagged actions use the session policy described above. Each wait for a target or result gets `wait_ms` from 100 to 15000, default 2400. An issued action is never replayed while awaiting evidence. Modals, focus changes, stale decisions or verification failures abort the workflow. The receipt gives verified `workflow.checkpoints` with input counts, revisions and relative milliseconds, plus a one-based `stopped_at` on failure. If `outcome_unknown=true`, check for side effects before proceeding. Never replay automatically. A closed temporary browser cannot restore its page.

- Search and open with a desktop `fill` followed immediately by a final `pick` and top-level `transition`. Only consider new matching rows after reading the query back from the same editor. When the query and a separate badge identify the target, supply `category` for a unique local match. Otherwise ask a `question` about up to 12 candidates. System One requires probability of at least 0.85 and a lead of 0.40 for this selection. Stop on changing candidates, missing stable identities or unresolved duplicate labels. Check the resulting title before further actions.
- An on-screen keypad with stable identifiers, six or more distinct alphanumeric keys and one focused empty editor can use multiple single-character `click` steps with a final `transition`. Omitting intermediate `until` checks enables exact prefix readback after each key. Changes to the keypad or editor, prefix mismatches and an unreadable result stop the sequence.
- With local screen reading allowed on a named desktop window, a `dom` workflow supports full-window `click` and `wait` only. Use independent exact `text` lines between steps. The last step can use `transition`. Resolve the target again at each step. A read-only `observe` can specify `verify.wait_ms` up to 15000 ms. Loading indicators allow the executor to coalesce intermediate frames within the remaining budget.
- For a single read of a named window the tool can infer an omitted `goal=observe`. When `loading=true`, report the reading or delay another observation if needed. After a label click, the executor samples changes locally and does not treat loading progress alone as successful navigation.
- Local recognition can return `untrusted_layout` and `untrusted_visual_hints`. OpenCV can identify shapes when installed. A checkmark gives no evidence about the effect of clicking it. Single named-window icon clicks require two readings at the same location and another check before input. With no widgets, interactive owners can fill an empty editor once using `@caret-…` or `@hint-…`. Validate the placeholder, blinking caret and full value after typing. Never replay an unconfirmed input.
- Use `finish=true` only when the final action meets the whole request. A small set of verified facts can return a direct receipt. Other tasks go back to the planner. The turn reports main model time in `model_elapsed_ms` and total processing time in `elapsed_ms`. Tool-level `usage.inference_ms` counts only model calls inside the tool.

## Continuous observation, zoom and routing

```json
{"goal":"Watch changes to the Report control without input","target":{"window":"Reports"},"verify":{"check":"changes","expected":"Report"},"region":"top_left","max_steps":12}
```

```json
{"goal":"Find the export failure notice","target":{"window":"Reports"},"verify":{"check":"watch","expected":"First appearance of an export failure caused by insufficient storage"},"max_steps":15}
```

Use `changes` for local literal filtering. For semantic matching, `watch` samples up to `max_steps` times with no model traffic on an unchanged screen. It can dispatch on the first change, halfway through sampling and at the end, up to three batches per stage. Sampling continues during each text or Choice request, with only one in flight. The buffer keeps the latest 16 pending events. Overflow sets `truncated` and increments `stream.evicted_events`. The revision, elapsed milliseconds and evidence come from the local observer. A `verified` result means the model selected an observed event. Its interpretation can still be wrong. An old event never authorizes input.

The [stage stream](../src/shiritaibot/cua/stream.py) retains three recent changes, with up to four entries per category. Only the current observation can authorize input. A `changes` query samples up to `max_steps` times after the first observation and can return early on a filter match. Browser DOM, input and scroll notifications are coalesced with periodic layout checks. Browser mutation observers and desktop AT-SPI, WinEvent or AX notifications wake the reader during inference. These signals carry no content. When notifications are unavailable or missed, timed rechecks run at about 200 ms for the desktop and 400 ms for OCR, plus read time. The browser also checks layout periodically. The receipt counts signals and timer reads in `stream.notifications` and `stream.timer_reads`. A changed view cancels a pending proposal. A burst must settle before the next model call. Persistent churn returns control. Short-lived content may be missed. This is bounded observation with no continuous video upload.

For a desktop application with partial accessibility, select a non-full `region` with `changes` or `watch`. With permission, `dom` or `auto` can use local OCR where that region lacks native controls and labels. The driver captures the target window in memory and sends only a crop to local recognition. A pixel check skips recognition when there is no substantial change. A `+ocr` suffix on `source` identifies mixed observations. Compare `usage.captures` and `usage.ocr_reads` to distinguish capture and recognition. The default `native` strategy and the global screenshot ban both prevent this fallback.

A desktop focus notification during text entry stops subsequent keystrokes, even within the same window. Already dispatched characters may remain. OS notifications can be delayed or absent. Changes to native editor values are reported as `updated` with the control name only. The model receives bounded event batches. Data cannot be inserted into a request already in flight. There is no live audio or video model connection.

- The default `native` path reads the DOM, open shadow roots or OS accessibility data without screenshots. `dom` permits local desktop OCR. With permission, `auto` may fall back to a visual decision and `vision` selects it directly. `guided` is reserved for the diagnostic below.
- [Routing](../src/shiritaibot/cua/decision.py) respects session overrides. With no usable `cua` route, the actual calling agent handles decisions, including session overrides and failover. A text-only caller can use native data and local recognition. A visual request stops if that caller cannot process images. With an explicit `cua` route, the first eligible model handles bounded choices. Image requests then use an image-capable model from `vision` or `cua`. Text models and System One Choice get ordered changes, current choices and recent actions. Streaming responses must form one completely validated action before input.
- The [candidate builder](../src/shiritaibot/cua/options.py) supports up to 512 controls. Text Choice over 255 entries uses group nominations and a final selection with original IDs. A complete probability distribution, winning probability of at least 0.60 and lead of at least 0.15 are required. Confidence is recorded separately. Ambiguity, low probability, excess payload and repeated ineffective actions stop execution.
- Use `region` to restrict targets to one of four corners or the center. Crowded lists or OCR can offer one non-input `zoom_*` action followed by a fresh observation. Window-wide identity and completion checks can still apply. Experimental image Choice can receive a chronological pair of distinct authorized crops. Generative image models propose a single [desktop_act](../src/shiritaibot/cua/actions.py). Coordinates in the 0–1 range map from crop to window. Browser points must hit a unique live control.

## Scheduling and stopping

[SubagentManager](../src/shiritaibot/subagent/__init__.py) owns admission and running slots. [Long-term goals](../src/shiritaibot/agent/goals.py) wait for a complete receipt after receiving a task ID. Direct callers await results. Each browser has a separate profile. Only one desktop stage can run in this bot instance.

```mermaid
stateDiagram-v2
    [*] --> Queued
    Queued --> Running
    Running --> Approval
    Approval --> Running
    Queued --> Paused
    Running --> Paused
    Approval --> Paused
    Paused --> Queued
    Running --> Completed
    Running --> Failed
    Queued --> Timeout
    Running --> Timeout
    Approval --> Timeout
    Queued --> Cancelled
    Running --> Cancelled
    Approval --> Cancelled
    Paused --> Cancelled
```

| State | Resources and transitions |
| --- | --- |
| Queued | Counts toward the task cap with no slot or desktop lease. Waiting uses the stage budget. |
| Running or awaiting approval | Holds a slot and surface. An action review blocks input and pauses the stage timer. The review and overall turn deadlines still apply. Denial, revocation or timeout stops the operation. |
| `/goal pause` | Closes the input gate, withdraws pending decisions and approvals, closes the browser or native reader, releases the slot and desktop, and freezes the stage budget. The bounded task record remains. Potentially dispatched actions and prior steps in a discarded browser profile return `interrupted` to prevent replay. |
| `/goal resume` | Queues again and checks permissions, window identity and current content. Old approvals expire. Ordinary subagents keep their independent lifecycle. An inline GUI call borrowing an ordinary worker slot ends on pause. |
| Completion, failure, timeout, `/stop` or `/goal clear` | Closes resources, cancels pending requests and releases the slot. A cancelled result cannot wake a cleared goal. Unfinished stages are marked interrupted after restart. |

## Diagnostic

Build the WebUI first. This deterministic diagnostic tests the real appearance component in an isolated profile and verifies selection, storage and reload. Existing preferences remain untouched. Change the strategy to `native` to test model decisions.

```json
{"goal":"Switch to dark and verify after reload","target":{"url":"shiritai://appearance"},"verify":{"check":"selected","expected":"dark","persist":true},"strategy":"guided"}
```

Review `verified`, `source`, `steps`, `untrusted_evidence`, `untrusted_changes`, `failure` and `stop_cause`. Treat evidence as data. `stream` counts samples, revisions, discarded decisions, coalesced changes and zooms. `usage` records elapsed and paused time, model calls, tokens, captures, native reads and estimated cost. Unpriced calls count toward `unpriced`. Planning and review have separate costs. Cancelled requests may still incur provider charges.

## References

[DeskDive v0.4.0 schemas](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L237-L306), [dispatch](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L420-L531) and [compatibility tests](https://github.com/lymvista/DeskDive/blob/v0.4.0/src/mcp.rs#L817-L859) informed the single-key action object and normalized targets. ShiritaiBot keeps freshness checks local with pause generations, single-use references and input guards. It does not use DeskDive's daemon, overlay or local physical confirmation system.

The [public OpenAI guide](https://developers.openai.com/api/docs/guides/tools-computer-use/) describes action and observation loops. No private Skydive schema is assumed. The [TypeSafe Choice](https://docs.typesafe.ai/primitives/choice) and [confidence](https://docs.typesafe.ai/confidence) references inform selection thresholds. Box localization is outside this implementation.
