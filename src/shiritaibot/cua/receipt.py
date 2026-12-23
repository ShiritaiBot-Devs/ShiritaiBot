"""Short replies for final operations the main planner has explicitly delegated."""

from __future__ import annotations

import json
import re
from urllib.parse import urlsplit

from shiritaibot.i18n import t

from .perception import search_key
from .plan import Plan


def confirmed_reply(function: dict, output: str, request: str) -> str:
    """Report only an independently verified fact. Otherwise resume planning."""
    if function.get("name") != "computer_use" or not isinstance(request, str):
        return ""
    try:
        args = function["arguments"]
        plan = Plan.model_validate(json.loads(args) if isinstance(args, str) else args)
        result = json.loads(output)
    except (TypeError, KeyError, ValueError):
        return ""
    if (
        not plan.finish
        or not isinstance(result, dict)
        or result.get("verified") is not True
        or result.get("status") != "completed"
        or result.get("origin") != "desktop"
        or not result.get("steps")
        or result.get("failure")
        or result.get("outcome_unknown")
        or result.get("end_turn")
        or result.get("check") != plan.verify.check
    ):
        return ""
    if plan.target.open_url and result.get("launch_accepted") is True:
        return t("tools.computer_use.receiptLaunch", host=urlsplit(plan.target.open_url).hostname)
    if not plan.target.window or plan.target.window in {"list", "active"}:
        return ""
    if (
        plan.verify.check == "field"
        and not plan.workflow
        and plan.allow.control
        and plan.allow.fill
        and plan.allow.fill in request
        and plan.allow.fill == plan.verify.expected
        and isinstance(proof := result.get("untrusted_evidence"), str)
        and (proof == plan.verify.expected or proof.endswith(" · " + plan.verify.expected))
        and set(plan.allow.actions) <= {"click", "fill"}
    ):
        return t("tools.computer_use.receiptField")
    workflow = result.get("workflow")
    if (
        plan.echo_buttons
        and isinstance(workflow, dict)
        and not workflow.get("outcome_unknown")
        and workflow.get("completed")
        == workflow.get("total")
        == result["steps"]
        == len(plan.workflow)
        and isinstance(value := result.get("untrusted_evidence"), str)
        and re.fullmatch(r"[+−-]?\d[\d., ]{0,47}", value)
        and (not plan.verify.expected or value == plan.verify.expected)
        and re.fullmatch(r"[\d.+×÷−%()=/-]+", keys := "".join(s.control for s in plan.workflow))
        and re.findall(r"\d+", keys) == re.findall(r"\d+", request) != []
    ):
        return t("tools.computer_use.receiptKeys", keys=keys, value=value)
    title = result.get("untrusted_conversation_title")
    if (
        [step.op for step in plan.workflow] == ["fill", "pick"]
        and plan.verify.check == "transition"
        and isinstance(workflow, dict)
        and workflow.get("completed") == workflow.get("total") == 2
        and not workflow.get("outcome_unknown")
        and isinstance(title, str)
        and result.get("untrusted_evidence") == title
        and re.fullmatch(r"[\w ()（）-]{2,80}", title)  # i18n: ok
        and len(query := search_key(plan.workflow[0].fill)) >= 2
        and query in search_key(request)
        and search_key(title).startswith(query)
    ):
        return t("tools.computer_use.receiptTitle", title=title)
    return ""
