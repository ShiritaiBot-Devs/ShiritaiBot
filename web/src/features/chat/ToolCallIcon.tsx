import {
  Activity,
  BellOff,
  BellPlus,
  BellRing,
  Blocks,
  BookMarked,
  BookMinus,
  BookOpen,
  BookPlus,
  BookmarkPlus,
  Bot,
  BotMessageSquare,
  Brain,
  BrainCircuit,
  CalendarCog,
  CalendarDays,
  CalendarPlus,
  CalendarX,
  CirclePlay,
  CircleStop,
  ClipboardList,
  Clock,
  CloudUpload,
  ContactRound,
  DoorOpen,
  Download,
  Eraser,
  FileBox,
  FileCheck2,
  FileDown,
  FilePenLine,
  FileText,
  FileUp,
  Files,
  FlaskConical,
  FolderDown,
  Forward,
  GitMerge,
  GitPullRequest,
  Github,
  Globe,
  GraduationCap,
  History,
  ImagePlus,
  Images,
  Inbox,
  KeyRound,
  Library,
  ListChecks,
  ListFilter,
  ListTree,
  LogIn,
  Mail,
  MailCheck,
  MailMinus,
  MailOpen,
  Megaphone,
  MessageSquareMore,
  MessageSquareText,
  MessagesSquare,
  Network,
  NotebookTabs,
  NotebookText,
  Package,
  PackageMinus,
  PenLine,
  Plug,
  Puzzle,
  Radar,
  Rocket,
  ScrollText,
  Search,
  SearchCode,
  Send,
  Settings,
  Star,
  StarOff,
  Sticker,
  Terminal,
  TextSearch,
  Undo2,
  UserRoundMinus,
  UserRoundPlus,
  UserRoundX,
  Users,
  UsersRound,
  VolumeX,
  type LucideIcon,
} from "lucide-react";
import { useTranslation } from "react-i18next";
import type { reference } from "../../locales/reference";

type Group = keyof typeof reference.chat.tools.groups;
const icons = new Map<string, { group: Group; Icon: LucideIcon }>();

function addGroup(group: Group, tools: Record<string, LucideIcon>) {
  for (const [name, Icon] of Object.entries(tools)) {
    icons.set(name, { group, Icon });
  }
}

addGroup("workspace", {
  shell: Terminal,
  file_read: FileText,
  artifact_read: FileBox,
  update_plan: ListChecks,
});

addGroup("lookup", {
  web_search: Globe,
  history_query: History,
  email_history: Mail,
  group_context_query: MessagesSquare,
  learn_query: GraduationCap,
  learn_download: FolderDown,
});

addGroup("knowledge", {
  proactive_recall: BrainCircuit,
  memory_search: Brain,
  memory_get: NotebookText,
  memory_save: BookmarkPlus,
  memory_forget: Eraser,
  memory_resolve: GitMerge,
  kb_search: TextSearch,
  kb_read: BookOpen,
  kb_list: Library,
  kb_import: BookPlus,
  kb_delete: BookMinus,
});

addGroup("automation", {
  current_time: Clock,
  routine_list: CalendarDays,
  routine_create: CalendarPlus,
  routine_update: CalendarCog,
  routine_delete: CalendarX,
  watch_probes: Radar,
  watch_list: ListFilter,
  watch_lint: FileCheck2,
  watch_test: FlaskConical,
  watch_create: BellPlus,
  watch_update: BellRing,
  watch_delete: BellOff,
});

addGroup("agents", {
  subagent_instances: Network,
  subagent_start: CirclePlay,
  subagent_spawn: Bot,
  subagent_send: BotMessageSquare,
  subagent_list: ListTree,
  subagent_cancel: CircleStop,
  proactive_report: ClipboardList,
});

addGroup("messaging", {
  qq_message_send: Send,
  qq_message_get: MessageSquareText,
  qq_message_history: MessageSquareMore,
  qq_message_recall: Undo2,
  qq_forward_send: Forward,
  qq_forward_get: Files,
  qq_friend_list: ContactRound,
  qq_friend_delete: UserRoundMinus,
  qq_request_list: Inbox,
  qq_request_handle: MailCheck,
  qq_group_list: Users,
  qq_group_members: UsersRound,
  qq_essence_list: BookMarked,
  qq_essence_add: Star,
  qq_essence_delete: StarOff,
  qq_notice_list: MailOpen,
  qq_notice_send: Megaphone,
  qq_notice_delete: MailMinus,
  qq_group_ban: VolumeX,
  qq_group_kick: UserRoundX,
  qq_group_invite: UserRoundPlus,
  qq_file_send: FileUp,
  qq_file_download: FileDown,
  feishu_file_send: FileUp,
  meme_search: Sticker,
  meme_view: Images,
  meme_save: ImagePlus,
});

addGroup("development", {
  skill_list: NotebookTabs,
  skill_read: ScrollText,
  skill_write: FilePenLine,
  skill_update: PenLine,
  skill_install: Download,
  skill_remove: PackageMinus,
  skill_pack: Package,
  github_read: Github,
  github_write: GitPullRequest,
  github_publish: Rocket,
  github_admin: Settings,
  github_push: CloudUpload,
});

addGroup("tools", {
  tool_search: Search,
  tool_call: Blocks,
});

function extensionIcon(name: string) {
  if (name.startsWith("mcp_")) return Plug;
  if (name.endsWith("_query") || name.endsWith("_search")) return SearchCode;
  if (name.endsWith("_login")) return LogIn;
  if (name.endsWith("_verify_sms")) return KeyRound;
  if (name.endsWith("_join_room")) return DoorOpen;
  if (name.endsWith("_status")) return Activity;
  return Puzzle;
}

export function ToolCallIcon({ name }: { name: string }) {
  const { t } = useTranslation("chat");
  const { group, Icon } = icons.get(name) ?? {
    group: "tools",
    Icon: extensionIcon(name),
  };
  const label = t(`tools.groups.${group}`);
  return (
    <Icon size={16} data-tool-group={group} role="img" aria-label={label}>
      <title>{label}</title>
    </Icon>
  );
}
