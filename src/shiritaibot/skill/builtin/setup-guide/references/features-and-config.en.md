# ShiritaiBot Features & Configuration Reference

Consult this reference on demand during `setup-guide` so feature descriptions, slash commands, and WebUI paths stay accurate.

## 1. Feature & Configuration Map

| Module | Best for | Direct in chat | Exact WebUI path |
| --- | --- | --- | --- |
| **Persona, names & multi-persona** | Customizing personality, how the bot addresses you, wake words, and switching personas per context | `/personas` to list, `/persona <id>` to switch, `/persona default` to reset | `Settings → Persona and interaction` (`Identity` / `Chat` tabs) |
| **Chat / Work mode** | Casual chatting vs. full tool-assisted work | `/mode` to inspect or switch the current session | `Settings → Persona and interaction` (`Chat` tab) |
| **Proactive engine & quiet hours** | Event triage (drop / archive / notify), do-not-disturb windows, proactive emotional check-ins | `proactive_recall` to inspect proactive memories | `Settings → Persona and interaction → Initiative`; sidebar `Monitor → Events` |
| **Group awareness & Heartflow** | Understanding group context and optional passive interjections / Heartflow | Interact in groups per session policy | `Settings → Persona and interaction → Groups` |
| **Long-term memory** | Remembering owner habits, people, project facts, and events across isolated memory profiles | `memory_save` / `memory_search` / `memory_forget`; `/memory` | Sidebar `Library → Long-term Memory`; settings at `Settings → Long-term memory` |
| **Routines, courses & reminders** | To-dos, events, class timetables (silent by default), one-off reminders, recurring cron jobs | `routine_create` / `routine_list` / `routine_update` / `routine_delete` | Sidebar `Routines` |
| **Conditional watches (`watch`)** | Monitoring processes, GitHub CI, web pages, prices, or APIs and reporting only when matched | `watch_probes` / `watch_test` / `watch_create` / `watch_update` / `watch_delete` (with `watch` skill) | Sidebar `Monitor` for events and logs |
| **Long-horizon `/goal` & context budget** | Autonomous multi-turn goal execution; inspecting and managing context token usage | `/goal <objective>`, `/context`, `/stop` | `Settings → Persona and interaction → Chat` (context strategy & compression model) |
| **Knowledge base** | Indexing reference files (txt, md, pdf, docx, xlsx, pptx, etc.) with hybrid keyword + embedding search | Send files directly in DM to ingest; automatic retrieval in chat | Sidebar `Library → Knowledge Base`; bindings at `Settings → Knowledge base` |
| **Skills** | Turning recurring workflows into reusable manuals or installing `.skill` packages | `skill_list` / `skill_read` / `skill_write` / `skill_update` / `skill_pack`; send `.skill` in DM to install | `Settings → Tools and permissions → Skills` |
| **Subagents** | Delegating to built-in subagents or local CLIs (Codex, Claude Code, DeepSeek Harness, Antigravity CLI `agy`, generic CLI) | `subagent_instances` / `subagent_start` / `subagent_spawn` / `subagent_list` / `subagent_cancel`; `/tasks` | `Settings → Subagents`; run history at `Monitor → Subagents` |
| **Tool permissions & MCP** | Risk-based auto-allow / approval policies; connecting stdio or Streamable HTTP MCP servers | `/tools`, `/permissions`, `/approve`, `/deny`, `/grants` | `Settings → Tools and permissions` (`Tools` / `MCP` / `Skills`); queue at `Monitor → Approvals` |
| **Web search** | Looking up live news, docs, prices, or references | `web_search` activates automatically once a provider key is saved | `Settings → Web search` (Tavily, SerpAPI, DeepSeek Search, etc.) |
| **Stickers** | Auto-collecting and sending stickers in conversation | Works automatically once enabled | Sidebar `Library → Stickers`; rules at `Settings → Sticker rules` |
| **Models & routing** | Primary/fallback models and per-task routing (chat, light/compression, vision, embedding, decision) | `/models` to list, `/model <id>` to switch for the current session | `Settings → Models and routing` |
| **Channels** | Connecting OneBot V11 (QQ), QQ Official Bot, or Feishu | `/id` to inspect current session and actor IDs | `Settings → Channels` |
| **Plugins & extensions** | Adding tools, commands, or proactive event sources (ZIP / GitHub install, hot reload) | Use plugin tools/commands; build new ones with `shiritai-plugin-dev` | `Settings → Plugins and extensions` |
| **General, language & system** | Bot/UI language, desktop options, `/help` style, update checks, config export/import | `/lang` for per-session language; `/status` | `Settings → General`, `Settings → Appearance`, `Settings → System` |

## 2. Recommended Presets by Habit Profile

Mix and match based on the owner's answers:

### 1. Developer / Engineer
- **Top features**: Subagents (local Codex / Claude Code / `agy`), `/goal` long-horizon runs, conditional watches (CI / processes), MCP servers, web search.
- **Set up in chat**:
  - `memory_save`: Primary tech stack, repo conventions, preferred conciseness.
  - `watch_create`: First GitHub CI or long-running build/training process watch.
- **Top WebUI tweaks**:
  1. `Settings → Models and routing`: Strong coding/reasoning model as primary; fast/cheap model on the light route for compression and triage.
  2. `Settings → Subagents`: Add local CLI coding agents or a read-only built-in research subagent.
  3. `Settings → Tools and permissions`: Keep `dangerous` tools (like `shell`) gated by approval or session grants.

### 2. Student / Researcher
- **Top features**: Schedule & silent class timetable, Knowledge Base (papers/notes hybrid search), web search, deadline reminders.
- **Set up in chat**:
  - `memory_save`: Field of study, daily schedule, preferred paper-summary format.
  - `routine_create`: Add recurring courses (as course entries so they stay silent) and key deadlines.
  - Explain sending PDFs/notes in DM to index into the knowledge base.
- **Top WebUI tweaks**:
  1. `Settings → Knowledge base`: Create per-subject collections, bind sessions, and configure an embedding model.
  2. `Settings → Web search`: Configure a search provider for fact-checking and literature lookups.
  3. `Settings → Persona and interaction → Initiative`: Configure class and sleep quiet hours.

### 3. Office / Productivity Manager
- **Top features**: Feishu integration, proactive triage & quiet hours, automatic schedule/to-do capture, weekly-report Skills, Knowledge Base for SOPs/docs.
- **Set up in chat**:
  - `memory_save`: Role, preferred report format, weekday/weekend rhythm, communication style (e.g., bottom-line-up-front).
  - `routine_create`: Weekday morning briefing (e.g., 08:50) or Friday afternoon weekly-report reminder.
  - Offer to turn recurring report formats into a dedicated Skill.
- **Top WebUI tweaks**:
  1. `Settings → Channels`: Connect Feishu or primary messaging channel.
  2. `Settings → Persona and interaction → Initiative`: Set weekday notifications and evening/weekend quiet hours.
  3. `Settings → Models and routing`: Configure a fallback model for reliability.

### 4. Companion / Group Chat
- **Top features**: Custom persona & multi-persona switching, Chat / Work separation, group awareness & Heartflow, proactive check-ins, sticker auto-collection.
- **Set up in chat**:
  - `memory_save`: Preferred nickname, hobbies, boundaries, sleep schedule.
  - Show `/persona` switching and `/mode` toggling between casual chat and work.
- **Top WebUI tweaks**:
  1. `Settings → Persona and interaction`: Refine base persona and address; optionally add a separate work persona.
  2. `Settings → Persona and interaction → Groups`: Tune group awareness and Heartflow interjection frequency.
  3. `Settings → Sticker rules`: Enable sticker auto-collection and adjust usage frequency.

## 3. Handy Slash Commands

Introduce only the 3–4 most relevant commands:

- `/help`: Show available commands in the current session
- `/mode`: Toggle between Chat (lightweight) and Work/Agent (full tools)
- `/persona` / `/personas`: List and switch persona for the current session
- `/model` / `/models`: List and switch model for the current session
- `/goal <objective>`: Start an autonomous multi-turn goal run
- `/context`: Inspect current context token usage and breakdown
- `/compact`: Summarize completed turns in the current session immediately. Users can compact their own private chats. Only the owner can compact a group chat.
- `/memory`: View long-term memory status (owner DM)
- `/tasks`: View running subagent tasks (owner DM)
- `/permissions` / `/tools`: Check current session permissions and available tools
- Owners and admins manage tool access with `/access <user ID> <tool or group> on|off|inherit`. Users can find their ID with `/id`.
- Use `/permissions` (alias `/permission`) for your approval preferences. In groups and private chats, `/permissions preset full_access` skips approvals for authorized tools. Use `/permissions preset balanced` for the balanced preset. A group change affects only you in that group. Use `/permissions reset` to inherit again. Session mode and workspace isolation still apply.
- `/lang`: Override language for the current session
- `/new` (aliases `/clear` and `/reset`): Start a new context in your own private chat and keep chat history and long-term memory. Only the owner can reset a group chat.
- `/stop`: Stop the current run.

## 4. Configuration Boundaries

- **Do not invent config-editing tools**: ShiritaiBot has no built-in tool to directly edit global WebUI settings; guide the owner to WebUI for model keys, channel tokens, permissions, model routing, and persona prompts.
- **Never ask for secrets in chat**: Always direct API keys, adapter tokens, and admin tokens to WebUI (where they are stored encrypted).
- **Confirm before saving memories**: Summarize the preferences you plan to record with `memory_save` and get the owner's okay first.
