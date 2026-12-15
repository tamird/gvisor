#!/usr/bin/env python3
"""Publish public GitHub metadata using the existing authenticated gh session."""

import argparse
from collections import Counter, defaultdict
from collections.abc import Container
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from functools import partial
from pathlib import Path

from ci_actions import collect as collect_ci_actions
from ci_flakes import collect as collect_ci_flakes
from github_identity import equivalent_repository_urls, normalize_api_response, repository_identity
from incoming_reviews import discover as incoming_reviews
from registry_batch import apply_batch
from reapproval import import_author_block, maintainer_logins, reminder_plan
from outreach import outreach_states, plan as outreach_plan, reviewer_history
from outreach_delivery import allows_post, live_posting_mode, load_registry, posting_mode, registry_is_published
from reviewer_selection import is_generic_review, needs_reviewer_paths, recent_reviewer_work, reviewer_governance
from work_states import FAILURES, check_purpose, check_states, current_rebase_request, effective_approval, import_lineage, is_advisory_check, is_canceled_validation_check, is_private_buildkite_check, matches_feedback_assignment, matches_feedback_binding, pr_identity, published_decisions, public_import_disposition, record_states, remember_mergeability, review_decision, repository_policies, validation_checks, verified_landing, with_maintainer_reviewers, with_review_decision


ROOT = Path(__file__).resolve().parent
REGISTRY, REGISTRY_OID = load_registry(ROOT / "registry.json")
NATIVE_DENIALS = json.loads((ROOT / "outreach-holds.json").read_text())
REPO = REGISTRY["meta"]["repo"]
OWNER = REGISTRY["meta"]["owner"]
PR_BATCH_SIZE = 8
MERGEABILITY_BATCH_SIZE = 64
MASTER_RECHECK_REQUESTS = 3


def registered_repositories(registry: dict) -> set[str]:
    discovery = set(registry["meta"].get("repositories", [registry["meta"]["repo"]]))
    discovery.difference_update(registry["meta"].get("registeredOnlyRepositories", []))
    return repository_policies(registry).keys() - discovery


def registered_pr_identities(registry: dict, repositories: set[str]) -> list[tuple[str, int]]:
    return sorted({(node["repo"], node["number"]) for node in registry["nodes"]
                   if node["type"] == "pr" and node["repo"] in repositories})


def snapshot_request_limit(registry: dict) -> int:
    identities = registered_pr_identities(registry, registered_repositories(registry))
    return 64 + len(range(0, len(identities), PR_BATCH_SIZE))


REQUEST_LIMIT = snapshot_request_limit(REGISTRY)
requests = 0
query_cost = 0
rate_remaining = None

CHECKS = """
commits(last:1) { nodes { commit { oid committedDate statusCheckRollup {
  state contexts(first:100) { totalCount pageInfo { hasNextPage }
    nodes { __typename
      ... on CheckRun { id name status conclusion detailsUrl checkSuite {
        app { id name slug } workflowRun { runNumber runAttempt workflow { id name } }
      } }
      ... on StatusContext { id context state targetUrl description }
    }
  }
} } } }
"""
FIELDS = """
number title url state isDraft additions deletions changedFiles headRefName headRefOid headRef { name target { oid } } baseRefOid baseRef { name target { oid } } updatedAt createdAt mergedAt closedAt mergeCommit { oid }
headRepository { nameWithOwner owner { login } } repository { nameWithOwner }
author { login } reviewDecision mergeable mergeStateStatus
headHistory:timelineItems(last:1,itemTypes:[HEAD_REF_FORCE_PUSHED_EVENT]) {
  nodes { ... on HeadRefForcePushedEvent { createdAt beforeCommit { oid } afterCommit { oid } } }
}
labels(first:100) { nodes { name } pageInfo { hasNextPage } }
labelHistory:timelineItems(last:100,itemTypes:[LABELED_EVENT,UNLABELED_EVENT]) {
  pageInfo { hasPreviousPage }
  nodes { __typename
    ... on LabeledEvent { id createdAt actor { login __typename } label { name } }
    ... on UnlabeledEvent { id createdAt actor { login __typename } label { name } }
  }
}
comments(last:100) { pageInfo { hasPreviousPage } nodes {
  id url body createdAt updatedAt author { login __typename }
} }
reviews(last:100) { pageInfo { hasPreviousPage } nodes {
  id url body state submittedAt updatedAt authorAssociation author { login __typename } commit { oid }
} }
latestOpinionatedReviews(first:100) { pageInfo { hasNextPage } nodes {
  state submittedAt author { login __typename } commit { oid }
} }
reviewDismissals:timelineItems(last:100,itemTypes:[REVIEW_DISMISSED_EVENT]) {
  pageInfo { hasPreviousPage }
  nodes { ... on ReviewDismissedEvent { id createdAt previousReviewState review { id } } }
}
reviewRequests(first:100) { pageInfo { hasNextPage } nodes { asCodeOwner requestedReviewer {
  __typename ... on User { login } ... on Team { name slug }
} } }
reviewThreads(first:100) { totalCount pageInfo { hasNextPage } nodes {
  id isResolved isOutdated path line
  comments(last:100) { pageInfo { hasPreviousPage } nodes {
    id url body createdAt updatedAt author { login __typename }
  } }
} }
""" + CHECKS
FILE_FIELDS = "files(first:100) { pageInfo { hasNextPage } nodes { path additions deletions changeType } }\n"
OUTREACH_FIELDS = FILE_FIELDS + """
reviewTimeline:timelineItems(last:100,itemTypes:[REVIEW_REQUESTED_EVENT,REVIEW_REQUEST_REMOVED_EVENT,READY_FOR_REVIEW_EVENT,REOPENED_EVENT]) {
  pageInfo { hasPreviousPage }
  nodes { __typename
    ... on ReviewRequestedEvent { id createdAt actor { login __typename } requestedReviewer { __typename ... on User { login } } }
    ... on ReviewRequestRemovedEvent { id createdAt actor { login __typename } requestedReviewer { __typename ... on User { login } } }
    ... on ReadyForReviewEvent { id createdAt actor { login __typename } }
    ... on ReopenedEvent { id createdAt actor { login __typename } }
  }
}
"""
TIMELINE = """
timelineItems(last:100,itemTypes:[CROSS_REFERENCED_EVENT]) {
  pageInfo { hasPreviousPage }
  nodes { ... on CrossReferencedEvent { id createdAt source { __typename
    ... on PullRequest { number url title body updatedAt headRefOid author { login } repository { nameWithOwner isPrivate } }
  } } }
}
"""


class GitHubTransportError(RuntimeError):
    """A bounded request failed before a usable GitHub response arrived."""


def graphql(query: str, variables: dict[str, object] | None = None, *,
            missing_issue_aliases: set[str] | None = None, request_limit: int | None = None) -> dict:
    global requests, query_cost, rate_remaining
    limit = REQUEST_LIMIT if request_limit is None else request_limit
    query = query.rstrip().removesuffix("}") + " rateLimit { cost remaining } }"
    for attempt in range(2):
        if requests >= limit:
            raise RuntimeError("Snapshot request limit reached; previous file is unchanged")
        requests += 1
        try:
            result = subprocess.run(
                ["gh", "api", "graphql", "--input", "-"],
                input=json.dumps({"query": query, "variables": variables or {}}),
                text=True, capture_output=True, check=False, timeout=60,
            )
        except subprocess.TimeoutExpired:
            if attempt == 0 and requests < limit:
                print("GitHub query timed out; retrying once within the request cap", file=sys.stderr)
                continue
            raise GitHubTransportError("GitHub query timed out") from None
        if result.returncode:
            # gh reports a truncated response from its JSON decoder. GitHub's
            # internal query error includes the request ID to report to support.
            diagnostic = result.stderr.strip()
            interrupted = diagnostic == "unexpected end of JSON input" or re.fullmatch(
                r"gh: Something went wrong while executing your query on [\dTZ:-]+\. "
                r"Please include `[0-9a-fA-F:]+` when reporting this issue\.", diagnostic
            ) or any(error in diagnostic for error in (
                "net/http: TLS handshake timeout", "unexpected EOF", "gh: HTTP 499",
                "i/o timeout", "connection reset by peer", "gh: HTTP 502", "gh: HTTP 503", "gh: HTTP 504",
            ))
            if attempt == 0 and requests < limit and interrupted:
                print("GitHub transport interrupted; retrying once within the request cap", file=sys.stderr)
                continue
            if interrupted:
                raise GitHubTransportError(f"GitHub transport failed: {diagnostic}")
            if result.returncode != 1 or not missing_issue_aliases:
                raise RuntimeError(f"GitHub query failed: {diagnostic or 'gh returned no diagnostic'}")
        response = json.loads(result.stdout)
        errors = response.get("errors")
        # gh exits 1 for a partial GraphQL response. Only an unavailable
        # requested issue may fall back to its prior observation.
        missing_issues = errors and missing_issue_aliases and all(
            isinstance(error, dict) and error.get("type") == "NOT_FOUND"
            and isinstance(error.get("path"), list) and len(error["path"]) == 2
            and error["path"][0] in missing_issue_aliases and error["path"][1] == "issue"
            and response.get("data", {}).get(error["path"][0]) == {"issue": None}
            for error in errors
        )
        if (errors or result.returncode) and not missing_issues:
            raise RuntimeError(f"GitHub query failed: {errors or result.stderr.strip()}")
        data = response["data"]
        rate = data.pop("rateLimit")
        query_cost += rate["cost"]
        rate_remaining = rate["remaining"]
        return normalize_api_response(data)


def public_url(value: str | None) -> str | None:
    # Internal Copybara CL links are not public check-log links.
    return value if value and value.startswith("https://") else None


def feedback(pr: dict) -> dict:
    items = []
    complete = not pr["reviewThreads"]["pageInfo"]["hasNextPage"]
    for kind, key in (("comment", "comments"), ("review", "reviews")):
        connection = pr[key]
        complete &= not connection["pageInfo"]["hasPreviousPage"]
        items.extend({"kind": kind, **item} for item in connection["nodes"])
    for thread in pr["reviewThreads"]["nodes"]:
        complete &= not thread["comments"]["pageInfo"]["hasPreviousPage"]
        items.extend({"kind": "inline", "threadId": thread["id"],
                      "isResolved": thread["isResolved"], "isOutdated": thread["isOutdated"],
                      "path": thread["path"], "line": thread["line"], **item}
                     for item in thread["comments"]["nodes"])
    return {"complete": complete, "items": items}


def changed_feedback(current: dict, previous: dict) -> list[dict]:
    # checkedAt records an attribute observation, not acknowledgment of feedback.
    # Missing prior feedback therefore requires a backfill, regardless of age,
    # approval state, or whether an inline thread is resolved or outdated.
    prior = {item["id"]: item for item in previous.get("feedback", {}).get("items", [])}
    return [item for item in current["feedback"]["items"]
            if (item.get("author") or {}).get("login") != OWNER and prior.get(item["id"]) != item]


def changed_references(current: dict, previous: dict) -> list[dict]:
    # References are evidence to inspect, not inferred dependencies or imports.
    prior = {item["id"]: item for item in previous.get("crossReferences", {}).get("items", [])}
    return [item for item in current.get("crossReferences", {}).get("items", [])
            if prior.get(item["id"]) != item]


def older_merged_imports(pr: dict) -> list[dict]:
    """Find merged exports when the current source has no active or merged export."""
    if (pr.get("importPolicy", "copybara") == "none"
            or pr.get("status") not in {"open", "draft", "closed"} or not pr.get("importsComplete")):
        return []
    if pr["status"] != "closed" and (pr.get("revisionChanged") or pr.get("branchHead") not in {None, pr.get("head")}):
        return []
    imports = pr.get("imports", [])
    if any(item["sourceHead"] == pr["head"] and item["status"] != "closed" for item in imports):
        return []
    return [{key: item.get(key) for key in ("number", "url", "head", "sourceHead", "mergedAt")}
            for item in imports if item["status"] == "merged"]


def terminal_import_handoff(pr: dict, previous: dict, node: dict) -> dict | None:
    """Keep a newly observed source/export mismatch visible until inspected."""
    canonical = f"https://github.com/{REPO}/pull/{pr['number']}"
    if pr["url"] != canonical or pr.get("repo", REPO) != REPO:
        return None
    # Old registered snapshots have the source URL and fork owner, but no authorLogin.
    if pr.get("authorLogin", pr.get("headOwner") if node.get("url") == canonical else None) != OWNER:
        return None
    imports = older_merged_imports(pr)
    # Active sources can still ship a correction, including one missed by an
    # older collector. Only grandfather unchanged, previously closed sources.
    closed = pr.get("status") == "closed"
    if not imports or (closed and previous.get("status") == "closed" and not previous.get("terminalImportHandoff")
                       and previous.get("head") == pr["head"] and older_merged_imports(previous) == imports):
        return None
    delivered_or_pending = {"merged"} if closed else {"merged", "open", "draft"}
    if (verified_landing(pr, node.get("landedPatch"))
            or any(item["status"] in delivered_or_pending for item in import_lineage(pr, node.get("approvedPatch")))):
        return None
    followup = node.get("followup", {})
    if (followup.get("sourceHead") == pr["head"] and followup.get("owner") and followup.get("nextAction")
            and (at := followup.get("observedAt") or followup.get("reviewedAt"))
            and all(item["url"] in followup.get("evidence", []) for item in imports)):
        try:
            reviewed = datetime.fromisoformat(at.replace("Z", "+00:00"))
            source_at = pr.get("closedAt") if closed else pr.get("headIntroducedAt") or pr.get("headCommittedAt")
            if all(stamp and reviewed >= datetime.fromisoformat(stamp.replace("Z", "+00:00"))
                   for stamp in [source_at, *(item["mergedAt"] for item in imports)]):
                return None
        except (TypeError, ValueError):
            pass  # An undated disposition cannot acknowledge this observation.
    exports = ", ".join(f"#{item['number']}" for item in imports)
    return {"repo": REPO, "number": pr["number"], "url": canonical, "sourceHead": pr["head"],
            "imports": imports, "action": "inspect-terminal-import",
            "nextAction": f"Compare source {pr['head'][:9]} with the changes merged in {exports} and record any remaining work.",
            "posting": "Agent inspection only."}


def top_level_triage(item: dict, prior: dict, newly_observed: bool) -> bool:
    """A new top-level message needs reading before anyone can assign a reply."""
    if item["kind"] not in {"comment", "review"} or not (newly_observed or prior.get("needsTriage", prior.get("newOrChanged"))):
        return False
    body = item["body"].strip()
    if is_generic_review(body) or re.fullmatch(
            r"\[🤖\] Invalidating approval due to rebase as a means to notify @[\w-]+ to re-review\. "
            r"Current diff looks (?:identical to|different from) pre-rebase diff\.", body):
        return False
    return not re.fullmatch(r"\[🤖[^\]]*\] Review agent has no findings\.", body.partition("\n---\n")[0].strip())


def closed_supplier_pr(pr: dict, registered: Container[tuple[str, int]]) -> bool:
    repo = pr.get("repo", REPO)
    return pr["status"] == "closed" and repo != REPO and (repo, pr["number"]) in registered


def registry_source_indexes() -> tuple[
        dict[tuple[str, int], dict], dict[tuple[str, str, str], list[dict]]]:
    nodes = {(node["repo"], node["number"]): node
             for node in REGISTRY["nodes"] if node["type"] == "pr"}
    branches = defaultdict(list)
    for node in REGISTRY["nodes"]:
        if node["type"] == "branch" and all(node.get(field) for field in ("repo", "ref", "head")):
            branches[(node["repo"], node["ref"], node["head"])].append(node)
    return nodes, branches


def registered_source(source: dict, nodes: dict[tuple[str, int], dict],
                      branches: dict[tuple[str, str, str], list[dict]]) -> dict:
    if (node := nodes.get((source.get("repo", REPO), source["number"]))) is not None:
        return node
    # Published work may retain its owner in the original branch card.
    # A title or commit alone does not establish repository ownership.
    if not all(source.get(field) for field in ("headRepo", "ref", "head")):
        return {}
    matches = branches.get((source["headRepo"], source["ref"], source["head"]), [])
    match matches:
        case [branch]:
            return branch
        case _:
            return {}


def feedback_claimed(source: dict, item: dict, followup: dict, assigned: bool) -> bool:
    """Require current source and edit evidence before treating feedback as owned."""
    observed = bool(followup.get("observedAt") and item.get("updatedAt")
                    and datetime.fromisoformat(followup["observedAt"]) >= datetime.fromisoformat(item["updatedAt"]))
    unedited = bool(item.get("createdAt") and item.get("updatedAt") == item["createdAt"])
    linked = (followup.get("sourceHead") == source["head"]
              and any(url in followup.get("evidence", []) for url in equivalent_repository_urls(item["url"])))
    return bool(followup.get("owner") and (assigned and (observed or unedited) or observed and linked))


def feedback_evidence(value: object) -> object:
    """Exclude repository membership from consumed-feedback identity."""
    if isinstance(value, dict):
        return {key: feedback_evidence(item) for key, item in value.items() if key != "authorAssociation"}
    if isinstance(value, list):
        return [feedback_evidence(item) for item in value]
    return value


def reviewer_handoff(prs: list[dict], previous: dict) -> list[dict]:
    """Queue review feedback for triage without treating replies as resolution."""
    nodes, branches = registry_source_indexes()
    prior = {(pr.get("repo", REPO), pr["number"]): pr for source in previous.get("prs", [])
             for pr in (source, *source.get("imports", []))}
    pending = {(item["repo"], item["number"], item["id"]): item
               for item in previous.get("reviewerHandoff", [])}
    records = []
    discussions = [(source, pr) for source in prs if source.get("authorLogin") == OWNER
                   for pr in (source, *source.get("imports", []))
                   if (source["status"] in {"open", "draft"} and pr["status"] in {"open", "draft"})
                   or (source is pr and closed_supplier_pr(source, nodes))]
    for source, pr in discussions:
        closed = pr["status"] == "closed"
        key = pr.get("repo", REPO), pr["number"]
        current_discussion = pr is source or pr in import_lineage(source)
        node = registered_source(source, nodes, branches)
        followup = node.get("followup", {})
        old = {item["id"]: item for item in prior.get(key, {}).get("feedback", {}).get("items", [])}
        items = pr.get("feedback", {}).get("items", [])
        threads = {}
        for item in items:
            if item["kind"] == "inline" and (item.get("author") or {}).get("__typename") == "User":
                threads.setdefault(item["threadId"], []).append(item)
        latest = {thread: max(comments, key=lambda item: item["createdAt"])
                  for thread, comments in threads.items()}
        # Reuse the existing exact feedback disposition. Any new reply, changed
        # head or review invalidates it; observation time alone does not.
        binding = {field: pr.get(field) for field in (
            "reviewDecision", "approvedHead", "approvedAt", "headCommittedAt", "headIntroducedAt",
            "headHistoryComplete", "threads", "feedback")}
        binding["sourceHead"] = pr["head"]
        triaged = (pr.get("reviewsComplete") and pr.get("threads", {}).get("complete")
                   and pr.get("feedback", {}).get("complete") and node.get("head", pr["head"]) == pr["head"]
                   and any(record.get("reason") == "author-feedback" and record.get("action") != "batch-cleanup"
                           and feedback_evidence(record.get("binding")) == feedback_evidence(binding)
                           for record in followup.get("attentionDispositions", [])))
        rebase = current_rebase_request(pr, OWNER) if pr is source else None
        for item in items:
            # A maintainer can close a supplier PR and request a different fix
            # in its closing comment. Triage that message without reopening
            # the old PR’s inline code review.
            if closed and item["kind"] not in {"comment", "review"}:
                continue
            author = item.get("author") or {}
            bot_review = author.get("__typename") == "Bot" and item["kind"] in {"review", "inline"}
            if (not (author.get("__typename") == "User" or bot_review)
                    or author.get("login") == OWNER or not item.get("body", "").strip()):
                continue
            if bot_review:
                if closed or item.get("isResolved"):
                    continue
                if (item["kind"] == "inline" and (last := latest.get(item["threadId"]))
                        and (last.get("author") or {}).get("login") == OWNER
                        and last["createdAt"] >= item.get("updatedAt", item["createdAt"])):
                    continue
            changed = any(item.get(field) != old.get(item["id"], {}).get(field)
                          for field in ("body", "state", "updatedAt"))
            prior_record = pending.get((*key, item["id"]))
            awaiting_author = False
            if item["kind"] == "inline" and not bot_review:
                last = latest[item["threadId"]]
                if last["id"] == item["id"] and not item["isResolved"]:
                    awaiting_author = not triaged
                else:
                    edited = item["id"] in old and item.get("body") != old[item["id"]].get("body")
                    if item["isResolved"] and not edited and not (prior_record and not prior_record["awaitingAuthor"]):
                        continue
                    answered = ((last.get("author") or {}).get("login") == OWNER
                                and last["createdAt"] >= item.get("updatedAt", item["createdAt"]))
                    if answered or not (changed or prior_record and not prior_record["awaitingAuthor"]):
                        continue
            elif item["kind"] == "review" and item.get("state") == "DISMISSED":
                continue
            assignment = followup.get("actionableComment", {})
            assigned = matches_feedback_assignment(pr, item, assignment)
            is_rebase = item is rebase
            if is_rebase or assigned:
                awaiting_author = True
            elif prior_record and prior_record.get("rebaseRequested") and not changed:
                continue
            elif triaged:
                continue
            elif prior_record and prior_record.get("assigned") and not awaiting_author and not changed:
                continue  # An explicit top-level assignment was removed after owner triage.
            if not awaiting_author and not changed and not prior_record:
                continue
            # A PR's old owner or review label does not claim a new thread.
            # Match the current source, linked comment and the reviewer's last edit.
            worker = followup.get("owner")
            claimed = feedback_claimed(source, item, followup, assigned)
            # A cold inventory may contain years of comments. Queue newly seen or
            # edited feedback, and carry forward the exact untriaged observation.
            last_scan = previous.get("checkedAt")
            fresh = changed and (key in prior or bool(last_scan and item.get("updatedAt")
                    and datetime.fromisoformat(item["updatedAt"]) > datetime.fromisoformat(last_scan)))
            triage = top_level_triage(item, prior_record or {}, fresh) or (
                bot_review and item["kind"] == "inline" and (fresh or bool((prior_record or {}).get("needsTriage")))
            )
            inspect = (current_discussion and not awaiting_author and not claimed and triage
                       and not any(reply.get("kind") == "reply" and reply.get("url") == item["url"]
                                   and (reply.get("postedURL") or reply.get("outcome") in {"posted", "answered-separately"})
                                   and reply.get("at")
                                   and datetime.fromisoformat(reply["at"]) >= datetime.fromisoformat(item["updatedAt"])
                                   for reply in node.get("settledReviews", [])))
            if closed and not inspect:
                continue
            claim = {}
            if awaiting_author:
                claim = {"claimed": claimed, "overdue": bool(not claimed and prior_record
                         and prior_record["awaitingAuthor"] and prior_record.get("feedbackComplete")
                         and pr.get("feedback", {}).get("complete") and prior_record["head"] == pr["head"] and not changed)}
            records.append({"repo": key[0], "number": key[1], "head": pr["head"], "sourceNumber": source["number"],
                            "owner": "Agent" if inspect or awaiting_author and not claimed else worker, **claim, "kind": item["kind"], "id": item["id"],
                            **({"needsTriage": inspect} if bot_review or item["kind"] in {"comment", "review"} else {}),
                            **({"automated": True} if bot_review else {}),
                            **({"rebaseRequested": True} if is_rebase else {}),
                            **({"createdAt": item["createdAt"]} if item.get("createdAt") else {}),
                            "url": item["url"], "author": author["login"], "updatedAt": item.get("updatedAt"),
                            "newOrChanged": changed, "awaitingAuthor": awaiting_author, "assigned": assigned or awaiting_author,
                            "feedbackComplete": pr.get("feedback", {}).get("complete", False),
                            "action": "Read the complete thread and route substantive feedback to its owner before qualification or routine CI work; do not post an automatic acknowledgement."})
        if not pr.get("feedback", {}).get("complete"):
            visible = {item["id"] for item in items}
            for identity, record in pending.items():
                if (identity[:2] != key or identity[2] in visible
                        or closed and (record.get("automated") or not record.get("needsTriage"))):
                    continue
                retained = {**record, "head": pr["head"], "newOrChanged": False, "feedbackComplete": False}
                if record.get("needsTriage") and not current_discussion:
                    retained["needsTriage"] = False
                if record.get("awaitingAuthor"):
                    # Retained records already passed the visible-message checks.
                    # Preserve known dates across repeated incomplete responses.
                    known = {**old.get(record["id"], {}), **record}
                    assigned = matches_feedback_binding(pr, known, followup.get("actionableComment", {}))
                    claimed = record["head"] == pr["head"] and feedback_claimed(source, known, followup, assigned)
                    retained.update(owner=followup.get("owner") if claimed else "Agent", claimed=claimed,
                                    overdue=bool(not claimed and record["head"] == pr["head"] and record.get("overdue")))
                    if known.get("createdAt"):
                        retained["createdAt"] = known["createdAt"]
                else:
                    retained["owner"] = "Agent" if retained.get("needsTriage") else followup.get("owner")
                records.append(retained)
    return sorted(records, key=lambda item: (not item["awaitingAuthor"], item.get("updatedAt") or "", item["url"]))


def posted_review(pr: dict, node: dict, previous: dict) -> dict | None:
    """Register a delivered review, not permission to post one or another author's comment."""
    if pr["status"] not in {"open", "draft"} or not pr.get("authorLogin") or pr["authorLogin"] == OWNER:
        return None
    urls = {review.get("postedURL") or review.get("url") for review in node.get("settledReviews", [])
            if review["kind"] == "review" and review["outcome"] == "approved"}
    if not urls:
        return None
    receipts = [{"url": item["url"], "id": item["id"], "at": item.get("submittedAt") or item["createdAt"]}
                for item in pr["feedback"]["items"]
                if item["url"] in urls and item["kind"] in {"review", "inline"}
                and (item.get("author") or {}).get("login") == OWNER
                and item["author"].get("__typename") == "User"]
    # A previously verified receipt can fall outside the bounded feedback page.
    if (receipt := previous.get("postedReview")) and receipt["url"] in urls:
        receipts.append(receipt)
    return min(receipts, key=lambda item: (item["at"], item["url"]), default=None)


def review_watches() -> dict:
    watches = {(node["repo"], node["number"]): node["reviewWatch"]
               for node in REGISTRY["nodes"] if node.get("reviewWatch", {}).get("owner")}
    for investigation in REGISTRY.get("investigations", []):
        if watch := investigation.get("reviewWatch"):
            watches.update(((watch["repo"], number), watch) for number in watch["numbers"])
    return watches


def external_review_prs(prs: list[dict]) -> list[dict]:
    """Observe reviews without treating other authors' PRs as our deliveries."""
    pending = review_watches().keys() - {(pr.get("repo", REPO), pr["number"]) for pr in prs}
    records = []
    for repo in sorted({repo for repo, _ in pending}):
        numbers = sorted(number for watched_repo, number in pending if watched_repo == repo)
        for raw in fetch_numbers(numbers, timeline=False, repo=repo).values():
            pr = normalize(raw)
            records.append({key: pr[key] for key in ("repo", "number", "url", "head", "status", "authorLogin", "feedback")})
    return records


def review_watch_report(prs: list[dict], previous: dict) -> list[dict]:
    """Route explicit review subscriptions using the existing snapshot cursor."""
    watches = review_watches()
    prior = {(pr.get("repo", REPO), pr["number"]): pr
             for collection in ("prs", "reviewPRs") for pr in previous.get(collection, [])}
    events = []
    for pr in prs:
        key = pr.get("repo", REPO), pr["number"]
        if not (watch := watches.get(key)):
            continue
        old = prior.get(key, {})
        old_items = {item["id"]: item for item in old.get("feedback", {}).get("items", [])}
        feedback = [item for item in changed_feedback(pr, old)
                    if item.get("body", "").strip()
                    and any(item.get(field) != old_items.get(item["id"], {}).get(field)
                            for field in ("body", "state", "updatedAt"))]
        if pr["head"] == old.get("head") and pr["status"] == old.get("status") and not feedback:
            continue
        events.append({"repo": key[0], "number": key[1], "url": pr["url"], "head": pr["head"],
                       "previousHead": old.get("head"), "status": pr["status"],
                       "owner": watch["owner"], "reviewers": watch["reviewers"],
                       "feedbackComplete": pr["feedback"]["complete"],
                       "feedback": [{field: item.get(field) for field in ("id", "kind", "url", "updatedAt")}
                                    for item in feedback]})
    return events


def review_watch_handoff(prs: list[dict], previous: dict) -> list[dict]:
    """Keep feedback addressed to our reviewer separate from work owed by the PR author."""
    watches = review_watches()
    nodes = {(node.get("repo"), node.get("number")): node for node in REGISTRY["nodes"]}
    mention = re.compile(r"(?<![\w-])@" + re.escape(OWNER) + r"(?![\w-])", re.I)
    previous_prs = {(pr.get("repo", REPO), pr["number"]): pr for collection in ("prs", "reviewPRs")
                    for pr in previous.get(collection, [])}
    records = []
    for pr in prs:
        key = pr.get("repo", REPO), pr["number"]
        node = nodes.get(key, {})
        followup = node.get("followup", {})
        watch = watches.get(key, {})
        if not watch and (receipt := pr.get("postedReview")):
            watch = {"since": receipt["at"], "owner": followup.get("owner", "Agent"),
                     "inspected": node.get("reviewWatch", {}).get("inspected", [])}
        if (not watch.get("since") or pr["status"] not in {"open", "draft"}
                or not pr.get("authorLogin") or pr["authorLogin"] == OWNER):
            continue
        prior = {entry["id"]: entry for entry in previous.get("reviewWatchHandoff", [])
                 if (entry["repo"], entry["number"]) == key}
        # A successfully inspected message leaves reviewWatchHandoff. Keep
        # its verified first observation across later changes of the PR head.
        old_heads = previous_prs.get(key, {}).get("inspectedReviewHeads", {})
        inspected_heads = {} if pr["feedback"]["complete"] else old_heads.copy()
        items = pr["feedback"]["items"]
        threads = {}
        for item in items:
            if item["kind"] == "inline":
                threads.setdefault(item["threadId"], []).append(item)
        complete = pr["feedback"]["complete"]
        for item in items:
            author = item.get("author") or {}
            old = prior.get(item["id"], {})
            if (author.get("__typename") != "User" or author["login"] == OWNER
                    or not item.get("body", "").strip() or item.get("state") == "DISMISSED"
                    or item["updatedAt"] < watch["since"]):
                continue
            thread = threads.get(item.get("threadId"), [])
            root = min(thread, key=lambda msg: msg["createdAt"]) if thread and complete else None
            if thread and any((msg.get("author") or {}).get("login") == OWNER
                              and msg["createdAt"] > item["updatedAt"] for msg in thread):
                continue
            direct = root and (root.get("author") or {}).get("login") == OWNER
            before = [msg for msg in thread if msg["createdAt"] < item["createdAt"]
                      and (msg.get("author") or {}).get("__typename") == "User"]
            follows_reviewer = before and max(before, key=lambda msg: msg["createdAt"])["author"]["login"] == OWNER
            if not (direct or follows_reviewer or mention.search(item["body"]) or (not complete and old)):
                continue
            review_head = (item.get("commit") or {}).get("oid")
            first_head = old.get("firstObservedHead") or old_heads.get(item["id"]) or pr["head"]
            if any(ack["id"] == item["id"] and ack["url"] == item["url"]
                   and ack["updatedAt"] == item["updatedAt"]
                   and ack["head"] == (review_head or first_head) and ack.get("evidence")
                   for ack in watch.get("inspected", [])):
                if not review_head:
                    inspected_heads[item["id"]] = first_head
                continue
            assigned = matches_feedback_assignment(pr, item, followup.get("actionableComment", {}))
            current_action = (followup.get("sourceHead") == pr["head"] and item["url"] in followup.get("evidence", [])
                              and followup.get("observedAt") and datetime.fromisoformat(followup["observedAt"])
                              >= datetime.fromisoformat(item["updatedAt"]))
            action = followup.get("nextAction") if current_action else None
            records.append({"repo": key[0], "number": key[1], "head": pr["head"],
                            "action": action or "Read the reply on this review and follow up on the current revision.",
                            "claimed": bool(action and followup.get("owner")),
                            "firstObservedHead": first_head, "reviewHead": review_head,
                            "kind": item["kind"], "id": item["id"], "url": item["url"],
                            "author": author["login"], "updatedAt": item["updatedAt"],
                            "threadId": item.get("threadId"), "rootURL": root["url"] if root else old.get("rootURL"),
                            "rootId": root["id"] if root else old.get("rootId"),
                            "owner": followup["owner"] if assigned or action and followup.get("owner") else watch["owner"], "assigned": assigned,
                            "feedbackComplete": complete})
        if not complete:
            visible = {item["id"] for item in items}
            for identity, entry in prior.items():
                if identity in visible:
                    continue
                retained = {**entry, "head": pr["head"], "feedbackComplete": False}
                if entry["head"] != pr["head"]:
                    retained.update(claimed=False, owner=watch["owner"],
                                    action="Recheck the earlier reply against the new revision.")
                records.append(retained)
        if inspected_heads:
            pr["inspectedReviewHeads"] = inspected_heads
        else:
            pr.pop("inspectedReviewHeads", None)
    return sorted(records, key=lambda entry: (entry["updatedAt"], entry["url"]))


def current_check_attempts(contexts: list[dict]) -> tuple[list[dict], list[dict]]:
    """Separate older attempts only when the provider identifies the workflow."""
    latest: dict[tuple[str, str, str], tuple[int, int]] = {}
    identities = []
    for check in contexts:
        key = check.get("appId"), check.get("workflowId"), check["name"]
        rank = check.get("runNumber"), check.get("runAttempt")
        identified = (check.get("kind") == "check-run" and all(isinstance(value, str) and value for value in key)
                      and all(type(value) is int and value > 0 for value in rank))
        identity = (key, rank) if identified else None
        identities.append(identity)
        if identity is not None:
            latest[key] = max(latest.get(key, rank), rank)
    current, superseded = [], []
    for check, identity in zip(contexts, identities):
        # Retain every job at the newest rank, including equal-name matrix jobs.
        destination = superseded if identity is not None and identity[1] < latest[identity[0]] else current
        destination.append(check)
    return current, superseded


def mergeability_fields(pr: dict) -> dict:
    branch = pr.get("headRef")
    if branch and (branch["name"] != pr["headRefName"]
                   or not re.fullmatch(r"[a-f0-9]{40}", branch["target"]["oid"])):
        raise RuntimeError(f"PR #{pr['number']} has an invalid source branch identity")
    # An open PR's baseRefOid can stay at its original revision as master advances.
    base = pr["baseRefOid"]
    if pr["state"] == "OPEN":
        target = pr["baseRef"]
        base = target["target"]["oid"] if target else None
    return {"base": base, "branchHead": branch["target"]["oid"] if branch else None,
            "mergeable": pr["mergeable"], "mergeState": pr["mergeStateStatus"],
            "mergeabilityCheckedAt": pr.get("_mergeabilityRetrievedAt", pr["_retrievedAt"])}


def normalize(pr: dict, previous: dict | None = None) -> dict:
    commits = pr["commits"]["nodes"]
    if len(commits) != 1 or commits[0]["commit"]["oid"] != pr["headRefOid"]:
        raise RuntimeError(f"PR #{pr['number']} head changed during retrieval")
    rollup = commits[0]["commit"]["statusCheckRollup"]
    # GitHub returned this exact commit. A null rollup means it has no
    # published checks; there is no aggregate state or passing result.
    checks = {"state": None, "total": 0, "reportedTotal": 0, "supersededContexts": [],
              "complete": True, "contexts": []}
    if rollup is not None:
        connection = rollup["contexts"]
        contexts = []
        for item in connection["nodes"]:
            if item["__typename"] == "CheckRun":
                state = item["conclusion"] if item["status"] == "COMPLETED" else item["status"]
                suite = item["checkSuite"]
                app = suite.get("app") or {}
                run = suite.get("workflowRun") or {}
                workflow = run.get("workflow") or {}
                # This repository-owned workflow requests reviewers; it does not
                # validate contributor source. Keep its raw outcome observable.
                context = {"id": item["id"], "name": item["name"], "state": state or "UNKNOWN",
                                 "url": public_url(item["detailsUrl"]), "kind": "check-run",
                                 "app": app.get("name"), "appSlug": app.get("slug"), "appId": app.get("id"),
                                 "workflow": workflow.get("name"), "workflowId": workflow.get("id"),
                                 "runNumber": run.get("runNumber"), "runAttempt": run.get("runAttempt")}
                context["purpose"] = check_purpose(context)
                contexts.append(context)
            else:
                context = {"id": item["id"], "name": item["context"], "state": item["state"],
                           "url": public_url(item["targetUrl"]), "description": item.get("description"),
                           "app": None, "kind": "status", "purpose": "validation"}
                if item["context"] in {"import/copybara", "feedback/copybara"}:
                    internal = re.fullmatch(r"https?://cl/([1-9][0-9]*)/?", item["targetUrl"] or "")
                    if internal:
                        context.update(internalCL=internal[1], url=None)
                contexts.append(context)
        current, superseded = current_check_attempts(contexts)
        checks = {"state": rollup["state"], "total": connection["totalCount"] - len(superseded),
                  "reportedTotal": connection["totalCount"], "supersededContexts": superseded,
                  "complete": not connection["pageInfo"]["hasNextPage"], "contexts": current}
    threads = pr["reviewThreads"]
    normalized = {
        "number": pr["number"], "repo": pr["repository"]["nameWithOwner"], "title": pr["title"], "url": pr["url"],
        "status": "draft" if pr["isDraft"] and pr["state"] == "OPEN" else pr["state"].lower(),
        "ref": pr["headRefName"], "head": pr["headRefOid"], **mergeability_fields(pr),
        "headCommittedAt": commits[0]["commit"]["committedDate"],
        "headHistoryComplete": "headHistory" in pr,
        "headRebasedFrom": next(((e.get("beforeCommit") or {}).get("oid")
                                 for e in pr.get("headHistory", {}).get("nodes", [])
                                 if (e.get("afterCommit") or {}).get("oid") == pr["headRefOid"]), None),
        "headIntroducedAt": max((event["createdAt"] for event in pr.get("headHistory", {}).get("nodes", [])
                                 if (event.get("afterCommit") or {}).get("oid") == pr["headRefOid"]), default=None),
        "headOwner": (pr["headRepository"] or {}).get("owner", {}).get("login"),
        "headRepo": (pr["headRepository"] or {}).get("nameWithOwner"),
        "authorLogin": (pr.get("author") or {}).get("login"),
        "updatedAt": pr["updatedAt"], "createdAt": pr["createdAt"],
        "mergedAt": pr["mergedAt"], "closedAt": pr["closedAt"],
        "mergeCommit": (pr.get("mergeCommit") or {}).get("oid"),
        "githubReviewDecision": pr["reviewDecision"],
        "reviewsComplete": not pr["reviews"]["pageInfo"]["hasPreviousPage"],
        "commentsComplete": not pr["comments"]["pageInfo"]["hasPreviousPage"],
        "reviewDismissals": {"complete": not pr.get("reviewDismissals", {}).get("pageInfo", {}).get("hasPreviousPage", True),
                             "items": pr.get("reviewDismissals", {}).get("nodes", [])},
        "reviewRequests": [item["requestedReviewer"] for item in pr["reviewRequests"]["nodes"] if item["requestedReviewer"]],
        "codeOwnerRequests": [(item["requestedReviewer"] or {})["login"] for item in pr["reviewRequests"]["nodes"]
                              if item.get("asCodeOwner") and (item.get("requestedReviewer") or {}).get("login")],
        "reviewRequestsComplete": not pr["reviewRequests"]["pageInfo"]["hasNextPage"],
        "labels": [label["name"] for label in pr["labels"]["nodes"]],
        "labelsComplete": not pr["labels"]["pageInfo"]["hasNextPage"],
        "labelHistory": {"complete": not pr.get("labelHistory", {}).get("pageInfo", {}).get("hasPreviousPage", True),
                         "items": pr.get("labelHistory", {}).get("nodes", [])},
        "threads": {"unresolved": sum(not thread["isResolved"] for thread in threads["nodes"]),
                    "total": threads["totalCount"], "complete": not threads["pageInfo"]["hasNextPage"]},
        "feedback": feedback(pr),
        "checks": checks,
    }

    if request := current_rebase_request(normalized, OWNER):
        # A normal push can introduce a preexisting commit without producing a
        # force-push event. A request already observed on the old public head
        # stays bound to it, including on subsequent snapshots of the new head.
        prior = previous or {}
        old_request = next((row for row in prior.get("feedback", {}).get("items", [])
                            if row.get("id") == request["id"] and row.get("updatedAt") == request["updatedAt"]), None)
        prior_binding = prior.get("rebaseRequest", {})
        head = normalized["head"]
        if old_request and prior.get("head"):
            head = (prior_binding.get("head") if prior_binding.get("id") == request["id"]
                    and prior_binding.get("updatedAt") == request["updatedAt"] else prior["head"])
        normalized["rebaseRequest"] = {"id": request["id"], "head": head, "updatedAt": request["updatedAt"]}
    if timeline := pr.get("timelineItems"):
        normalized["crossReferences"] = {
            "complete": not timeline["pageInfo"]["hasPreviousPage"],
            "items": [event for event in timeline["nodes"]
                      if (source := event.get("source") or {}).get("__typename") == "PullRequest"
                      and source.get("repository", {}).get("isPrivate") is False],
        }
    if "reviewTimeline" in pr:
        timeline = pr["reviewTimeline"]
        kinds = {"ReviewRequestedEvent": "request", "ReviewRequestRemovedEvent": "remove",
                 "ReadyForReviewEvent": "ready", "ReopenedEvent": "reopen"}
        normalized["reviewTimeline"] = {"complete": not timeline["pageInfo"]["hasPreviousPage"],
            "items": [{"kind": kinds[e["__typename"]], "id": e["id"], "at": e["createdAt"],
                       "actor": e["actor"], "reviewer": e.get("requestedReviewer")} for e in timeline["nodes"]]}
    if "files" in pr:
        normalized["files"] = [f["path"] for f in pr["files"]["nodes"]]
        normalized["filesComplete"] = not pr["files"]["pageInfo"]["hasNextPage"]
        if all(all(key in file for key in ("additions", "deletions", "changeType"))
               for file in pr["files"]["nodes"]):
            normalized["fileChanges"] = {"head": pr["headRefOid"],
                                         "complete": normalized["filesComplete"],
                                         "items": pr["files"]["nodes"]}
    if (opinions := pr.get("latestOpinionatedReviews")) is not None:
        normalized["reviewOpinions"] = {"head": pr["headRefOid"],
                                        "complete": not opinions["pageInfo"]["hasNextPage"],
                                        "items": opinions["nodes"]}
    for field in ("additions", "deletions", "changedFiles"):
        if field in pr:
            normalized[field] = pr[field]
    return with_review_decision(normalized)


def fetch_numbers(numbers: list[int], timeline: bool, repo: str = REPO, *, team_details: bool = True) -> dict[int, dict]:
    result = {}
    owner, name = repo.split("/")
    # Reminder decisions need individual reviews, not organization team names.
    selected_fields = FIELDS if team_details else FIELDS.replace(" ... on Team { name slug }", "")
    if timeline:
        selected_fields += OUTREACH_FIELDS if repo == "google/gvisor" else FILE_FIELDS
    for start in range(0, len(numbers), PR_BATCH_SIZE):
        print(json.dumps({"prBatch": {"repo": repo, "numbers": numbers[start:start + PR_BATCH_SIZE],
                                      "nextRequest": requests + 1}}), flush=True)
        fields = " ".join(f"p{number}:pullRequest(number:{number}){{{selected_fields}{TIMELINE if timeline else 'body'}}}"
                          for number in numbers[start:start + PR_BATCH_SIZE])
        response = graphql(f'query {{ repository(owner:"{owner}",name:"{name}") {{ {fields} }} }}')
        for pr in response["repository"].values():
            if pr is None:
                raise RuntimeError("A tracked public PR was unavailable; previous snapshot is unchanged")
            pr["_retrievedAt"] = datetime.now(timezone.utc).isoformat()
            result[pr["number"]] = pr
    return result


def fetch_registered_prs(repositories: set[str]) -> dict[tuple[str, int], dict]:
    """Batch selected supplier PRs across repositories without broad discovery."""
    identities = registered_pr_identities(REGISTRY, repositories)
    result = {}
    for start in range(0, len(identities), PR_BATCH_SIZE):
        batch = {f"r{index}": identity for index, identity in
                 enumerate(identities[start:start + PR_BATCH_SIZE])}
        fields = []
        for alias, (repo, number) in batch.items():
            owner, name = repo.split("/")
            fields.append(f'{alias}:repository(owner:"{owner}",name:"{name}"){{'
                          f'pullRequest(number:{number}){{{FIELDS}{TIMELINE}}} visibility}}')
        print(json.dumps({"registeredPRBatch": {"identities": list(batch.values()),
                                                "nextRequest": requests + 1}}), flush=True)
        response = graphql("query {" + " ".join(fields) + "}")
        if set(response) != set(batch):
            raise RuntimeError("Registered PR inventory is incomplete; previous snapshot is unchanged")
        for alias, identity in batch.items():
            repository = response[alias] or {}
            pr = repository.get("pullRequest")
            if repository.get("visibility") != "PUBLIC" or not pr or (pr["repository"]["nameWithOwner"], pr["number"]) != identity:
                raise RuntimeError(f"Registered PR {identity} was unavailable or mismatched; previous snapshot is unchanged")
            pr["_retrievedAt"] = datetime.now(timezone.utc).isoformat()
            result[identity] = pr
    return result


def import_source(candidate: dict, source_url: str, head_owner: str | None, head_ref: str, repo: str = REPO) -> str | None:
    if repository_identity(candidate.get("repository", {}).get("nameWithOwner", "")) != repo or (candidate.get("author") or {}).get("login") != "copybara-service":
        return None
    urls = "(?:" + "|".join(re.escape(url) for url in equivalent_repository_urls(source_url)) + ")"
    footer = re.compile(r"FUTURE_COPYBARA_INTEGRATE_REVIEW=" + urls
                        + " from " + re.escape(f"{head_owner}:{head_ref}")
                        + r" ([0-9a-f]{40})")
    heads = {match[1] for line in candidate["body"].splitlines() if (match := footer.fullmatch(line.strip()))}
    if len(heads) > 1:
        raise RuntimeError(f"Import #{candidate['number']} contains ambiguous source revisions")
    return next(iter(heads), None)


def open_inventory(repo: str = REPO) -> tuple[dict[int, str | None], dict]:
    """Discover new author PRs and reopened tracked sources/imports together."""
    owner, name = repo.split("/")
    cursor = None
    numbers = {}
    total = None
    checks = {}
    watches = [(item["id"], item["defaultBranchCheck"]["context"])
               for item in REGISTRY.get("investigations", [])
               if repo == REPO and item.get("defaultBranchCheck") and item.get("status") == "active"]
    fields = " ".join(f"c{i}:context(name:{json.dumps(context)}) {{ context state targetUrl description }}"
                      for i, (_, context) in enumerate(watches))
    while True:
        print(json.dumps({"openInventoryPage": {"repo": repo, "offset": len(numbers),
                                                "nextRequest": requests + 1}}), flush=True)
        query = """query($owner:String!,$name:String!,$after:String) {
          repository(owner:$owner,name:$name) {
            DEFAULT_BRANCH_CHECKS
            pullRequests(states:OPEN,first:100,after:$after) {
              totalCount pageInfo { hasNextPage endCursor }
              nodes { number author { login } }
            }
          }
        }"""
        # Read the branch name, commit and exact watched contexts together on
        # the first inventory page. Later pages may observe a different tip.
        branch_field = ("defaultBranchRef { name target { ... on Commit { oid status { "
                        + fields + " } } } }" if fields and cursor is None else "")
        repository = graphql(query.replace("DEFAULT_BRANCH_CHECKS", branch_field),
                             {"owner": owner, "name": name, "after": cursor})["repository"]
        if branch_field and (branch := repository.get("defaultBranchRef")):
            tip = branch["target"]
            for index, (identity, context) in enumerate(watches):
                status = (tip.get("status") or {}).get(f"c{index}")
                if status and status["context"] != context:
                    raise RuntimeError("Default-branch status context did not match the investigation")
                checks[identity] = {"branch": branch["name"], "head": tip["oid"], "context": context,
                                    "state": status["state"] if status else "MISSING",
                                    "url": public_url(status.get("targetUrl")) if status else None,
                                    "description": status.get("description") if status else None}
        found = repository["pullRequests"]
        if total is not None and total != found["totalCount"]:
            raise RuntimeError("Open PR inventory changed during retrieval")
        total = found["totalCount"]
        for item in found["nodes"]:
            if item["number"] in numbers:
                raise RuntimeError("Duplicate open PR in paginated inventory")
            numbers[item["number"]] = (item["author"] or {}).get("login")
        if not found["pageInfo"]["hasNextPage"]:
            break
        next_cursor = found["pageInfo"]["endCursor"]
        if not next_cursor or next_cursor == cursor:
            raise RuntimeError("Open PR inventory did not advance")
        cursor = next_cursor
    if len(numbers) != total:
        raise RuntimeError("Open PR inventory is incomplete")
    return numbers, checks


def needs_refresh(number: int, previous: dict[int, dict], open_numbers: dict[int, str | None]) -> bool:
    """Terminal history keeps its observation time until its PR reopens."""
    return number in open_numbers or previous.get(number, {}).get("status") not in {"closed", "merged"}


def recheck_unknown_mergeability(prs: list[dict], repo: str = REPO, *, request_limit: int | None = None) -> dict[str, object]:
    """Give GitHub's asynchronous calculation one bounded, head-checked read."""
    unknown = {pr["number"]: pr for pr in prs
               if pr["state"] == "OPEN" and pr["mergeable"] == "UNKNOWN"}
    if not unknown:
        return {"status": "not-needed", "numbers": []}
    owner, name = repo.split("/")
    # Report the original candidate inventory; per-PR observations record which
    # batches actually completed if transport or the request budget stops us.
    numbers = sorted(unknown)
    limit = REQUEST_LIMIT if request_limit is None else request_limit
    read = graphql if request_limit is None else partial(graphql, request_limit=limit)
    for start in range(0, len(numbers), MERGEABILITY_BATCH_SIZE):
        if requests >= limit:
            return {"status": "budget-exhausted", "numbers": numbers}
        batch = numbers[start:start + MERGEABILITY_BATCH_SIZE]
        # mergeStateStatus includes branch protection and checks. Asking for it
        # here times out large batches even when the conflict result is ready.
        fields = " ".join(f"p{number}:pullRequest(number:{number}){{number headRefOid headRef{{name target{{oid}}}} baseRef{{name target{{oid}}}} state mergeable}}"
                          for number in batch)
        try:
            response = read(f'query {{ repository(owner:"{owner}",name:"{name}") {{ {fields} }} }}')["repository"]
        except GitHubTransportError as error:
            # Preserve successful batches; the unavailable batch keeps its
            # primary UNKNOWN observations and their original timestamps.
            print(f"Mergeability recheck unavailable; retaining valid observations: {error}", file=sys.stderr)
            return {"status": "unavailable", "numbers": numbers}
        retrieved_at = datetime.now(timezone.utc).isoformat()
        if set(response) != {f"p{number}" for number in batch}:
            raise RuntimeError("Mergeability recheck inventory is incomplete; previous snapshot is unchanged")
        for number in batch:
            pr = unknown[number]
            result = response[f"p{number}"]
            if (not result or result["number"] != number or result["headRefOid"] != pr["headRefOid"]
                    or result["state"] != pr["state"]):
                raise RuntimeError(f"PR #{number} changed during mergeability recheck; previous snapshot is unchanged")
            if result["mergeable"] not in {"MERGEABLE", "CONFLICTING", "UNKNOWN"}:
                raise RuntimeError(f"Unexpected mergeability for PR #{number}; previous snapshot is unchanged")
            # GitHub computes mergeability asynchronously. If the destination
            # moved between reads, we cannot associate the verdict with its tip.
            base = result["baseRef"]
            mergeable = result["mergeable"] if base and base == pr["baseRef"] else "UNKNOWN"
            pr.update(baseRef=base, headRef=result.get("headRef"), mergeable=mergeable,
                      mergeStateStatus="UNKNOWN", _mergeabilityRetrievedAt=retrieved_at)
    return {"status": "completed", "numbers": numbers}


def recheck_snapshot_mergeability(raw_prs: list[dict], rows: list[dict], repo: str, *,
                                request_limit: int | None = None) -> dict[str, object]:
    result = recheck_unknown_mergeability(raw_prs, repo, request_limit=request_limit)
    observed = {pr["number"]: pr for pr in raw_prs if "_mergeabilityRetrievedAt" in pr}
    for row in rows:
        if pr := observed.get(row["number"]):
            if row["head"] != pr["headRefOid"]:
                raise RuntimeError(f"PR #{row['number']} changed during mergeability recheck; previous snapshot is unchanged")
            row.update(mergeability_fields(pr), checkedAt=pr["_mergeabilityRetrievedAt"])
            if row["mergeable"] != "UNKNOWN":
                row["mergeabilityObservation"] = remember_mergeability(row, {}, row["checkedAt"])
        # GitHub can return UNKNOWN again for an unchanged pair of commits.
        prior = row.get("mergeabilityObservation")
        if (row.get("status") == "open" and row.get("mergeable") == "UNKNOWN" and prior
                and row.get("branchHead") == row["head"] == prior["head"]
                and row.get("base") and row["base"] == prior["base"]):
            row.update(mergeable=prior["state"], mergeabilityCheckedAt=prior["checkedAt"])
    return result


def recheck_changed_master(previous: dict, inventories: dict, prs: list[dict], refreshed: dict) -> dict | None:
    """Recheck current open sources and matching exports once after master advances."""
    repo = "google/gvisor"
    if repo not in inventories:
        return None
    raw = {number: row for (owner, number), row in refreshed.items() if owner == repo}
    heads = {base["target"]["oid"] for row in raw.values()
             if row["state"] == "OPEN" and (base := row.get("baseRef")) and base["name"] == "master"}
    if len(heads) != 1:
        return None
    master = heads.pop()
    inventory = inventories[repo]
    inventory["masterHead"] = master
    old = previous.get("limits", {}).get("repositories", {}).get(repo, {}).get("masterHead")
    if not old:
        # Snapshots written before masterHead recorded the tip with the default-branch checks.
        watches = {item["id"] for item in REGISTRY.get("investigations", [])
                   if item.get("defaultBranchCheck") and item.get("repo", REPO) == repo}
        prior = {row["head"] for identity, row in previous.get("defaultBranchChecks", {}).items()
                 if identity in watches and row["branch"] == "master"}
        old = prior.pop() if len(prior) == 1 else None
    if not old or old == master or inventory["mergeabilityRecheck"]["status"] != "budget-exhausted":
        return None

    sources = [pr for pr in prs if pr.get("repo", REPO) == repo]
    numbers = set()
    for source in sources:
        if source["status"] != "open" or source.get("branchHead") != source["head"]:
            continue
        for row in [source, *(pr for pr in source["imports"] if pr["matchesSourceHead"])]:
            if (row["status"] == "open" and row["mergeable"] == "UNKNOWN" and row["base"] == master
                    and row["branchHead"] == row["head"] and row["number"] in raw
                    and raw[row["number"]].get("baseRef") == {"name": "master", "target": {"oid": master}}
                    and "_mergeabilityRetrievedAt" not in raw[row["number"]]):
                numbers.add(row["number"])
    if not numbers:
        return None
    rows = [row for source in sources for row in [source, *source["imports"]] if row["number"] in numbers]
    start, cost = requests, query_cost
    result = recheck_snapshot_mergeability([raw[n] for n in numbers], rows, repo,
                                          request_limit=REQUEST_LIMIT + MASTER_RECHECK_REQUESTS)
    return {**result, "previousMaster": old, "master": master, "requests": requests - start, "graphqlCost": query_cost - cost}


def collect_repository(repo: str, policy: str, previous: dict,
                       registered: dict[tuple[str, int], dict] | None = None) -> tuple[list[dict], dict, dict, dict, dict]:
    numbers = {node["number"] for node in REGISTRY["nodes"]
               if node["type"] == "pr" and node["repo"] == repo}
    prior_sources = {pr["number"]: pr for pr in previous.get("prs", []) if pr.get("repo", REPO) == repo}
    prior_imports = {pr["number"]: pr for source in prior_sources.values() for pr in source.get("imports", [])}
    registered_only = registered is not None
    branch_checks = {}
    if registered_only:
        # Refresh even terminal registered PRs: without discovery this is also
        # how a reopening becomes visible. Never fetch unrelated repository PRs.
        open_numbers = {}
        refresh_numbers = numbers
    else:
        numbers.update(prior_sources)
        open_numbers, branch_checks = open_inventory(repo)
        numbers.update(number for number, author in open_numbers.items() if author == OWNER)
        refresh_numbers = {number for number in numbers if needs_refresh(number, prior_sources, open_numbers)}
    originals = ({number: registered[repo, number] for number in refresh_numbers}
                 if registered is not None
                 else fetch_numbers(sorted(refresh_numbers), timeline=True, repo=repo))
    relations = {number: {pr["number"]: pr["sourceHead"]
                          for pr in prior_sources.get(number, {}).get("imports", [])}
                 for number in numbers}
    timeline_relations = {}
    changed_relations = set()
    for number, pr in originals.items():
        matches = {}
        for event in pr.get("timelineItems", {}).get("nodes", []):
            if policy != "copybara":
                continue
            candidate = event.get("source") or {}
            head_owner = (pr["headRepository"] or {}).get("owner", {}).get("login")
            if head := import_source(candidate, pr["url"], head_owner, pr["headRefName"], repo):
                matches[candidate["number"]] = head
        timeline_relations[number] = matches
        changed_relations.update(other for other, head in matches.items() if relations[number].get(other) != head)
        relations[number].update(matches)
    # Historical associations stay visible. An active or reopened import still
    # gets a full observation even when its original source PR is terminal.
    import_numbers = {other for matches in relations.values() for other in matches}
    imported = fetch_numbers(sorted(other for other in import_numbers
                                    if needs_refresh(other, prior_imports, open_numbers) or other in changed_relations),
                             timeline=False, repo=repo)
    # A merge can occur while these bounded requests are in flight. Stamp only
    # fresh detail observations; terminal history keeps its original clock.
    checked_at = datetime.now(timezone.utc).isoformat()
    prior_prs = {**prior_sources, **prior_imports}
    fresh = {**originals, **imported}
    refreshed = {}
    for number, raw in fresh.items():
        item = normalize(raw, prior_prs.get(number))
        item["checkedAt"] = checked_at
        item["mergeabilityObservation"] = remember_mergeability(item, prior_prs.get(number, {}), item["mergeabilityCheckedAt"])
        refreshed[number] = item
    prs = []
    for number in sorted(numbers):
        item = dict(refreshed[number] if number in originals else prior_sources[number])
        item.setdefault("checkedAt", previous.get("checkedAt"))
        if number in originals:
            item["importsComplete"] = policy == "none" or not originals[number]["timelineItems"]["pageInfo"]["hasPreviousPage"]
        imports = []
        for other, head in sorted(relations[number].items()):
            if other in imported:
                if policy == "copybara":
                    actual = import_source(imported[other], item["url"], item.get("headOwner"), item["ref"], repo)
                    expected = timeline_relations.get(number, {}).get(other)
                    if actual is None or (expected is not None and actual != expected):
                        raise RuntimeError(f"Import #{other} source footer changed during retrieval")
                    head = actual
                linked = dict(refreshed[other])
            else:
                linked = dict(prior_imports[other])
                linked.setdefault("checkedAt", previous.get("checkedAt"))
            linked.update(sourceHead=head, matchesSourceHead=head == item["head"], relationshipEvidence=linked["url"])
            imports.append(linked)
        item["importPolicy"] = policy
        item["imports"] = imports
        prs.append(item)
    return prs, fresh, prior_prs, {
        "scope": "registered-only" if registered_only else "open-author-discovery",
        "registeredCount": len(refresh_numbers) if registered_only else None,
        "openInventoryTotal": None if registered_only else len(open_numbers), "retainedSources": len(numbers) - len(originals),
        "retainedImports": len(import_numbers) - len(imported),
    }, branch_checks


def failed_checks(pr: dict) -> list[dict]:
    return [check for check in (pr.get("checks") or {}).get("contexts", [])
            if check["state"] in FAILURES and not is_advisory_check(pr, check)
            and not is_canceled_validation_check(check)]


def check_report(prs: list[dict], previous: dict) -> dict:
    """Report service failures without conflating old imports with current source."""
    prior = {(pr.get("repo", REPO), pr["number"]): pr
             for source in previous.get("prs", []) for pr in (source, *source.get("imports", []))}
    nodes, branches = registry_source_indexes()
    failures, changes, imports, mergeability, mergeability_changes = [], [], [], [], []
    for source in prs:
        repo = source.get("repo", REPO)
        source_status_changed = source["status"] != prior.get((repo, source["number"]), {}).get("status")
        node = registered_source(source, nodes, branches)
        followup = node.get("followup", {})
        delivered = verified_landing(source, node.get("landedPatch"))
        assignment = {key: followup[key] for key in ("owner", "sourceHead", "disposition", "nextAction")
                      if key in followup}
        for pr in (source, *source.get("imports", [])):
            old = prior.get((repo, pr["number"]), {})
            is_source = pr is source
            checks = pr.get("checks") or {}
            failed = failed_checks(pr)
            old_checks = old.get("checks") or {}
            old_failed = failed_checks(old)
            active = source["status"] in {"open", "draft"} and pr["status"] in {"open", "draft"}
            observation = {
                "repo": repo, "source": source["number"], "sourceHead": source["head"],
                "sourceStatus": source["status"], "number": pr["number"], "url": pr["url"],
                "head": pr["head"], "status": pr["status"], "checkedAt": pr.get("checkedAt"),
                "branchHead": pr.get("branchHead"),
                "sourceBranchMismatch": bool(pr.get("branchHead") and pr["branchHead"] != pr["head"]),
                "base": pr.get("base"), "mergeable": pr.get("mergeable"), "mergeState": pr.get("mergeState"),
                "mergeabilityCheckedAt": pr.get("mergeabilityCheckedAt"),
                "scope": ("source" if is_source else "current-source-import"
                          if pr["sourceHead"] == source["head"] else "older-source-import"),
                "checksState": checks.get("state"), "checksComplete": checks.get("complete", False),
                "failedChecks": failed,
            }
            if delivered:
                observation["sourceAlreadyLanded"] = True
            if not is_source:
                observation["importedSourceHead"] = pr["sourceHead"]
                if active:
                    imports.append(observation)
            if active and (failed or check_states(pr) & FAILURES):
                failure = {**observation, "recordedFollowup": assignment}
                if (source["status"] == "open" and pr["status"] == "open" and source.get("head") and not delivered
                        and (is_source or source.get("importPolicy", "copybara") != "none"
                             and pr.get("sourceHead") == source["head"])
                        and not source.get("revisionChanged") and not pr.get("revisionChanged")
                        and (not source.get("branchHead") or source["branchHead"] == source["head"])
                        and not observation["sourceBranchMismatch"]):
                    actionable = [check["id"] for check in validation_checks(pr)
                                  if check in failed and check.get("id") and check.get("url")
                                  and not is_private_buildkite_check(pr, check)]
                    if actionable:
                        failure["actionCheckIds"] = actionable
                        failure["action"] = ("Use the diagnosis for these exact checks, or read their original results "
                                             "and identify the source repair or CI recovery. Keep status-only findings "
                                             "on the work map. Propose a CI reply only when it adds a substantive "
                                             "diagnosis, a requested interpretation, or a verified fix.")
                failures.append(failure)
            unresolved = pr.get("mergeable") in {"CONFLICTING", "UNKNOWN"} or observation["sourceBranchMismatch"]
            if active and unresolved:
                issue = {**observation, "followup": assignment}
                covered = source.get("publicImportDisposition", {}).get("mergeableExport")
                if is_source and covered and not current_rebase_request(source, OWNER):
                    issue["mergeableExport"] = covered
                elif (repo == REPO and is_source and source["status"] == "open" and not delivered
                        and source.get("authorLogin") == OWNER and source.get("headOwner") == OWNER
                        and pr["mergeable"] == "CONFLICTING" and not observation["sourceBranchMismatch"]):
                    conflict = node.get("sourceConflict", {})
                    # A review wait on the same head can predate a new conflict.
                    # Adopt the ordinary owner only after the conflict disposition
                    # was verified against this exact source and upstream base.
                    if (not (conflict.get("sourceHead") == source["head"] and conflict.get("owner")
                             and conflict.get("nextAction"))
                            and followup.get("sourceHead") == source["head"]
                            and source.get("base") and followup.get("base") == source["base"]
                            and followup.get("mergeable") == "CONFLICTING"):
                        conflict = followup
                    if (conflict.get("sourceHead") == source["head"] and conflict.get("owner")
                            and conflict.get("nextAction")):
                        issue.update(owner=conflict["owner"], action=conflict["nextAction"])
                    else:
                        issue.update(owner="Agent", action="Check the source conflict against current master and prepare "
                                     "the rebase. Preserve any recorded maintainer hold before publication.")
                mergeability.append(issue)
            if (unresolved or old.get("mergeable") in {"CONFLICTING", "UNKNOWN"}
                    or old.get("branchHead") and old["branchHead"] != old.get("head")) and (source_status_changed or any(
                pr.get(key) != old.get(key) for key in ("head", "branchHead", "base", "status", "mergeable", "mergeState")
            )):
                mergeability_changes.append({**observation, "followup": assignment})
            # Include resolution and closure, and re-report failures after a head
            # change even if the service reuses its status-context identifier.
            if (failed or old_failed or check_states(pr) & FAILURES or check_states(old) & FAILURES) and (
                source_status_changed or (pr["head"], pr["status"], pr.get("sourceHead"), checks) !=
                (old.get("head"), old.get("status"), old.get("sourceHead"), old_checks)
            ):
                changes.append(observation)
    return {"checkFailures": failures, "changedChecks": changes, "activeImports": imports,
            "mergeabilityIssues": mergeability, "changedMergeability": mergeability_changes}


def release_version(wait: dict) -> str | None:
    """Observe a published version; availability does not prove it contains a fix."""
    module = wait.get("module")
    repository = wait.get("repository")
    if module and not repository and re.fullmatch(r"[a-z][a-z0-9._-]*", module):
        url = f"https://bcr.bazel.build/modules/{module}/metadata.json"
        request = urllib.request.Request(url, headers={"User-Agent": "gvisor-work-map"})
        with urllib.request.urlopen(request, timeout=20) as response:
            metadata = json.load(response)
        match metadata:
            case {"versions": list(versions), "yanked_versions": dict(yanked)} if all(
                isinstance(version, str) and version for version in versions
            ):
                if wait.get("blocking") is False:
                    # A yank can make BCR's latest available version older than the one already checked.
                    if wait["checkedVersion"] not in versions:
                        return None
                    versions = versions[versions.index(wait["checkedVersion"]):]
                return next((version for version in reversed(versions) if version not in yanked), None)
    elif repository and not module and re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        owner, name = repository.split("/")
        match graphql("""
            query($owner: String!, $name: String!) {
              repository(owner: $owner, name: $name) { latestRelease { tagName isDraft isPrerelease } }
            }
        """, {"owner": owner, "name": name}):
            case {"repository": {"latestRelease": {"tagName": str(tag), "isDraft": False, "isPrerelease": False}}} if tag:
                return tag
            case {"repository": {"latestRelease": None}}:
                return None
    else:
        raise ValueError("releaseWait needs one valid BCR module or GitHub repository")
    raise ValueError("release provider returned incomplete version metadata")


def observe_release_versions(prs: list[dict]) -> None:
    """Keep optional release checks independent of the required PR snapshot."""
    nodes = {(node.get("repo"), node.get("number")): node for node in REGISTRY["nodes"]
             if node.get("type") == "pr" and node.get("releaseWait")}
    for pr in prs:
        # Never retain an old successful observation after a failed lookup or
        # a change to the registered source/head/release gate.
        pr.pop("releaseVersion", None)
        node = nodes.get((pr.get("repo", REPO), pr["number"]))
        if node is None:
            continue
        pr["releaseVersion"] = None
        wait = node["releaseWait"]
        if pr["status"] not in {"open", "draft"} or pr["head"] != wait.get("head"):
            continue
        try:
            pr["releaseVersion"] = release_version(wait)
        except (OSError, ValueError, RuntimeError, http.client.HTTPException) as error:
            print(f"Release observation unavailable for {node['id']}: {error}", file=sys.stderr)


def mergeability_handoff(report: dict, previous: dict) -> list[dict]:
    """Keep current source blockers actionable even when no observation changed."""
    records = []
    for observation in report.get("mergeabilityIssues", []):
        if (observation["scope"] == "older-source-import" or observation.get("sourceAlreadyLanded")
                or observation.get("mergeableExport")):
            continue
        if observation["sourceBranchMismatch"]:
            action = ("Reconcile the PR and fork branch heads, and independently check both against the current base. "
                      "Route a verified source conflict or provider synchronization obstacle to the owner; "
                      "a published branch or waiting disposition does not resolve this mismatch.")
        elif "action" in observation:
            action = observation["action"]
        elif observation["mergeable"] == "CONFLICTING":
            action = ("Verify the current head/base conflict and route the repair to its owner. "
                      "Keep the blocker active until the exact source or import is confirmed mergeable or closed.")
        else:
            action = ("Mergeability remains unknown after the bounded provider check. "
                      "Establish the actual current head/base result before treating this source as ready.")
        followup = observation["followup"]
        owner = observation.get("owner", followup.get("owner"))
        if (not observation["sourceBranchMismatch"] and observation.get("owner") in {None, "Agent"}
                and followup.get("sourceHead") == observation["sourceHead"]
                and followup.get("owner") and followup.get("nextAction")):
            owner = followup["owner"]
            if "action" not in observation:
                action = followup["nextAction"]
        identity = f"pr:{observation['source']}" if observation["repo"] == REPO else f"pr:{observation['repo']}:{observation['source']}"
        conflict = previous.get("workStates", {}).get(identity, {}).get("conflicts", {})
        records.append({key: observation[key] for key in (
            "repo", "source", "sourceHead", "number", "url", "scope", "head", "branchHead", "base", "mergeable",
            "checkedAt", "mergeabilityCheckedAt", "sourceBranchMismatch"
        )} | {"owner": owner, "action": action, "recordedFollowup": followup,
              "conflictObservedSince": conflict.get("since") if conflict.get("scope") == observation["head"] else None})
    return records


def fetch_maintainers(*, include_specialties: bool = False):
    """Use project governance, not GitHub repository association, for authority."""
    area_files = ('areas:object(expression:"HEAD:governance/areas.yaml") { ... on Blob { text } } '
                  'roster:object(expression:"HEAD:governance/maintainers.yaml") { ... on Blob { text } }'
                  if include_specialties else "")
    response = graphql('query { repository(owner:"google",name:"gvisor") { '
                       'object(expression:"HEAD:MAINTAINERS.md") { oid ... on Blob { text } } ' + area_files + '} }')
    roster = response["repository"]["object"]
    if not roster or not isinstance(roster.get("text"), str):
        raise RuntimeError("Canonical gVisor maintainer roster is unavailable")
    maintainers = maintainer_logins(roster["text"])
    print(json.dumps({"maintainerRoster": {"repo": "google/gvisor", "path": "MAINTAINERS.md",
                                          "blob": roster["oid"], "logins": sorted(maintainers)}}))
    if include_specialties:
        repo = response["repository"]
        active, specialties = reviewer_governance(repo["areas"]["text"], repo["roster"]["text"])
        return maintainers, active, specialties
    return maintainers


def refresh_reminder_imports(raw: dict, previous: dict) -> list[dict]:
    """Recheck the source timeline and its exact exports before restoring a trigger."""
    if repository_policies(REGISTRY)[previous["repo"]] == "none":
        return previous.get("imports", [])
    matches = {item["number"]: item["sourceHead"] for item in previous.get("imports", [])}
    for event in raw["timelineItems"]["nodes"]:
        candidate = event.get("source") or {}
        if head := import_source(candidate, raw["url"], (raw["headRepository"] or {}).get("owner", {}).get("login"),
                                 raw["headRefName"], previous["repo"]):
            matches[candidate["number"]] = head
    exports = fetch_numbers(sorted(matches), timeline=False, repo=previous["repo"], team_details=False)
    imports = []
    for number, head in matches.items():
        actual = import_source(exports[number], raw["url"], previous.get("headOwner"), raw["headRefName"], previous["repo"])
        if actual != head:
            raise RuntimeError(f"Import #{number} changed source during reminder verification")
        item = normalize(exports[number])
        item.update(sourceHead=head, matchesSourceHead=head == raw["headRefOid"], relationshipEvidence=item["url"])
        imports.append(item)
    return imports


def reapproval_reminders(post: bool = False) -> None:
    """Use the existing snapshot as an index, then refresh before each write."""
    mode = live_posting_mode() if post else snapshot_posting_mode()
    if post and not allows_post(mode):
        print(f"Reapproval and import reminders are held ({mode}).")
        return
    snapshot = json.loads((ROOT / "github-status.json").read_text())
    nodes = {(node.get("repo"), node.get("number")): node for node in REGISTRY["nodes"]
             if node["type"] == "pr"}
    if post:
        identity = subprocess.run(["gh", "api", "user", "--jq", ".login"],
                                  text=True, capture_output=True, check=True, timeout=30)
        if identity.stdout.strip() != OWNER:
            raise RuntimeError("Reminder credential does not belong to the configured owner")
    maintainers, active_reviewers, _ = fetch_maintainers(include_specialties=True)
    def report(action: dict) -> None:
        if action.get("status") == "due" and not allows_post(mode):
            action = {**action, "status": "held", "reason": f"outreach-mode-{mode}"}
        print(json.dumps(action))

    print("Review-reminder eligibility is separate from public-import progress. A skipped reminder is not an import all-clear.")
    for pr in snapshot["prs"]:
        if pr.get("repo") != "google/gvisor" or pr.get("status") != "open":
            continue
        node = nodes.get((pr["repo"], pr["number"]), {})
        pr = with_maintainer_reviewers(pr, maintainers)
        disposition = public_import_disposition(pr, node.get("approvedPatch"), node.get("landedPatch"), node.get("reapproval"))
        if disposition["action"]:
            print(json.dumps({"publicImportHandoff": {"number": pr["number"], "url": pr["url"],
                "snapshotAt": snapshot["checkedAt"], **disposition, "posting": "Diagnostic only; no comment is authorized by this handoff."}}))
        initial = reminder_plan(pr, node, datetime.now(timezone.utc), OWNER, maintainers, active_reviewers=active_reviewers)
        refresh_imports = initial.get("action") == "restore-import-label" or initial.get("importReapproval") is True
        # Import recovery needs fresh timeline, labels, and export lineage.
        # A new successor suppresses the public reminder.
        if node.get("reapproval", {}).get("head") != pr["head"] and not refresh_imports:
            report(reminder_plan(pr, node, datetime.now(timezone.utc), OWNER, maintainers, active_reviewers=active_reviewers))
            continue
        raw = fetch_numbers([pr["number"]], timeline=refresh_imports, repo=pr["repo"], team_details=False)[pr["number"]]
        recheck_unknown_mergeability([raw], repo=pr["repo"])
        current = normalize(raw, pr)
        current["importPolicy"] = repository_policies(REGISTRY).get(pr["repo"])
        if current["head"] == pr["head"]:
            # Amendment-only probes retain the bound snapshot. Import recovery
            # additionally requires a fresh complete export lookup.
            current["imports"] = refresh_reminder_imports(raw, pr) if refresh_imports else pr["imports"]
            current["importsComplete"] = (not raw["timelineItems"]["pageInfo"]["hasPreviousPage"]
                                          if refresh_imports else pr.get("importsComplete", False))
        plan = reminder_plan(current, node, datetime.now(timezone.utc), OWNER, maintainers, active_reviewers=active_reviewers)
        plan["importSnapshotAt"] = snapshot["checkedAt"] if current["head"] == pr["head"] else None
        if current["head"] != pr["head"]:
            plan.update(status="skipped", reason="head-changed-since-snapshot")
        elif (plan.get("action") == "restore-import-label" or plan.get("importReapproval") is True) and not refresh_imports:
            # An amendment probe did not refresh export lineage. A concurrent
            # import-recovery transition must wait for that lookup.
            plan.update(status="deferred", reason="import-trigger-changed-needs-fresh-lineage")
        if not post or plan["status"] != "due":
            report(plan)
            continue
        if not registry_is_published(REGISTRY_OID):
            print(json.dumps({**plan, "status": "deferred", "reason": "registry-changed"}))
            return
        if not allows_post(live_posting_mode()):
            print("Reapproval and import reminders are held.")
            return
        # Never retry this mutation: an interrupted response may have posted.
        # The next scheduled run reads the exact marker from GitHub history.
        try:
            response = subprocess.run(
                ["gh", "api", "--method", "POST", f"repos/{pr['repo']}/issues/{pr['number']}/comments",
                 "--input", "-"], input=json.dumps({"body": plan["body"]}),
                text=True, capture_output=True, check=True, timeout=60,
            )
        except subprocess.CalledProcessError as error:
            detail = error.stderr.strip() if error.stderr else "gh returned no diagnostic"
            raise RuntimeError(f"Reminder POST for {pr['repo']}#{pr['number']} failed: {detail}; not retried") from None
        comment = json.loads(response.stdout)
        if comment.get("body") != plan["body"] or comment.get("user", {}).get("login") != OWNER:
            raise RuntimeError("Posted reminder readback does not match its planned body and owner")
        print(json.dumps({**plan, "status": "posted", "url": comment["html_url"],
                          "createdAt": comment["created_at"]}))
        # GitHub issue comments have no atomic expected-head precondition.
        # Retain any observed post/write race explicitly; never assert approval.
        after = fetch_numbers([pr["number"]], timeline=False, repo=pr["repo"], team_details=False)[pr["number"]]
        if after["headRefOid"] != current["head"] or after["state"] != "OPEN":
            raise RuntimeError(f"PR #{pr['number']} changed while reminder {comment['html_url']} was posted")


ISSUE_URL = re.compile(r"https://github\.com/([\w.-]+/[\w.-]+)/issues/([1-9]\d*)")
ISSUE_COMMENTS = "nodes{id url createdAt updatedAt author{login __typename}} pageInfo{hasNextPage endCursor}"


def registered_issues(registry: dict) -> dict[str, dict]:
    """An issue filed from another card is tracked even before it has a card of its own."""
    nodes = {node["id"]: node for node in registry["nodes"] if node.get("type") == "issue"
             and node.get("repo") and node.get("number")}
    urls = {f'https://github.com/{node["repo"]}/issues/{node["number"]}' for node in nodes.values()}
    for card in [*registry["nodes"], *registry.get("investigations", [])]:
        for review in card.get("settledReviews", []):
            url = review.get("postedURL") or ""
            if (review["kind"] != "issue" or review["outcome"] not in {"approved", "posted"}
                    or url in urls or not (match := ISSUE_URL.fullmatch(url))):
                continue
            repo, number = match.groups()
            identity = f"issue:{repo}:{number}"
            nodes[identity] = {"id": identity, "repo": repo, "number": int(number), "url": url}
            urls.add(url)
    return nodes


def issue_feedback(node: dict, issue: dict, prior: dict, decisions: list[dict],
                   inspected: set[tuple[str, str, str]]) -> list[dict]:
    """Keep each new human message until its exact posted answer covers the latest edit."""
    comments = issue["comments"]["nodes"]
    own = {item["url"]: item for item in comments if (item.get("author") or {}).get("login") == OWNER}
    prior_revisions = {item["url"]: item["updatedAt"] for item in prior.get("comments", [])}
    pending = {item["url"] for item in prior.get("issueFeedback", [])}
    # For existing open conversations, start at the last turn by the reporter.
    # Subsequent turns only settle the particular comments that they address.
    last_own = max((item["createdAt"] for item in own.values()), default="")
    rows = []
    for item in comments:
        author = item.get("author") or {}
        if author.get("__typename") != "User" or author["login"] == OWNER:
            continue
        url, revision = item["url"], item["updatedAt"]
        # The old inventory kept the 20 most recently edited comments. A
        # newly paginated historical comment predates that observation.
        if url in prior_revisions:
            fresh = prior_revisions[url] != revision
        elif prior.get("olderComments") or "comments" not in prior:
            fresh = bool(prior.get("checkedAt") and datetime.fromisoformat(revision)
                         >= datetime.fromisoformat(prior["checkedAt"]))
        else:
            fresh = True
        if not (url in pending or fresh or "issueFeedback" not in prior and issue["state"] == "OPEN"
                and revision >= last_own):
            continue
        if (item["id"], url, revision) in inspected:
            continue
        comment = {"id": item["id"], "url": url, "updatedAt": revision}
        covered = [decision for decision in decisions if comment in decision.get("addresses", [])
                   or not decision.get("addresses") and decision.get("url") == url and decision.get("at")
                   and datetime.fromisoformat(decision["at"]) >= datetime.fromisoformat(revision)]
        if any((answer := own.get(decision.get("postedURL"))) and answer["createdAt"] >= revision for decision in covered):
            continue
        proposed = any(decision.get("status") == "pending" for decision in covered)
        rows.append({"repo": node["repo"], "number": node["number"], "issue": node["id"],
                     "kind": "issue-comment", "id": item["id"], "url": url, "updatedAt": revision,
                     "author": author["login"], "claimed": proposed, "owner": "Contributor" if proposed else "Agent",
                     "action": "Decide on the proposed reply." if proposed else "Read the issue comment and follow up."})
    return rows


def collect_issues(previous: dict) -> dict[str, dict]:
    """Refresh registered and filed issues, including closure, reopening and replies."""
    nodes = list(registered_issues(REGISTRY).values())
    cards = [*REGISTRY["nodes"], *REGISTRY.get("investigations", [])]
    decisions = [decision for card in cards for decision in
                 [card.get("contributorReview") or {}, *card.get("additionalReviews", []), *card.get("settledReviews", [])]
                 if decision.get("kind") == "reply"]
    inspected = {(row.get("id"), row.get("url"), row.get("updatedAt"))
                 for card in cards for row in card.get("reviewWatch", {}).get("inspected", []) if row.get("evidence")}
    issues = {}
    for start in range(0, len(nodes), PR_BATCH_SIZE):
        batch = {f"i{index}": node for index, node in enumerate(nodes[start:start + PR_BATCH_SIZE], start)}
        print(json.dumps({"issueBatch": {"identities": [node["id"] for node in batch.values()],
                                         "nextRequest": requests + 1}}), flush=True)
        fields = []
        for alias, node in batch.items():
            owner, name = node["repo"].split("/")
            fields.append(f'{alias}:repository(owner:"{owner}",name:"{name}"){{visibility issue(number:{node["number"]})'
                          '{id url state stateReason closedAt updatedAt author{login} '
                          'comments(first:20,orderBy:{field:UPDATED_AT,direction:DESC}){'
                          + ISSUE_COMMENTS + '}}}')
        response = graphql("query{" + " ".join(fields) + "}", missing_issue_aliases=set(batch))
        if set(response) != set(batch):
            raise RuntimeError("Issue inventory is incomplete; previous snapshot is unchanged")
        for alias, node in batch.items():
            repository = response[alias] or {}
            issue = repository.get("issue")
            prior = previous.get("issues", {}).get(node["id"], {})
            if (repository.get("visibility") != "PUBLIC" or not issue
                    or issue.get("url") != f'https://github.com/{node["repo"]}/issues/{node["number"]}'):
                issues[node["id"]] = {**(prior or {"githubState": "unknown"}),
                    "unavailable": "Public issue unavailable or relocated; reconcile its provider identity."
                                   + (" Last observation retained." if prior else " No provider observation available."),
                    "unavailableAt": datetime.now(timezone.utc).isoformat()}
                continue
            if issue.get("state") not in {"OPEN", "CLOSED"}:
                raise RuntimeError(f'Invalid provider state for issue {node["id"]}')
            author = (issue.get("author") or {}).get("login")
            page = issue["comments"]
            cursors = set()
            while author == OWNER and page["pageInfo"]["hasNextPage"]:
                cursor = page["pageInfo"].get("endCursor")
                if not cursor or cursor in cursors:
                    raise RuntimeError(f'Issue comment pagination stopped for {node["id"]}')
                cursors.add(cursor)
                result = graphql("query($id:ID!,$after:String!){node(id:$id){... on Issue{url updatedAt repository{visibility} "
                                 "comments(first:100,after:$after,orderBy:{field:UPDATED_AT,direction:DESC}){"
                                 + ISSUE_COMMENTS + "}}}}", {"id": issue["id"], "after": cursor})["node"]
                if (not result or result["repository"]["visibility"] != "PUBLIC" or result["url"] != issue["url"]
                        or result["updatedAt"] != issue["updatedAt"]):
                    raise RuntimeError(f'Issue changed during comment pagination for {node["id"]}')
                page = result["comments"]
                issue["comments"]["nodes"].extend(page["nodes"])
            issues[node["id"]] = {"githubState": issue["state"].lower(), "githubStateReason": issue["stateReason"],
                                  "githubURL": issue["url"], "authorLogin": author, "closedAt": issue["closedAt"], "updatedAt": issue["updatedAt"],
                                  "checkedAt": datetime.now(timezone.utc).isoformat(),
                                  "comments": issue["comments"]["nodes"],
                                  "olderComments": page["pageInfo"]["hasNextPage"]}
            if author == OWNER:
                baseline = prior or {"checkedAt": previous.get("checkedAt")}
                issues[node["id"]]["issueFeedback"] = issue_feedback(node, issue, baseline, decisions, inspected)
    return issues


def issue_discussions(issues: dict, previous: dict):
    """Report new or edited issue comments; the first observation starts with the latest."""
    for identity, issue in issues.items():
        if issue.get("unavailable"):
            continue
        prior = previous.get("issues", {}).get(identity, {})
        comments = issue["comments"]
        if "comments" not in prior:
            if comments:
                yield {"issue": identity, "latest": comments[0]}
            continue
        known = {item["url"]: item["updatedAt"] for item in prior["comments"]}
        oldest_known = prior["comments"][-1]["updatedAt"] if prior["comments"] else None
        for item in comments:
            if (item["url"] not in known and prior.get("olderComments") and oldest_known
                    and item["updatedAt"] < oldest_known):
                continue  # Deletion can move an older comment into the retained page.
            if known.get(item["url"]) != item["updatedAt"]:
                yield {"issue": identity, "comment": item}
        if (issue["olderComments"] and comments and prior.get("checkedAt")
                and datetime.fromisoformat(comments[-1]["updatedAt"].replace("Z", "+00:00"))
                    >= datetime.fromisoformat(prior["checkedAt"])):
            yield {"issue": identity, "gap": issue["githubURL"]}


def feedback_sweep(registry: dict, prs: list[dict], previous: dict, checked_at: str) -> dict | None:
    """Keep changed work in the owner's queue until the next substantive review."""
    review = next((item for item in registry.get("investigations", [])
                   if item["id"] == "investigation:project-feedback" and item["status"] == "active"), None)
    if review is None:
        return None
    cutoff = review["lastReviewedAt"]
    reviewed = datetime.fromisoformat(cutoff)
    prior = previous.get("projectFeedbackReview", {})
    changes = dict(prior["changedWork"]) if prior.get("lastReviewed") == cutoff else {}
    old = {pr["url"]: pr for key in ("prs", "reviewPRs") for pr in previous.get(key, [])}
    for pr in prs:
        # A force-push can introduce an old commit. A merge need not change the head at all.
        times = [pr.get(k) for k in ("createdAt", "headIntroducedAt", "headCommittedAt", "mergedAt", "closedAt")]
        times.extend(item.get("updatedAt") for item in pr.get("feedback", {}).get("items", [])
                     if (item.get("author") or {}).get("login") != OWNER)
        previous_pr = old.get(pr["url"], {})
        if (old and (previous_pr.get("head"), previous_pr.get("status")) != (pr["head"], pr["status"])
                or pr.get("feedback") and changed_feedback(pr, previous_pr)
                or any(t and datetime.fromisoformat(t.replace("Z", "+00:00")) > reviewed for t in times)):
            changes[pr["url"]] = {"head": pr["head"], "status": pr["status"]}
    for node in registry["nodes"]:
        if node["type"] == "branch" and node.get("head") and datetime.fromisoformat(node["updatedAt"]) > reviewed:
            changes[node["url"]] = {"head": node["head"], "status": node["status"]}
    return {"lastReviewed": cutoff, "dailyReviewDue": datetime.fromisoformat(checked_at).date() > reviewed.date(),
            "changedWork": changes}


def snapshot_posting_mode() -> str:
    # The scheduled collector receives the repository variable from Actions.
    # Manual collection uses the same fork setting with its current credential.
    if "WORK_MAP_POSTING_PAUSED" in os.environ:
        return posting_mode(os.environ["WORK_MAP_POSTING_PAUSED"], os.environ.get("WORK_MAP_REVIEW_ROTATIONS_ENABLED"))
    try:
        return live_posting_mode()
    except (OSError, subprocess.SubprocessError, ValueError) as error:
        print(f"Could not read GitHub outreach settings: {error}", file=sys.stderr)
        return "unknown"


def write_snapshot(snapshot: dict[str, object]) -> None:
    temporary = ROOT / ".github-status.json.tmp"
    temporary.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n")
    try:
        validate_metadata(temporary)
        temporary.replace(ROOT / "github-status.json")
    finally:
        temporary.unlink(missing_ok=True)


def validate_metadata(snapshot: Path, registry: Path | None = None) -> None:
    # Run the same validator used by the browser before publishing any bytes.
    command = ["node", str(ROOT / "metadata-preflight.mjs"), str(ROOT), str(snapshot)]
    if registry is not None:
        command.append(str(registry))
    validation = subprocess.run(command, check=False, capture_output=True, text=True, timeout=30)
    if validation.returncode:
        raise RuntimeError(f"Client metadata validation failed: {validation.stderr.strip()}")


def derived_snapshot(previous: dict) -> dict:
    snapshot = previous.copy()
    snapshot["registryDate"] = REGISTRY["meta"]["updatedAt"]
    snapshot["repositories"] = repository_policies(REGISTRY)
    nodes, _ = registry_source_indexes()
    for pr in snapshot["prs"]:
        node = nodes.get((pr.get("repo", REPO), pr["number"]), {})
        policy = snapshot["repositories"][pr.get("repo", REPO)]
        if pr.get("importPolicy", "copybara") != policy:
            pr["importPolicy"] = policy
            pr["publicImportDisposition"] = public_import_disposition(pr, node.get("approvedPatch"),
                    node.get("landedPatch"), node.get("reapproval"), node.get("importPatchComparison"))
        if handoff := terminal_import_handoff(pr, pr, node):
            pr["terminalImportHandoff"] = handoff
        else:
            pr.pop("terminalImportHandoff", None)
    snapshot["reviewerHandoff"] = reviewer_handoff(previous["prs"], previous)
    snapshot["reviewWatchHandoff"] = review_watch_handoff(previous["prs"] + previous.get("reviewPRs", []), previous)
    snapshot["mergeabilityHandoff"] = mergeability_handoff(check_report(previous["prs"], previous), previous)
    snapshot["branchCleanup"] = branch_cleanup_handoff(REGISTRY, previous["checkedAt"])
    snapshot["publishedDecisions"] = published_decisions(previous["prs"], REGISTRY, previous)
    snapshot["workStates"] = record_states(previous["prs"], REGISTRY, previous, previous["checkedAt"])
    return snapshot


def derive_snapshot() -> None:
    """Refresh registry-derived state without collecting new observations."""
    previous = json.loads((ROOT / "github-status.json").read_text())
    write_snapshot(derived_snapshot(previous))


def registry_batch(path: Path, *, apply: bool) -> None:
    global REGISTRY
    registry_path = ROOT / "registry.json"
    snapshot_path = ROOT / "github-status.json"
    original_registry = registry_path.read_text()
    original_snapshot = snapshot_path.read_text()
    now = datetime.now(timezone.utc).isoformat()
    candidate, affected = apply_batch(original_registry, json.loads(path.read_text()), now)
    original = REGISTRY
    try:
        REGISTRY = json.loads(candidate)
        snapshot = derived_snapshot(json.loads(original_snapshot))
    finally:
        REGISTRY = original

    with tempfile.TemporaryDirectory(prefix="work-map-batch-") as directory:
        registry = Path(directory) / registry_path.name
        provider = Path(directory) / snapshot_path.name
        registry.write_text(candidate)
        provider.write_text(json.dumps(snapshot, indent=2, ensure_ascii=False) + "\n")
        validate_metadata(provider, registry)
        if apply:
            if registry_path.read_text() != original_registry or snapshot_path.read_text() != original_snapshot:
                raise RuntimeError("Registry or snapshot changed while preparing batch")
            registry.replace(registry_path)
            try:
                provider.replace(snapshot_path)
            except OSError:
                registry.write_text(original_registry)
                registry.replace(registry_path)
                raise
    print(json.dumps({"status": "applied" if apply else "validated", "nodes": affected}))


def main(*, outreach_mode: str = "unknown") -> None:
    global requests
    policies = repository_policies(REGISTRY)
    output = ROOT / "github-status.json"
    previous = {}
    if output.exists():
        previous = json.loads(output.read_text())
        if not (previous.get("schema") == 1 and previous.get("repo") == REPO and previous.get("owner") == OWNER):
            previous = {}
    prs, refreshed, prior_prs, inventories = [], {}, {}, {}
    default_branch_checks = {}
    maintainers, active_reviewers, specialties = fetch_maintainers(include_specialties=True)
    registered_only = registered_repositories(REGISTRY)
    registered = None
    for repo, policy in policies.items():
        if repo in registered_only and registered is None:
            registered = fetch_registered_prs(registered_only)
        records, fresh, prior, inventory, checks = collect_repository(repo, policy, previous, registered if repo in registered_only else None)
        default_branch_checks.update(checks)
        if repo == "google/gvisor":
            records = [with_maintainer_reviewers(pr, maintainers) if pr["status"] == "open" else pr for pr in records]
            for pr in records:
                if pr["status"] == "open":
                    pr["imports"] = [with_maintainer_reviewers(item, maintainers) if item["status"] == "open" else item
                                     for item in pr["imports"]]
        # Keep observed human feedback actionable even if a later repository or
        # snapshot validation fails. This log is not a published observation.
        for record in reviewer_handoff(records, previous):
            print(json.dumps({"reviewerHandoffProvisional": [{**record,
                "requiresLiveRecheck": True,
                "action": "Recheck this exact PR head and complete human thread live before routing action; snapshot publication is not yet complete."}]}), flush=True)
        prs.extend(records)
        refreshed.update({(repo, number): value for number, value in fresh.items()})
        prior_prs.update({(repo, number): value for number, value in prior.items()})
        inventories[repo] = inventory
    issues = collect_issues(previous)
    review_prs = external_review_prs(prs)
    observe_release_versions(prs)
    # Discover requests before spending the optional mergeability recheck budget.
    since = datetime.now(timezone.utc).isoformat()
    incoming, scan = incoming_review_intake(previous, [*prs, *review_prs], since)
    # Optional reviewer sampling must not consume a request needed for source,
    # issue, or incoming-review discovery. A later refresh can complete it.
    activity = previous.get("reviewerActivity", {})
    if requests < REQUEST_LIMIT:
        try:
            paths = needs_reviewer_paths(prs, previous.get("reviewOutreach", {}))
            activity = recent_reviewer_work(graphql, active_reviewers, activity, datetime.now(timezone.utc), paths=paths)
        except GitHubTransportError as error:
            activity = {**activity, "error": str(error)}
            print(json.dumps({"reviewerActivityDeferred": str(error)}), flush=True)
    # Reviewer requests take priority. Give the hourly CI sample a turn before
    # optional mergeability retries can spend the last request every cycle.
    scan_flakes = any(item["id"] == "investigation:ci-flakes" and item["status"] == "active"
                      for item in REGISTRY.get("investigations", []))
    prior_flakes = previous.get("ciFlakes", {})
    if scan_flakes:
        actions = collect_ci_actions(prior_flakes.get("actions", {}), since, budget=min(2, REQUEST_LIMIT - requests))
        requests += actions["requestsUsed"]
    # Use only the budget left by all repositories and issues. Otherwise
    # UNKNOWNs in the first repository can crowd out required observations.
    for repo, inventory in inventories.items():
        raw_prs = [pr for (owner, _), pr in refreshed.items() if owner == repo]
        rows = [pr for source in prs if source.get("repo", REPO) == repo for pr in (source, *source["imports"])]
        inventory["mergeabilityRecheck"] = recheck_snapshot_mergeability(raw_prs, rows, repo)
    overflow = recheck_changed_master(previous, inventories, prs, refreshed)
    for record in issue_discussions(issues, previous):
        print(json.dumps({"issueDiscussion": record}), flush=True)
    checked_at = datetime.now(timezone.utc).isoformat()
    nodes = {(node.get("repo"), node.get("number")): node for node in REGISTRY["nodes"] if node["type"] == "pr"}
    for pr in prs:
        key = pr.get("repo", REPO), pr["number"]
        node = nodes.get(key, {})
        if handoff := terminal_import_handoff(pr, prior_prs.get(key, {}), node):
            pr["terminalImportHandoff"] = handoff
        else:
            pr.pop("terminalImportHandoff", None)
        if receipt := posted_review(pr, node, prior_prs.get(key, {})):
            pr["postedReview"] = receipt
        else:
            pr.pop("postedReview", None)
        if pr["status"] != "open":
            pr.pop("publicImportDisposition", None)
            continue
        pr["publicImportDisposition"] = public_import_disposition(pr, node.get("approvedPatch"), node.get("landedPatch"),
                                                                 node.get("reapproval"), node.get("importPatchComparison"))
        if pr["publicImportDisposition"]["action"] == "maintainer-import-label":
            approval = effective_approval(pr, require_aggregate=False)
            pr["publicImportDisposition"]["authorBlock"] = import_author_block(pr, node, OWNER, approval)
    report = check_report(prs, previous)
    publications = published_decisions(prs, REGISTRY, previous)
    snapshot = {"schema": 1, "reviewAuthority": "gvisor-maintainers", "repo": REPO, "owner": OWNER, "checkedAt": checked_at,
                "outreachPostingMode": outreach_mode,
                "registryDate": REGISTRY["meta"]["updatedAt"], "repositories": policies, "prs": prs, "issues": issues,
                "issueInventoryVersion": 2,
                "incomingReviewRequests": incoming, "incomingReviewScan": scan,
                "reviewPRs": review_prs, "reviewerHandoff": reviewer_handoff(prs, previous),
                "reviewWatchHandoff": review_watch_handoff(prs + review_prs, previous),
                "mergeabilityHandoff": mergeability_handoff(report, previous),
                "checkFailures": report["checkFailures"],
                "publishedDecisions": publications,
                "workStates": record_states(prs, REGISTRY, previous, checked_at),
                "limits": {"requests": requests, "graphqlCost": query_cost, "graphqlRemaining": rate_remaining,
                           "nestedPageSize": 100, "requestLimit": REQUEST_LIMIT, "repositories": inventories,
                           **{key: sum(item[key] for item in inventories.values() if item[key] is not None)
                              for key in ("openInventoryTotal", "retainedSources", "retainedImports")}}}
    if overflow:
        snapshot["limits"].update(standardRequestLimit=REQUEST_LIMIT, requestLimit=REQUEST_LIMIT + MASTER_RECHECK_REQUESTS,
                                  changedMasterRecheck=overflow)
    snapshot["reviewerSpecialties"] = {path: sorted(logins) for path, logins in specialties.items()}
    if default_branch_checks:
        snapshot["defaultBranchChecks"] = default_branch_checks
        for item in REGISTRY.get("investigations", []):
            identity = item["id"]
            row = default_branch_checks.get(identity)
            if row and row != previous.get("defaultBranchChecks", {}).get(identity):
                event = {"investigation": identity, **row}
                if row["state"] == "SUCCESS":
                    event["nextAction"] = item["defaultBranchCheck"]["onSuccess"]
                print(json.dumps({"defaultBranchCheck": event}), flush=True)
    snapshot["reviewerActivity"] = activity
    history = reviewer_history(prs, OWNER, maintainers=active_reviewers, specialties=specialties,
                               observations=activity.get("observations", []), authored=activity.get("authored", []))
    source_states = outreach_states(snapshot, REGISTRY)
    snapshot["reviewOutreach"] = {}
    for pr in prs:
        number = str(pr["number"])
        node = nodes.get((pr.get("repo"), pr["number"]), {})
        if action := outreach_plan(pr, node, source_states.get(number, {}), checked_at, OWNER, maintainers, history,
                                  rotations_only=outreach_mode == "rotations", native_denial=NATIVE_DENIALS.get(number)):
            snapshot["reviewOutreach"][number] = action
    # Allocate equally qualified reviewers across this batch, in deadline
    # order. A larger backlog changes the distribution, not the number due.
    planned = Counter()
    by_number = {p["number"]: p for p in prs if p.get("repo") == REPO}
    due = sorted((r for r in snapshot["reviewOutreach"].values() if r["status"] in {"due", "verify-mergeability"}),
                 key=lambda r: (datetime.fromisoformat(r["dueAt"]), r["number"]))
    for row in due:
        number = row["number"]
        action = outreach_plan(by_number[number], nodes.get((REPO, number), {}), source_states[str(number)],
                               checked_at, OWNER, maintainers, history, planned=planned, rotations_only=outreach_mode == "rotations",
                               native_denial=NATIVE_DENIALS.get(str(number)))
        snapshot["reviewOutreach"][str(number)] = action
        if action["status"] in {"due", "verify-mergeability"} and allows_post(outreach_mode, action):
            planned[action["reviewer"].lower()] += 1
    if cleanup := branch_cleanup_handoff(REGISTRY, checked_at):
        snapshot["branchCleanup"] = cleanup

    if sweep := feedback_sweep(REGISTRY, [*prs, *review_prs], previous, checked_at):
        snapshot["projectFeedbackReview"] = sweep
        print(json.dumps({"projectFeedbackReview": sweep}))
    if scan_flakes:
        flakes = collect_ci_flakes(prior_flakes, checked_at)
        flakes["actions"] = actions
        snapshot["ciFlakes"] = flakes
        prior_jobs = {row["failedJob"] for row in prior_flakes.get("observations", [])}
        for row in flakes["observations"]:
            if row["failedJob"] not in prior_jobs:
                print(json.dumps({"newBuildkiteRetry": row}))
        prior_jobs = {row["failedJob"] for row in prior_flakes.get("actions", {}).get("observations", [])}
        for row in actions["observations"]:
            if row["failedJob"] not in prior_jobs:
                print(json.dumps({"newActionsRetry": row}))
    write_snapshot(snapshot)
    print(f"Retained {len(prs)} PRs across {len(policies)} repositories; refreshed "
          f"{len(refreshed)} records in {requests} GitHub requests ({query_cost} GraphQL points).")
    worker = worker_handoff(snapshot, snapshot["incomingReviewRequests"])
    print(json.dumps({"workerHandoff": {k: v for k, v in worker.items() if k not in {"authorFeedback", "reviewFollowups", "issueFeedback"}}}))
    for record in worker["issueFeedback"]:
        print(json.dumps({"issueFeedback": [record]}))
    for record in snapshot["incomingReviewRequests"]:
        print(json.dumps({"incomingReviewRequest": record}))
    for record in snapshot["reviewerHandoff"]:
        print(json.dumps({"reviewerHandoff": [record]}))
    for record in snapshot["reviewWatchHandoff"]:
        print(json.dumps({"reviewWatchHandoff": [record]}))
    for record in snapshot["mergeabilityHandoff"]:
        print(json.dumps({"mergeabilityHandoff": [record]}))
    for pr in prs:
        if handoff := pr.get("terminalImportHandoff"):
            print(json.dumps({"publicImportHandoff": handoff}))
        disposition = pr.get("publicImportDisposition")
        if disposition and disposition["action"]:
            print(json.dumps({"publicImportHandoff": {"repo": pr.get("repo"), "number": pr["number"],
                "url": pr["url"], **disposition,
                "posting": "Diagnostic only; review-reminder eligibility is separate."}}))
    # gh run view scans lines with Go's default 64 KiB token limit. A single
    # aggregate report can hide the rest of this step, including human feedback.
    for kind, observations in report.items():
        for observation in observations:
            print(json.dumps({kind: [observation]}))
        if not observations:
            print(json.dumps({kind: []}))
    for event in review_watch_report(prs + review_prs, previous):
        print(json.dumps({"reviewSubscriptions": [event]}))
    for source in prs:
        for pr in (source, *source["imports"]):
            if (pr.get("repo", REPO), pr["number"]) not in refreshed:
                continue
            changes = changed_feedback(pr, prior_prs.get((pr.get("repo", REPO), pr["number"]), {}))
            if changes or not pr["feedback"]["complete"]:
                print(json.dumps({"repo": pr.get("repo", REPO), "number": pr["number"], "url": pr["url"], "head": pr["head"],
                                  "feedbackComplete": pr["feedback"]["complete"], "feedback": changes}))
            references = pr.get("crossReferences")
            changed = changed_references(pr, prior_prs.get((pr.get("repo", REPO), pr["number"]), {}))
            if references and (changed or not references["complete"]):
                print(json.dumps({"repo": pr.get("repo", REPO), "number": pr["number"], "url": pr["url"],
                                  "crossReferencesComplete": references["complete"], "crossReferences": changed}))


def incoming_review_intake(previous: dict, rows: list[dict], now: str) -> tuple[list[dict], dict]:
    return incoming_reviews(previous, rows, OWNER, graphql, now, min(6, REQUEST_LIMIT - requests))


def branch_cleanup_handoff(registry: dict, checked_at: str) -> dict | None:
    """Schedule local branch maintenance from its last completed audit."""
    task = registry.get("meta", {}).get("branchCleanup")
    if task is None:
        return None
    completed = task.get("lastCompletedAt")
    result = task.get("lastResult")
    if bool(completed) != bool(result):
        raise ValueError("Branch cleanup requires both a completed audit time and its result.")
    due = datetime.fromisoformat(completed) + timedelta(days=1) if completed else None
    operator = subprocess.check_output(["git", "hash-object", Path(__file__).with_name("branch_cleanup.py")],
                                       text=True).strip()
    return {"id": "local-fork-branch-cleanup", "owner": task.get("owner", "Agent"),
            "command": f"set -o pipefail && git cat-file blob {operator} | python3 -B -",
            "lastCompletedAt": completed, "lastResult": result,
            "nextDueAt": due.isoformat() if due else None,
            "due": due is None or datetime.fromisoformat(checked_at) >= due,
            **{key: task[key] for key in ("nextAction", "recheckCondition", "pendingApproval",
                                          "mergedOnlyCompletion", "lastCompletedScope") if key in task}}


def approved_branches_after_merge(registry: dict, prs: list[dict]) -> list[dict]:
    """Surface the recorded agent follow-up when its last prerequisite PR lands."""
    merged = {pr_identity(pr, REPO) for pr in prs if pr.get("status") == "merged"}
    published = {(pr["headRepo"], pr["ref"]) for pr in prs if pr.get("headRepo") and pr.get("ref")
                 and pr.get("status") in {"open", "draft", "merged"}}
    parents = defaultdict(set)
    for edge in registry.get("edges", []):
        if edge["type"] in {"depends_on", "blocked_by"}:
            parents[edge["to"]].add(edge["from"])

    ready = []
    for node in registry["nodes"]:
        status = node.get("status", "").lower().removeprefix("contributor ")
        if (node.get("type") != "branch" or node.get("inactive")
                or node.get("contributorChangesRequested", {}).get("head") == node.get("head")
                or not status.startswith(("approved; waiting for ", "approved; awaiting "))
                or (node.get("repo"), node.get("ref")) in published):
            continue
        required = parents.get(node["id"])
        followup = node.get("followup", {})
        if (not required or not required <= merged or not followup.get("owner")
                or not followup.get("nextAction") or followup.get("sourceHead") != node.get("head")):
            continue
        reviews = [node.get("contributorReview", {}), *node.get("additionalReviews", [])]
        if any(review.get("status") == "pending" for review in reviews):
            continue
        decision = next((review for review in reversed(node.get("settledReviews", []))
                         if review["kind"] == "proposal"), {})
        # The original approval also covers a single-commit squash whose tree
        # and base were verified against the reviewed series.
        if (decision.get("outcome") == "approved" and decision.get("head")
                and node["head"] in (decision["head"], decision.get("squashedHead"))):
            # A rebase can be published under a new ref and commit. A matching
            # title is a reason to compare the PR before acting on the old plan.
            matches = [pr["url"] for pr in prs if pr.get("headRepo") == node.get("repo") and pr.get("url")
                       and (pr.get("ref") == node.get("ref") or pr.get("title") == node["title"])]
            ready.append({"id": node["id"], "url": node["url"], "head": node["head"], "owner": "Agent",
                          "prerequisites": sorted(required), "relatedPRs": matches, "followup": followup["nextAction"],
                          "nextAction": "Compare the existing PR with the approved change." if matches
                          else "Check the approved change against current master and its recorded publication conditions."})
    return ready


def worker_handoff(snapshot: dict, incoming: list[dict]) -> dict:
    """Select project feedback, review requests, and actionable owner work.

    nextWork selects unclaimed assignments; reconciliation consumes all pending
    authorFeedback, reviewFollowups and conflicts, including claimed or held work.
    """
    registered = {(node.get("repo"), node.get("number")) for node in REGISTRY["nodes"] if node.get("type") == "pr"}
    prs = {(pr.get("repo", REPO), pr["number"]): pr
           for collection in ("prs", "reviewPRs") for pr in snapshot.get(collection, [])
           if pr.get("status") in {"open", "draft"} or closed_supplier_pr(pr, registered)}
    owned = {key: pr for key, pr in prs.items() if pr.get("authorLogin") == OWNER
             and (key[0] == REPO or key in registered)}
    pending = []
    for row in snapshot.get("reviewerHandoff", []):
        source = owned.get((row["repo"], row.get("sourceNumber", row["number"])))
        if not (row["awaitingAuthor"] or row.get("needsTriage")) or not source:
            continue
        # Only a new or untriaged closing message survives a supplier PR closure.
        if source["status"] == "closed":
            if (row.get("needsTriage") and not row.get("automated")
                    and row["number"] == source["number"] and row["head"] == source["head"]):
                pending.append(row)
            continue
        imports = import_lineage(source) if row.get("needsTriage") else source.get("imports", [])
        if not any(pr["number"] == row["number"] and pr["head"] == row["head"]
                   and pr.get("status") in {"open", "draft"} for pr in (source, *imports)):
            continue
        pending.append(row)
    pending.sort(key=lambda row: (bool(row.get("claimed")), bool(row.get("automated")),
                                  not row["awaitingAuthor"], not row.get("overdue"),
                                  row.get("updatedAt") or "", row["url"]))
    unclaimed = [row for row in pending if not row.get("claimed")]
    cleanup = snapshot.get("branchCleanup")
    # This is addressed feedback after an explicit watch or a verified posted
    # review. It is independent of invitations to start a new review.
    watched = review_watches()
    reviewer_replies = []
    for row in snapshot.get("reviewWatchHandoff", []):
        key = row["repo"], row["number"]
        pr = prs.get(key)
        if (pr and pr["status"] in {"open", "draft"} and pr.get("authorLogin") and pr["authorLogin"] != OWNER and row["head"] == pr.get("head")
                and (watched.get(key, {}).get("since") or pr.get("postedReview"))):
            reviewer_replies.append(row)
    unclaimed_replies = [row for row in reviewer_replies if not row.get("claimed")]
    issue_nodes = registered_issues(REGISTRY)
    issue_replies = sorted((row for identity, issue in snapshot.get("issues", {}).items()
                            if identity in issue_nodes and issue.get("authorLogin") == OWNER for row in issue.get("issueFeedback", [])),
                           key=lambda row: (row["updatedAt"], row["url"]))
    next_work = (next(iter(unclaimed), None) or next((row for row in issue_replies if not row.get("claimed")), None)
                 or next(iter(unclaimed_replies), None) or next(iter(incoming), None))
    if next_work is None:
        next_work = next((row for (repo, _), pr in owned.items() if repo == REPO and (row := pr.get("terminalImportHandoff"))
                          and row["sourceHead"] == pr["head"] and row["imports"] == older_merged_imports(pr)), None)
    check_failures = []
    nodes, branches = registry_source_indexes()
    for failure in snapshot.get("checkFailures", []):
        source = owned.get((failure["repo"], failure["source"]))
        if (not source or source["head"] != failure["sourceHead"]
                or not failure.get("actionCheckIds")):
            continue
        followup = registered_source(source, nodes, branches).get("followup", {})
        # An older review or CI note cannot acknowledge a new failing job.
        evidence = set()
        if followup.get("sourceHead") == source["head"] and followup.get("nextAction"):
            evidence = {entry if isinstance(entry, str) else entry.get("url")
                        for entry in followup.get("evidence", [])}
        checks = [check for check in failure["failedChecks"]
                  if check.get("id") in failure["actionCheckIds"] and check["url"] not in evidence]
        if checks:
            check_failures.append({
                "kind": "checkFailure",
                "repo": failure["repo"],
                "number": failure["number"],
                "source": failure["source"],
                "sourceHead": source["head"],
                "head": failure["head"],
                "url": failure["url"],
                "failedChecks": [{key: check[key] for key in ("id", "name", "url")} for check in checks],
                "checkedAt": failure.get("checkedAt") or snapshot.get("checkedAt"),
                "action": failure["action"],
            })
    if next_work is None:
        next_work = next(iter(check_failures), None)
    if next_work is None and cleanup and cleanup["due"] and not cleanup.get("pendingApproval"):
        next_work = cleanup
    ready = approved_branches_after_merge(REGISTRY, snapshot.get("prs", []))
    if next_work is None and ready:
        next_work = ready[0]
    return {"nextWork": next_work, "authorFeedback": pending, "reviewFollowups": reviewer_replies,
            "issueFeedback": issue_replies, "checkFailures": check_failures,
            "unclaimed": len(unclaimed), "unclaimedReviewFollowups": len(unclaimed_replies),
            "overdue": sum(bool(row.get("overdue")) for row in unclaimed),
            "branchCleanup": cleanup, "approvedBranchesAfterMerge": ready}


def incoming_review_handoff() -> None:
    """Recheck the first-priority queue when the supervisor starts or resumes."""
    previous = json.loads((ROOT / "github-status.json").read_text())
    checked = datetime.now(timezone.utc).isoformat()
    try:
        rows, _ = incoming_review_intake(previous, [], checked)
        status = "refreshed"
    except RuntimeError:
        rows = previous.get("incomingReviewRequests", [])
        status = "using last published incoming requests"
    previous["branchCleanup"] = branch_cleanup_handoff(REGISTRY, checked)
    print(json.dumps({"checkedAt": checked, "repo": REPO, **worker_handoff(previous, rows),
                      "authorFeedbackCheckedAt": previous.get("checkedAt"),
                      "incomingReviewStatus": status, "incomingReviewRequests": rows}))


def review_outreach(post: bool = False) -> None:
    from outreach_delivery import deliver
    mode = live_posting_mode() if post else snapshot_posting_mode()
    if mode in {"paused", "unknown"}:
        print(f"Source review outreach is held ({mode}).")
        return
    snapshot = json.loads((ROOT / "github-status.json").read_text())
    sources = {pr["number"]: pr for pr in snapshot["prs"] if pr.get("repo") == REPO}
    maintainers, active_reviewers, specialties = fetch_maintainers(include_specialties=True)
    snapshot["reviewerSpecialties"] = {path: sorted(logins) for path, logins in specialties.items()}

    def fresh(number: int) -> dict:
        # This read is the final guard for one delivery. The cap on a full
        # snapshot must not limit how many separate PRs can receive review.
        global requests
        requests = 0
        raw = fetch_numbers([number], timeline=True, repo=REPO, team_details=False)[number]
        recheck_unknown_mergeability([raw], repo=REPO)
        if raw["mergeable"] == "UNKNOWN":
            time.sleep(1)
            recheck_unknown_mergeability([raw], repo=REPO)
        current = with_maintainer_reviewers(normalize(raw, sources[number]), maintainers)
        current["importPolicy"] = repository_policies(REGISTRY)[REPO]
        current["imports"] = refresh_reminder_imports(raw, sources[number])
        current["importsComplete"] = not raw["timelineItems"]["pageInfo"]["hasPreviousPage"]
        node = next((n for n in REGISTRY["nodes"] if n["id"] == f"pr:{number}"), {})
        current["publicImportDisposition"] = public_import_disposition(current, node.get("approvedPatch"),
                node.get("landedPatch"), node.get("reapproval"), node.get("importPatchComparison"))
        return current

    deliver(snapshot, REGISTRY, datetime.now(timezone.utc).isoformat(), OWNER, maintainers, fresh,
            active_reviewers=active_reviewers, post=post, registry_oid=REGISTRY_OID, mode=mode)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--incoming-review-handoff", action="store_true",
                      help="Read gVisor review requests at supervisor startup, including newly opened PRs")
    mode.add_argument("--reapproval-reminders", choices=("plan", "post"),
                        help="Use the existing snapshot and fresh GitHub reads for approved amendments")
    mode.add_argument("--review-outreach", choices=("plan", "post"),
                      help="Check and deliver review requests for idle gVisor PRs")
    mode.add_argument("--derive-snapshot", action="store_true",
                      help="Refresh registry-derived state in the retained snapshot without API calls")
    mode.add_argument("--check-registry-batch", type=Path,
                      help="Validate a delivery batch without editing the registry or snapshot")
    mode.add_argument("--apply-registry-batch", type=Path,
                      help="Validate and apply a delivery batch without collecting new observations")
    arguments = parser.parse_args()
    if batch := arguments.check_registry_batch or arguments.apply_registry_batch:
        registry_batch(batch, apply=arguments.apply_registry_batch is not None)
    elif arguments.derive_snapshot:
        derive_snapshot()
    elif arguments.incoming_review_handoff:
        incoming_review_handoff()
    elif arguments.review_outreach:
        review_outreach(post=arguments.review_outreach == "post")
    elif arguments.reapproval_reminders:
        reapproval_reminders(post=arguments.reapproval_reminders == "post")
    else:
        main(outreach_mode=snapshot_posting_mode())
