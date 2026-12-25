"""GitHub plugin: the agent manages a dedicated bot account through risk-tiered tools.

The token never leaves this process: API calls use it directly, and pushes run git from a
plugin-owned mirror instead of the model-controlled workspace repository. Shell and subagent
processes only receive the commit identity (GIT_AUTHOR_* / GIT_COMMITTER_*). With co_author
enabled, shell `git commit` calls get a Co-authored-by trailer, subagents are asked to add it,
and pr_merge appends it to the merge commit message.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import re
import shlex
from pathlib import Path
from urllib.parse import quote

import httpx

from shiritaibot.api import Plugin, PublicError, check_proxy, hook, run_process, schema
from shiritaibot.auth.access import account_default
from shiritaibot.core import ActionAssessment
from shiritaibot.core.errors import describe_error
from shiritaibot.i18n import Text, join_list, t

API = "https://api.github.com"
GIT = "https://github.com/"
REPO = re.compile(r"[A-Za-z0-9-]{1,39}/[A-Za-z0-9._-]{1,100}")
OWNER = re.compile(r"[A-Za-z0-9-]{1,39}")
RUN = re.compile(r"[0-9a-f]{32}")

STR = {"type": "string"}
INT = {"type": "integer", "minimum": 1}
BOOL = {"type": "boolean"}
STRS = {"type": "array", "items": STR, "maxItems": 50}
LIMIT = {"type": "integer", "minimum": 1, "maximum": 100, "description": "githubPlugin.param.limit"}
REPO_ARG = {"type": "string", "description": "githubPlugin.param.repo"}
NUMBER = {"type": "integer", "minimum": 1, "description": "githubPlugin.param.number"}

CO_AUTHOR = "Co-authored-by: ShiritaiBot <shiritaibot@shiritaibot.dev>"
SUBAGENT_NOTE = (
    Text("githubPlugin.subagentNote", trailer=CO_AUTHOR, trailer2=CO_AUTHOR)
)
# Global git options that take a separate value (`git -C dir commit`).
GIT_VALUE_OPTIONS = {
    "-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env", "--super-prefix",
}  # fmt: skip
# Words that may precede a command without being it.
COMMAND_PREFIXES = {"!", "{", "then", "do", "else", "elif", "if", "while", "until", "time"}
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")


def add_commit_trailer(command: str, trailer: str = CO_AUTHOR) -> str:
    """Insert `--trailer <trailer>` after every `git [global options] commit` in a bash command.

    `-c trailer.<key>.ifexists=addIfDifferent` also goes after `git`, so a message that already
    carries the trailer anywhere is not given a second copy. Only real command words count: text in quotes, comments and heredoc bodies is never
    touched, and anything the scanner does not understand is left as it is.
    """
    key = trailer.partition(":")[0].strip().lower()
    inserts: list[tuple[int, str]] = []
    words: list[tuple[str, int]] = []  # Completed words of the current simple command.
    word: str | None = None
    skip_target = False  # The next word is a redirection target, not part of the command.
    heredocs: list[tuple[str, bool]] = []
    n, i = len(command), 0

    def end_word(pos: int) -> None:
        nonlocal word, skip_target
        if word is None:
            return
        if skip_target:
            skip_target = False
        else:
            words.append((word, pos))
            start = 0
            while start < len(words) and (
                words[start][0] in COMMAND_PREFIXES or ASSIGNMENT.match(words[start][0])
            ):
                start += 1
            if start < len(words) and words[start][0] == "git":
                j = start + 1
                while j < len(words) and words[j][0].startswith("-"):
                    j += 2 if words[j][0] in GIT_VALUE_OPTIONS else 1
                if j == len(words) - 1 and words[j][0] == "commit":
                    inserts.append((words[start][1], f" -c trailer.{key}.ifexists=addIfDifferent"))
                    inserts.append((pos, " --trailer " + shlex.quote(trailer)))
        word = None

    def boundary(pos: int) -> None:
        nonlocal skip_target
        end_word(pos)
        words.clear()
        skip_target = False

    def quoted(start: int, quote: str, escapes: bool) -> tuple[str, int]:
        """Read a quoted string starting after its opening quote; return (text, next index)."""
        out, k = [], start
        while k < n and command[k] != quote:
            if escapes and command[k] == "\\" and k + 1 < n:
                k += 1
            out.append(command[k])
            k += 1
        return "".join(out), k + 1

    while i < n:
        c = command[i]
        if c in " \t":
            end_word(i)
        elif c == "\n":
            boundary(i)
            k = i + 1
            for delimiter, strip in heredocs:
                while k < n:
                    end = command.find("\n", k)
                    end = n if end < 0 else end
                    line = command[k:end]
                    k = end + 1
                    if (line.lstrip("\t") if strip else line) == delimiter:
                        break
            heredocs.clear()
            i = k
            continue
        elif c in ";&|()`":
            boundary(i)
        elif c in "<>":
            if word is not None and word.isdigit():
                word = None  # File descriptor number, as in 2>&1.
            end_word(i)
            if command.startswith("<<", i) and not command.startswith("<<<", i):
                k = i + 2
                strip = k < n and command[k] == "-"
                k += strip
                while k < n and command[k] in " \t":
                    k += 1
                delimiter = []
                while k < n and command[k] not in " \t\n;&|<>()":
                    if command[k] in "'\"":
                        text, k = quoted(k + 1, command[k], command[k] == '"')
                        delimiter.append(text)
                    else:
                        delimiter.append(command[k].lstrip("\\"))
                        k += 1
                heredocs.append(("".join(delimiter), strip))
                i = k
                continue
            while i + 1 < n and command[i + 1] in "<>&":
                i += 1
            skip_target = True
        elif c == "#" and word is None:
            while i < n and command[i] != "\n":
                i += 1
            continue
        elif c == "\\":
            if i + 1 < n and command[i + 1] != "\n":
                word = (word or "") + command[i + 1]
            i += 2
            continue
        elif c in "'\"":
            text, i = quoted(i + 1, c, c == '"')
            word = (word or "") + text
            continue
        elif c == "$" and command.startswith("$'", i):
            text, i = quoted(i + 2, "'", True)
            word = (word or "") + text
            continue
        elif c == "$" and command.startswith("$(", i):
            boundary(i)
            i += 2
            continue
        else:
            word = (word or "") + c
        i += 1
    end_word(n)
    for pos, addition in sorted(inserts, reverse=True):
        command = command[:pos] + addition + command[pos:]
    return command


def tool_schema(actions: list[str], fields: dict) -> dict:
    return schema({"action": {"type": "string", "enum": actions}, **fields}, ["action"])


READ_ACTIONS = [
    "whoami", "repos", "repo", "branches", "file", "commits", "issues", "issue",
    "pulls", "pull", "pull_diff", "runs", "run", "releases",
]  # fmt: skip
WRITE_ACTIONS = [
    "issue_create", "issue_update", "comment", "pr_create", "pr_update", "pr_review",
    "label_create",
]  # fmt: skip
PUBLISH_ACTIONS = ["pr_merge", "release_create", "run_rerun", "workflow_dispatch", "branch_delete"]
ADMIN_ACTIONS = ["repo_create", "repo_update", "topics_set", "branch_protect"]


def need(args: dict, *keys: str):
    missing = [key for key in keys if args.get(key) in (None, "")]
    if missing:
        raise PublicError("githubPlugin.argsRequired", action=args['action'], fields=join_list(missing))
    return [args[key] for key in keys]


def pick(args: dict, *keys: str) -> dict:
    return {key: args[key] for key in keys if key in args}


def ref_name(name: str, field: str = "branch") -> str:
    if (
        not isinstance(name, str)
        or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._/-]{0,199}", name)
        or ".." in name
        or "//" in name
        or "/." in name
        or name.endswith((".lock", "/", "."))
    ):
        raise PublicError("githubPlugin.branchInvalid", field=field)
    return name


def clip(text: str | None, limit: int) -> str:
    text = text or ""
    return text if len(text) <= limit else text[:limit] + t("githubPlugin.truncated", count=len(text))


def error_detail(entry) -> str:
    """Render one item of GitHub's `errors` array without dropping resource/field."""
    if isinstance(entry, str):
        return entry
    if not isinstance(entry, dict):
        return ""
    message = str(entry.get("message") or "")
    target = ".".join(str(part) for part in (entry.get("resource"), entry.get("field")) if part)
    code = str(entry.get("code") or "")
    if message:
        return f"{target}{t('common.colon')}{message}" if target else message
    if target and code:
        return f"{target}{t('common.colon')}{code}"
    return target or code


def login(user: dict | None) -> str:
    return (user or {}).get("login", "")


def slim_repo(r: dict) -> dict:
    return {
        "full_name": r["full_name"],
        "private": r.get("private"),
        "description": r.get("description") or "",
        "default_branch": r.get("default_branch"),
        "archived": r.get("archived"),
        "fork": r.get("fork"),
        "stars": r.get("stargazers_count"),
        "open_issues": r.get("open_issues_count"),
        "pushed_at": r.get("pushed_at"),
        "url": r.get("html_url"),
    }


def slim_issue(i: dict, body: int = 0) -> dict:
    row = {
        "number": i["number"],
        "title": i.get("title"),
        "state": i.get("state"),
        "author": login(i.get("user")),
        "labels": [label["name"] for label in i.get("labels", [])],
        "assignees": [login(a) for a in i.get("assignees") or []],
        "comments": i.get("comments"),
        "updated_at": i.get("updated_at"),
        "url": i.get("html_url"),
    }
    if body:
        row["body"] = clip(i.get("body"), body)
    return row


def slim_pull(p: dict, body: int = 0) -> dict:
    row = {
        "number": p["number"],
        "title": p.get("title"),
        "state": p.get("state"),
        "draft": p.get("draft"),
        "author": login(p.get("user")),
        "head": f"{(p.get('head') or {}).get('label', '')}",
        "base": (p.get("base") or {}).get("ref"),
        "updated_at": p.get("updated_at"),
        "url": p.get("html_url"),
    }
    for key in ["merged", "mergeable", "mergeable_state", "additions", "deletions"]:
        if key in p:
            row[key] = p[key]
    if "changed_files" in p:
        row["changed_files"] = p["changed_files"]
    if body:
        row["body"] = clip(p.get("body"), body)
    return row


def slim_comment(c: dict) -> dict:
    return {
        "author": login(c.get("user")),
        "created_at": c.get("created_at"),
        "body": clip(c.get("body"), 2000),
    }


class GitHubPlugin(Plugin):
    async def initialize(self):
        settings = self.config
        self.token = await self.context.resolve_secret(settings.get("token", ""))
        if not self.token:
            raise PublicError("githubPlugin.tokenMissing")
        try:
            self.proxy = check_proxy(settings.get("proxy", ""))
        except ValueError:
            raise PublicError("githubPlugin.proxyInvalid") from None
        self.client = httpx.AsyncClient(
            base_url=API,
            follow_redirects=True,
            timeout=settings.get("timeout", 30),
            # An explicit proxy wins over HTTP(S)_PROXY; without one, environment proxies apply.
            proxy=self.proxy or None,
            headers={
                "Authorization": f"Bearer {self.token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "ShiritaiBot",
            },
        )
        self.user: dict | None = None
        self.git_url = GIT  # Remote base for pushes; tests point it at a local directory.
        self.locks: dict[str, asyncio.Lock] = {}
        try:
            name, email = settings.get("commit_name", ""), settings.get("commit_email", "")
            if not name or not email:
                me = await self.me()
                name = name or me["login"]
                email = email or f"{me['id']}+{me['login']}@users.noreply.github.com"
        except BaseException:
            await self.client.aclose()
            raise
        self.context.set_process_env(
            {
                "GIT_AUTHOR_NAME": name,
                "GIT_AUTHOR_EMAIL": email,
                "GIT_COMMITTER_NAME": name,
                "GIT_COMMITTER_EMAIL": email,
            }
        )
        self.co_author = bool(settings.get("co_author", False))
        if self.co_author:
            self.context.add_subagent_note(SUBAGENT_NOTE)
            self.context.add_shell_filter(add_commit_trailer)
        def make_github_assess(tool_name: str):
            fallback_action = tool_name.removeprefix("github_")

            def assess_github(_ctx, args) -> ActionAssessment:
                action = str(args.get("action") or fallback_action).strip()
                repo = str(args.get("repo") or args.get("owner") or "").strip()
                if repo:
                    suffix = (
                        f" #{args['number']}"
                        if args.get("number")
                        else f" {args['branch']}"
                        if args.get("branch")
                        else f" {args['tag']}"
                        if args.get("tag")
                        else ""
                    )
                    return ActionAssessment(
                        action_key=f"github:{action}:{repo}",
                        summary=t("approvals.menu.summary.github", action=action, repo=repo + suffix),
                    )
                return ActionAssessment(action_key=f"github:{action}")

            return assess_github

        register = self.context.register_tool
        register(
            "github_read",
            "githubPlugin.tool.read",
            tool_schema(
                READ_ACTIONS,
                {
                    "repo": REPO_ARG,
                    "owner": STR,
                    "number": NUMBER,
                    "path": STR,
                    "ref": {"type": "string", "description": "githubPlugin.param.ref"},
                    "branch": STR,
                    "state": {"type": "string", "enum": ["open", "closed", "all"]},
                    "labels": STRS,
                    "run_id": INT,
                    "limit": LIMIT,
                },
            ),
            self.read,
            read_only=True,
            risk="safe",
            default_access=account_default,
            assess=make_github_assess("github_read"),
        )
        register(
            "github_write",
            "githubPlugin.tool.write",
            tool_schema(
                WRITE_ACTIONS,
                {
                    "repo": REPO_ARG,
                    "number": NUMBER,
                    "title": STR,
                    "body": STR,
                    "state": {"type": "string", "enum": ["open", "closed"]},
                    "labels": STRS,
                    "assignees": STRS,
                    "head": {"type": "string", "description": "githubPlugin.param.head"},
                    "base": STR,
                    "draft": BOOL,
                    "event": {"type": "string", "enum": ["COMMENT", "APPROVE", "REQUEST_CHANGES"]},
                    "name": STR,
                    "color": {"type": "string", "pattern": "^[0-9a-fA-F]{6}$"},
                    "description": STR,
                },
            ),
            self.write,
            risk="normal",
            default_access=account_default,
            assess=make_github_assess("github_write"),
        )
        register(
            "github_publish",
            "githubPlugin.tool.release",
            tool_schema(
                PUBLISH_ACTIONS,
                {
                    "repo": REPO_ARG,
                    "number": NUMBER,
                    "merge_method": {"type": "string", "enum": ["merge", "squash", "rebase"]},
                    "commit_title": STR,
                    "commit_message": {
                        "type": "string",
                        "description": "githubPlugin.param.commitMessage",
                    },
                    "tag": STR,
                    "name": STR,
                    "body": STR,
                    "target": {"type": "string", "description": "githubPlugin.param.target"},
                    "draft": BOOL,
                    "prerelease": BOOL,
                    "run_id": INT,
                    "failed_only": BOOL,
                    "workflow": {"type": "string", "description": "githubPlugin.param.workflow"},
                    "ref": STR,
                    "inputs": {"type": "object", "additionalProperties": STR},
                    "branch": STR,
                },
            ),
            self.publish,
            risk="sensitive",
            default_access=account_default,
            assess=make_github_assess("github_publish"),
        )
        register(
            "github_admin",
            "githubPlugin.tool.admin",
            tool_schema(
                ADMIN_ACTIONS,
                {
                    "repo": REPO_ARG,
                    "owner": {"type": "string", "description": "githubPlugin.param.owner"},
                    "name": STR,
                    "description": STR,
                    "homepage": STR,
                    "private": BOOL,
                    "auto_init": BOOL,
                    "default_branch": STR,
                    "has_issues": BOOL,
                    "has_wiki": BOOL,
                    "topics": STRS,
                    "branch": STR,
                    "required_reviews": {"type": "integer", "minimum": 0, "maximum": 6},
                    "status_checks": STRS,
                    "enforce_admins": BOOL,
                    "allow_force_pushes": BOOL,
                },
            ),
            self.admin,
            risk="dangerous",
            default_access=account_default,
            assess=make_github_assess("github_admin"),
        )
        register(
            "github_push",
            "githubPlugin.tool.push",
            schema(
                {
                    "repo": REPO_ARG,
                    "branch": {"type": "string", "description": "githubPlugin.param.branch"},
                    "target": {"type": "string", "description": "githubPlugin.param.remoteBranch"},
                    "path": {"type": "string", "description": "githubPlugin.param.path"},
                    "subagent_run": {"type": "string", "pattern": "^[0-9a-f]{32}$"},
                    "force": BOOL,
                },
                ["repo", "branch"],
            ),
            self.push,
            risk="sensitive",
            timeout=300,
            default_access=account_default,
            assess=make_github_assess("github_push"),
        )

    @hook.watch_probe("ci", read_tool="github_read", min_interval=60, schema={
        **schema({"repo": REPO_ARG, "run_id": INT, "pr": NUMBER}, ["repo"]),
        "oneOf": [{"required": ["run_id"]}, {"required": ["pr"]}],
    })
    async def watch_ci(self, ctx, params):
        repo = await self.repo(ctx, params)
        if "run_id" in params:
            run = await self.api("GET", f"/repos/{repo}/actions/runs/{params['run_id']}")
            data = {k:run.get(k) for k in ("id","run_attempt","head_sha","status","conclusion","html_url")}
            finished = data["status"] == "completed"
        else:
            data = await self.required_checks(repo,params["pr"])
            finished = bool(data["checks"]) and all(c["done"] for c in data["checks"])
        identity = hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
        return {"data":data,"default_triggered":finished,"event_id":identity}

    async def required_checks(self,repo,number):
        owner,name = repo.split("/")
        variables = {"owner":owner,"name":name,"pr":number,"after":None}
        query = """query($owner:String!, $name:String!, $pr:Int!, $after:String) {
          repository(owner:$owner,name:$name) { pullRequest(number:$pr) {
            headRefOid baseRefName baseRef { branchProtectionRule { requiredStatusCheckContexts } }
            commits(last:1) { nodes { commit { statusCheckRollup { contexts(first:100,after:$after) {
              pageInfo {hasNextPage endCursor} nodes {
                ... on CheckRun { name status conclusion isRequired(pullRequestNumber:$pr) }
                ... on StatusContext { name:context state isRequired(pullRequestNumber:$pr) }
              }
            } } } } }
          } }
        }"""
        checks = []
        head = None
        while True:
            reply = await self.api("POST","/graphql",body={"query":query,"variables":variables})
            if reply.get("errors"):
                raise ValueError(reply["errors"][0]["message"])
            pr = reply["data"]["repository"]["pullRequest"]
            if head and head != pr["headRefOid"]:
                raise ValueError("PR head changed during snapshot")
            head = pr["headRefOid"]
            rollup = pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"]
            if not rollup:
                break
            page = rollup["contexts"]
            for check in page["nodes"]:
                if check["isRequired"]:
                    state = check.get("status") or check["state"]
                    checks.append({"name":check["name"],"state":state,"conclusion":check.get("conclusion") or state,
                                   "done":state in {"COMPLETED","SUCCESS","FAILURE","ERROR"}})
            if not page["pageInfo"]["hasNextPage"]:
                break
            variables["after"] = page["pageInfo"]["endCursor"]
        # A required check that has never reported has no rollup node yet.
        protection = (pr["baseRef"] or {}).get("branchProtectionRule") or {}
        required = set(protection.get("requiredStatusCheckContexts") or [])
        branch = quote(pr["baseRefName"],safe="")
        rules = await self.api("GET",f"/repos/{repo}/rules/branches/{branch}")
        for rule in rules:
            if rule["type"]=="required_status_checks":
                required.update(c["context"] for c in rule["parameters"]["required_status_checks"])
        for missing in sorted(required-{c["name"] for c in checks}):
            checks.append({"name":missing,"state":"EXPECTED","done":False})
        return {"repo":repo,"pr":number,"head_sha":head,"checks":sorted(checks,key=lambda c:c["name"])}

    async def terminate(self):
        client = getattr(self, "client", None)
        if client is not None:
            await client.aclose()

    # ---- helpers -------------------------------------------------------------------------

    async def api(self, method: str, path: str, *, params=None, body=None, accept=None):
        headers = {"Accept": accept} if accept else None
        try:
            response = await self.client.request(
                method, path, params=params, json=body, headers=headers
            )
        except httpx.HTTPError as exc:
            raise PublicError("githubPlugin.connectFailed", name=describe_error(exc)) from None
        if response.status_code >= 400:
            message = ""
            try:
                data = response.json()
                message = data.get("message", "")
                errors = data.get("errors") or []
                details = [error_detail(e) for e in errors] if isinstance(errors, list) else []
                if details:
                    message += t("common.colon") + t("common.clauseSeparator").join(filter(None, details))
            except ValueError:
                pass
            if response.status_code in {401, 403} and not message:
                message = t("githubPlugin.tokenRejected")
            if response.status_code == 404:
                message = t("githubPlugin.notFound")
            raise PublicError(t("githubPlugin.httpError", status_code=response.status_code, message=message)[:600])
        if accept and "json" not in accept:
            return response.text
        return response.json() if response.content else {}

    async def me(self) -> dict:
        if self.user is None:
            self.user = await self.api("GET", "/user")
        return self.user

    async def allowed(self) -> set[str]:
        owners = self.config.get("allowed_owners") or []
        return {o.lower() for o in owners} or {(await self.me())["login"].lower()}

    async def check_owner(self, ctx, owner: str) -> str:
        if not OWNER.fullmatch(owner or ""):
            raise PublicError("githubPlugin.ownerInvalid")
        if owner.lower() not in await self.allowed():
            raise PublicError("githubPlugin.ownerNotAllowed", owner=owner)
        return owner

    async def repo(self, ctx, args: dict) -> str:
        repo = args.get("repo", "")
        owner = args.get("owner", "")
        if repo and "/" not in repo and owner:
            repo = f"{owner}/{repo}"
        if not REPO.fullmatch(repo):
            raise PublicError(
                "githubPlugin.repoRequired",
                action=args.get("action", "github_push"),
                received=f"repo={args.get('repo', '')!r}, owner={owner!r}",
            )
        await self.check_owner(ctx, repo.split("/")[0])
        return repo

    # ---- github_read ---------------------------------------------------------------------

    async def read(self, ctx, args):
        action = args["action"]
        limit = {"per_page": args.get("limit", 20)}
        if action == "whoami":
            me = await self.me()
            return {
                "login": me["login"],
                "name": me.get("name"),
                "url": me.get("html_url"),
                "allowed_owners": sorted(await self.allowed()),
            }
        if action == "repos":
            owner = await self.check_owner(ctx, args.get("owner") or (await self.me())["login"])
            if owner.lower() == (await self.me())["login"].lower():
                rows = await self.api(
                    "GET", "/user/repos", params={**limit, "affiliation": "owner", "sort": "pushed"}
                )
            else:
                rows = await self.api(
                    "GET", f"/users/{owner}/repos", params={**limit, "sort": "pushed"}
                )
            return [slim_repo(r) for r in rows]
        repo = await self.repo(ctx, args)
        if action == "repo":
            return slim_repo(await self.api("GET", f"/repos/{repo}"))
        if action == "branches":
            rows = await self.api("GET", f"/repos/{repo}/branches", params=limit)
            return [{"name": b["name"], "protected": b.get("protected")} for b in rows]
        if action == "file":
            path = quote(args.get("path", "").strip("/"), safe="/")
            params = {"ref": args["ref"]} if args.get("ref") else None
            data = await self.api("GET", f"/repos/{repo}/contents/{path}", params=params)
            if isinstance(data, list):
                return {
                    "type": "dir",
                    "entries": [
                        {"name": e["name"], "type": e["type"], "size": e.get("size")} for e in data
                    ],
                }
            if data.get("encoding") != "base64":
                return {"type": data.get("type"), "size": data.get("size"), "content": None}
            raw = base64.b64decode(data.get("content", ""))
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                return {"type": "file", "size": data.get("size"), "binary": True}
            return {"type": "file", "sha": data["sha"], "content": clip(text, 60000)}
        if action == "commits":
            params = {**limit, **({"sha": args["ref"]} if args.get("ref") else {})}
            if args.get("path"):
                params["path"] = args["path"]
            rows = await self.api("GET", f"/repos/{repo}/commits", params=params)
            return [
                {
                    "sha": c["sha"][:12],
                    "author": (c["commit"].get("author") or {}).get("name"),
                    "date": (c["commit"].get("author") or {}).get("date"),
                    "message": clip(c["commit"].get("message"), 500),
                }
                for c in rows
            ]
        if action in {"issues", "pulls"}:
            params = {**limit, "state": args.get("state", "open")}
            if action == "issues":
                if args.get("labels"):
                    params["labels"] = ",".join(args["labels"])
                rows = await self.api("GET", f"/repos/{repo}/issues", params=params)
                return [slim_issue(i) for i in rows if "pull_request" not in i]
            rows = await self.api("GET", f"/repos/{repo}/pulls", params=params)
            return [slim_pull(p) for p in rows]
        if action in {"issue", "pull"}:
            (number,) = need(args, "number")
            comments = await self.api(
                "GET", f"/repos/{repo}/issues/{number}/comments", params={"per_page": 30}
            )
            if action == "issue":
                row = slim_issue(await self.api("GET", f"/repos/{repo}/issues/{number}"), 8000)
            else:
                row = slim_pull(await self.api("GET", f"/repos/{repo}/pulls/{number}"), 8000)
                files = await self.api(
                    "GET", f"/repos/{repo}/pulls/{number}/files", params={"per_page": 100}
                )
                row["files"] = [
                    {"file": f["filename"], "status": f["status"], "changes": f.get("changes")}
                    for f in files
                ]
                reviews = await self.api("GET", f"/repos/{repo}/pulls/{number}/reviews")
                row["reviews"] = [
                    {"author": login(r.get("user")), "state": r.get("state")} for r in reviews
                ]
            row["comment_list"] = [slim_comment(c) for c in comments]
            return row
        if action == "pull_diff":
            (number,) = need(args, "number")
            diff = await self.api(
                "GET", f"/repos/{repo}/pulls/{number}", accept="application/vnd.github.diff"
            )
            return {"diff": clip(diff, 60000)}
        if action == "runs":
            params = {**limit, **({"branch": args["branch"]} if args.get("branch") else {})}
            data = await self.api("GET", f"/repos/{repo}/actions/runs", params=params)
            return [
                {
                    "run_id": r["id"],
                    "workflow": r.get("name"),
                    "branch": r.get("head_branch"),
                    "event": r.get("event"),
                    "status": r.get("status"),
                    "conclusion": r.get("conclusion"),
                    "sha": (r.get("head_sha") or "")[:12],
                    "created_at": r.get("created_at"),
                }
                for r in data.get("workflow_runs", [])
            ]
        if action == "run":
            (run_id,) = need(args, "run_id")
            data = await self.api("GET", f"/repos/{repo}/actions/runs/{run_id}/jobs")
            return [
                {
                    "job": j.get("name"),
                    "status": j.get("status"),
                    "conclusion": j.get("conclusion"),
                    "failed_steps": [
                        s["name"] for s in j.get("steps", []) if s.get("conclusion") == "failure"
                    ],
                    "url": j.get("html_url"),
                }
                for j in data.get("jobs", [])
            ]
        if action == "releases":
            rows = await self.api("GET", f"/repos/{repo}/releases", params=limit)
            return [
                {
                    "tag": r.get("tag_name"),
                    "name": r.get("name"),
                    "draft": r.get("draft"),
                    "prerelease": r.get("prerelease"),
                    "published_at": r.get("published_at"),
                    "url": r.get("html_url"),
                }
                for r in rows
            ]
        raise PublicError("githubPlugin.unknownAction")

    # ---- github_write --------------------------------------------------------------------

    async def write(self, ctx, args):
        action = args["action"]
        repo = await self.repo(ctx, args)
        if action == "issue_create":
            need(args, "title")
            body = pick(args, "title", "body", "labels", "assignees")
            return slim_issue(await self.api("POST", f"/repos/{repo}/issues", body=body))
        if action == "issue_update":
            (number,) = need(args, "number")
            body = pick(args, "title", "body", "state", "labels", "assignees")
            if not body:
                raise PublicError("githubPlugin.issueUpdateEmpty")
            return slim_issue(await self.api("PATCH", f"/repos/{repo}/issues/{number}", body=body))
        if action == "comment":
            number, text = need(args, "number", "body")
            row = await self.api(
                "POST", f"/repos/{repo}/issues/{number}/comments", body={"body": text}
            )
            return {"url": row.get("html_url")}
        if action == "pr_create":
            need(args, "title", "head", "base")
            body = pick(args, "title", "head", "base", "body", "draft")
            return slim_pull(await self.api("POST", f"/repos/{repo}/pulls", body=body))
        if action == "pr_update":
            (number,) = need(args, "number")
            body = pick(args, "title", "body", "state", "base")
            if not body:
                raise PublicError("githubPlugin.prUpdateEmpty")
            return slim_pull(await self.api("PATCH", f"/repos/{repo}/pulls/{number}", body=body))
        if action == "pr_review":
            number, event = need(args, "number", "event")
            if event != "APPROVE" and not args.get("body"):
                raise PublicError("githubPlugin.reviewBody")
            row = await self.api(
                "POST",
                f"/repos/{repo}/pulls/{number}/reviews",
                body={"event": event, **pick(args, "body")},
            )
            return {"state": row.get("state"), "url": row.get("html_url")}
        if action == "label_create":
            need(args, "name")
            body = {"color": "ededed", **pick(args, "name", "color", "description")}
            row = await self.api("POST", f"/repos/{repo}/labels", body=body)
            return {"name": row.get("name"), "color": row.get("color")}
        raise PublicError("githubPlugin.unknownAction")

    # ---- github_publish ------------------------------------------------------------------

    async def default_branch(self, repo: str) -> str:
        return (await self.api("GET", f"/repos/{repo}"))["default_branch"]

    async def default_merge_message(self, repo: str, number: int, method: str) -> str:
        """Rebuild the body GitHub would use, since passing commit_message replaces it."""
        settings = await self.api("GET", f"/repos/{repo}")
        pull = await self.api("GET", f"/repos/{repo}/pulls/{number}")
        if method == "squash":
            style = settings.get("squash_merge_commit_message") or "COMMIT_MESSAGES"
        else:
            style = settings.get("merge_commit_message") or "PR_TITLE"
        if style == "PR_TITLE":
            return pull.get("title") or ""
        if style == "PR_BODY":
            return pull.get("body") or ""
        if style == "COMMIT_MESSAGES":
            commits = await self.api(
                "GET", f"/repos/{repo}/pulls/{number}/commits", params={"per_page": 100}
            )
            messages = [c["commit"]["message"].strip() for c in commits]
            if len(messages) == 1:
                # A single commit: GitHub uses its title as the title and the rest as the body.
                return messages[0].partition("\n")[2].strip()
            return "\n\n".join(f"* {m}" for m in messages)
        return ""

    async def publish(self, ctx, args):
        action = args["action"]
        repo = await self.repo(ctx, args)
        if action == "pr_merge":
            (number,) = need(args, "number")
            method = args.get("merge_method", "squash")
            body = {"merge_method": method, **pick(args, "commit_title", "commit_message")}
            if self.co_author and method != "rebase":
                message = body.get("commit_message")
                if message is None:
                    message = await self.default_merge_message(repo, number, method)
                body["commit_message"] = f"{message.rstrip()}\n\n{CO_AUTHOR}".lstrip()
            row = await self.api("PUT", f"/repos/{repo}/pulls/{number}/merge", body=body)
            return {
                "merged": row.get("merged"),
                "sha": row.get("sha"),
                "message": row.get("message"),
                **({"co_author": False} if self.co_author and method == "rebase" else {}),
            }
        if action == "release_create":
            (tag,) = need(args, "tag")
            body = {"tag_name": tag, **pick(args, "name", "body", "draft", "prerelease")}
            if args.get("target"):
                body["target_commitish"] = args["target"]
            row = await self.api("POST", f"/repos/{repo}/releases", body=body)
            return {
                "tag": row.get("tag_name"),
                "draft": row.get("draft"),
                "url": row.get("html_url"),
            }
        if action == "run_rerun":
            (run_id,) = need(args, "run_id")
            suffix = "rerun-failed-jobs" if args.get("failed_only") else "rerun"
            await self.api("POST", f"/repos/{repo}/actions/runs/{run_id}/{suffix}")
            return {"rerun": True, "run_id": run_id}
        if action == "workflow_dispatch":
            workflow, ref = need(args, "workflow", "ref")
            await self.api(
                "POST",
                f"/repos/{repo}/actions/workflows/{quote(str(workflow), safe='')}/dispatches",
                body={"ref": ref, "inputs": args.get("inputs", {})},
            )
            return {"dispatched": True}
        if action == "branch_delete":
            branch = ref_name(need(args, "branch")[0])
            if branch == await self.default_branch(repo):
                raise PublicError("githubPlugin.defaultBranch")
            await self.api("DELETE", f"/repos/{repo}/git/refs/heads/{quote(branch, safe='/')}")
            return {"deleted": branch}
        raise PublicError("githubPlugin.unknownAction")

    # ---- github_admin --------------------------------------------------------------------

    async def admin(self, ctx, args):
        action = args["action"]
        if action == "repo_create":
            (name,) = need(args, "name")
            if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", name):
                raise PublicError("githubPlugin.repoNameInvalid")
            body = {"name": name, **pick(args, "description", "private", "auto_init")}
            me = (await self.me())["login"]
            owner = await self.check_owner(ctx, args.get("owner") or me)
            path = "/user/repos" if owner.lower() == me.lower() else f"/orgs/{owner}/repos"
            return slim_repo(await self.api("POST", path, body=body))
        repo = await self.repo(ctx, args)
        if action == "repo_update":
            body = pick(
                args,
                "description",
                "homepage",
                "private",
                "default_branch",
                "has_issues",
                "has_wiki",
            )
            if not body:
                raise PublicError("githubPlugin.repoUpdateEmpty")
            return slim_repo(await self.api("PATCH", f"/repos/{repo}", body=body))
        if action == "topics_set":
            (topics,) = need(args, "topics")
            row = await self.api("PUT", f"/repos/{repo}/topics", body={"names": topics})
            return {"topics": row.get("names", [])}
        if action == "branch_protect":
            branch = ref_name(need(args, "branch")[0])
            reviews = args.get("required_reviews", 1)
            checks = args.get("status_checks")
            body = {
                "required_status_checks": {"strict": True, "contexts": checks} if checks else None,
                "enforce_admins": args.get("enforce_admins", False),
                "required_pull_request_reviews": (
                    {"required_approving_review_count": reviews} if reviews else None
                ),
                "restrictions": None,
                "allow_force_pushes": args.get("allow_force_pushes", False),
                "allow_deletions": False,
            }
            await self.api(
                "PUT", f"/repos/{repo}/branches/{quote(branch, safe='')}/protection", body=body
            )
            return {"protected": branch, "required_reviews": reviews, "status_checks": checks or []}
        raise PublicError("githubPlugin.unknownAction")

    # ---- github_push ---------------------------------------------------------------------

    async def source_workspace(self, ctx, args) -> Path:
        host = self.context._require_host()
        run = args.get("subagent_run")
        if run:
            from shiritaibot.auth.delegation import require_run

            if not RUN.fullmatch(run):
                raise PublicError("githubPlugin.runInvalid")
            row = require_run(ctx, await host.store.get("subagent_run", run))
            return Path(row["workspace"])
        return ctx.files(host.home).workspace

    @staticmethod
    def source_repo(base: Path, args: dict) -> Path:
        if base.resolve() != base.absolute():
            raise PublicError("tools.workspaceRedirected")
        base = base.resolve()
        source = (base / args.get("path", ".")).resolve()
        if not source.is_relative_to(base):
            raise PublicError("githubPlugin.pathOutside")
        if not (source / ".git").exists():
            raise PublicError("githubPlugin.notRepo")
        return source

    def git_env(self, auth: bool) -> dict[str, str]:
        # A minimal environment: the user's global git config and host variables do not apply.
        keep = ["PATH", "HOME", "LANG", "LC_ALL", "SYSTEMROOT", "TMPDIR", "TEMP", "TMP"]
        env = {key: os.environ[key] for key in keep if key in os.environ}
        env.update(
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_TERMINAL_PROMPT="0",
        )
        config: list[tuple[str, str]] = []
        if self.proxy:
            # Scoped to the GitHub remote so local fetches from the workspace stay direct.
            config.append((f"http.{GIT}.proxy", self.proxy))
        if auth:
            # Passed through the environment so the token never appears in process arguments.
            basic = base64.b64encode(f"x-access-token:{self.token}".encode()).decode()
            config.append((f"http.{GIT}.extraheader", f"Authorization: Basic {basic}"))
        env["GIT_CONFIG_COUNT"] = str(len(config))
        for i, (key, value) in enumerate(config):
            env[f"GIT_CONFIG_KEY_{i}"] = key
            env[f"GIT_CONFIG_VALUE_{i}"] = value
        return env

    async def git(self, mirror: Path, *argv: str, auth: bool = False, seconds: float = 120):
        result = await run_process(
            ["git", "--git-dir", str(mirror), *argv],
            mirror,
            timeout=seconds,
            env=self.git_env(auth),
        )
        output = (result["stderr"] + result["stdout"]).replace(self.token, "***")
        if result["exit_code"] != 0:
            raise PublicError("githubPlugin.gitFailed", value=argv[0], clip=clip(output.strip(), 1500))
        return output

    async def push(self, ctx, args):
        repo = await self.repo(ctx, args)
        branch = ref_name(args["branch"])
        target = ref_name(args.get("target") or branch, "target")
        force = bool(args.get("force"))
        workspace = await self.source_workspace(ctx, args)
        source = await asyncio.to_thread(self.source_repo, workspace, args)
        if force and target == await self.default_branch(repo):
            raise PublicError("githubPlugin.forcePushDefault")
        url = f"{self.git_url}{repo}.git"
        mirror = self.context.data_dir / "mirrors" / (repo.lower().replace("/", "__") + ".git")
        async with self.locks.setdefault(repo.lower(), asyncio.Lock()):
            # Git never runs inside the model-controlled repository: its config and hooks could
            # read the token. Objects are fetched into a plugin-owned bare mirror and pushed
            # from there; upload-pack does not run hooks or honor risky repository config.
            if not (mirror / "HEAD").exists():
                await asyncio.to_thread(mirror.mkdir, parents=True, exist_ok=True)
                await self.git(mirror, "init", "--bare", "--quiet")
            # Fetching the remote first keeps pushes incremental for existing repositories.
            await self.git(
                mirror, "fetch", "--quiet", "--no-tags", "--prune", url,
                "+refs/heads/*:refs/remotes/origin/*", auth=True, seconds=240,
            )  # fmt: skip
            await self.git(
                mirror, "fetch", "--quiet", "--no-tags", str(source),
                f"+refs/heads/{branch}:refs/heads/{branch}",
            )  # fmt: skip
            sha = (await self.git(mirror, "rev-parse", f"refs/heads/{branch}")).strip()
            refspec = f"{'+' if force else ''}refs/heads/{branch}:refs/heads/{target}"
            output = await self.git(
                mirror, "push", "--porcelain", url, refspec, auth=True, seconds=240
            )
        return {
            "repo": repo,
            "branch": target,
            "sha": sha[:12],
            "forced": force,
            "output": clip(output.strip(), 1500),
            "compare": f"https://github.com/{repo}/tree/{quote(target, safe='/')}",
        }
