"""Apply a batch of deliveries to the work registry."""

from collections.abc import Iterator
import json
import re
from textwrap import indent

from github_identity import repository_identity, repository_url
from work_states import pr_identity


def _records(source: str) -> Iterator[tuple[dict, int, int]]:
    """Locate nodes without re-encoding unchanged records."""
    start = re.search(r'^  "nodes": \[', source, re.MULTILINE)
    if start is None:
        raise ValueError("Missing top-level nodes array")
    decoder = json.JSONDecoder()
    offset = start.end()
    space = re.compile(r"\s*")
    while source[offset := space.match(source, offset).end()] != "]":
        value, end = decoder.raw_decode(source, offset)
        yield value, offset, end
        offset = space.match(source, end).end()
        if source[offset] != ",":
            break
        offset += 1


def _record(value: dict) -> str:
    return indent(json.dumps(value, indent=2, ensure_ascii=False), "    ").lstrip()


def apply_batch(source: str, batch: dict, now: str) -> tuple[str, list[str]]:
    """Return the candidate registry and the affected node IDs."""
    if not isinstance(batch, dict) or batch.keys() - {"updates", "pullRequests", "branches"}:
        raise ValueError("Expected updates, pullRequests, or branches")
    updates = batch.get("updates", {})
    pulls = batch.get("pullRequests", [])
    branches = batch.get("branches", {})
    if not isinstance(updates, dict) or not isinstance(pulls, list) or not isinstance(branches, dict):
        raise ValueError("Expected maps of updates and branches and a list of pull requests")
    if not (updates or pulls or branches):
        raise ValueError("Expected a nonempty batch")

    records = {node["id"]: (node, start, end) for node, start, end in _records(source)}
    meta = re.search(r'^  "meta": \{\n(?:(?!^  \}).*\n)*?^    "updatedAt": ("[^"]*")',
                     source, re.MULTILINE)
    primary = json.loads(source)["meta"]["repo"]
    if meta is None:
        raise ValueError("Missing registry revision timestamp")
    replacements = [(meta.start(1), meta.end(1), json.dumps(now))]
    added = {}
    for key, branch in branches.items():
        if not key.startswith("branch:") or key in records:
            raise ValueError(f"Invalid or existing branch: {key}")
        match branch:
            case {"repo": str(repo), "ref": str(ref), "head": str(head), **fields} if re.fullmatch(r"[a-f0-9]{40}", head):
                if not ref.strip() or fields.keys() & {"id", "type", "url", "updatedAt"}:
                    raise ValueError(f"Invalid branch fields for {key}")
            case _:
                raise ValueError(f"Expected repo, ref and exact head for {key}")
        repo = repository_identity(repo)
        url = f"https://github.com/{repo}/commit/{head[:9]}"
        if "contributorReview" in fields:
            review = fields["contributorReview"]
            if not isinstance(review, dict):
                raise ValueError(f"Expected a review object for {key}")
            fields["contributorReview"] = review | {
                "kind": "proposal", "status": "pending", "head": head, "url": url, "requestedAt": now,
            }
        added[key] = {
            "id": key, "type": "branch", "repo": repo, "ref": ref, "head": head,
            "url": url, **fields, "updatedAt": now,
        }
    deliveries: dict[str, dict[str, str]] = {}
    for pull in pulls:
        match pull:
            case {"from": str(branch), "repo": str(repo), "number": int(number), **fields}:
                if isinstance(number, bool) or number <= 0 or branch not in records:
                    raise ValueError(f"Invalid PR number or source branch: {pull}")
            case _:
                raise ValueError(f"Expected from, repo and number: {pull}")
        if fields.keys() & {"id", "type", "url", "group", "updatedAt"}:
            raise ValueError(f"PR identity and timestamp are generated: {pull}")
        origin = records[branch][0]
        if origin["type"] != "branch":
            raise ValueError(f"Expected a source branch: {branch}")
        repo = repository_identity(repo)
        identity = pr_identity({"repo": repo, "number": number}, primary)
        if identity in records or identity in added:
            raise ValueError(f"PR already registered: {identity}")
        if not (isinstance(fields.get("title"), str) and fields["title"].strip()
                and isinstance(fields.get("head"), str) and re.fullmatch(r"[a-f0-9]{40}", fields["head"])):
            raise ValueError(f"Expected title and exact head: {identity}")
        added[identity] = {
            "id": identity, "type": "pr", "repo": repo, "number": number,
            "url": f"https://github.com/{repo}/pull/{number}",
            "group": origin["group"], "status": "open", **fields, "updatedAt": now,
        }
        deliveries.setdefault(branch, {})[added[identity]["url"]] = fields["head"]

    for key, update in updates.items():
        if key not in records:
            raise ValueError(f"Unknown node {key}")
        node, start, end = records[key]
        match update:
            case {"expectHead": head, "set": dict(fields)} if not (
                update.keys() - {"expectHead", "set", "settleReview", "mergeFollowup"}
            ):
                if node.get("head") != head:
                    raise ValueError(f"{key} is at {node.get('head')}, expected {head}")
            case _:
                raise ValueError(f"Expected expectHead and set for {key}")
        identity_fields = {"id", "repo", "number", "type"}
        if node["type"] == "pr":
            identity_fields.add("url")
        if fields.keys() & identity_fields:
            raise ValueError(f"Cannot change {key}'s identity")
        fields = fields.copy()
        if "followup" in fields or "mergeFollowup" in update:
            replaced_records = fields.get("followup", {})
            patches = update.get("mergeFollowup", {})
            if not isinstance(replaced_records, dict) or not isinstance(patches, dict):
                raise ValueError(f"Expected follow-up fields for {key}")
            if replaced_records.keys() & patches.keys():
                raise ValueError(f"Cannot replace and merge the same follow-up record for {key}")
            followup = (node.get("followup") or {}) | replaced_records
            for name, patch in patches.items():
                record = followup.get(name)
                if not isinstance(record, dict) or not isinstance(patch, dict):
                    raise ValueError(f"Expected an existing object and patch for {key}.{name}")
                followup[name] = record | patch
            fields["followup"] = followup
        result = node | fields | {"updatedAt": now}
        if "contributorReview" in fields and fields["contributorReview"] is None:
            result.pop("contributorReview")
        if "settleReview" in update:
            if fields.keys() & {"contributorReview", "settledReviews"}:
                raise ValueError(f"Cannot change and settle the same review for {key}")
            decision = node.get("contributorReview")
            match update["settleReview"], decision:
                case {"head": str(review_head), **receipt_fields}, {"head": decision_head, "status": "pending"}:
                    if node["type"] == "pr":
                        destinations = {node["url"]: result.get("head")}
                    else:
                        destinations = deliveries.get(key, {})
                    posted_url = receipt_fields.get("postedURL")
                    if posted_url is None and len(destinations) == 1:
                        posted_url, = destinations
                    if receipt_fields.keys() - {"postedURL"} or not isinstance(posted_url, str):
                        raise ValueError(f"Expected one publication destination for {key}")
                    posted_url = repository_url(posted_url)
                    pr_url = posted_url.split("#", 1)[0]
                    if review_head != decision_head or pr_url not in destinations:
                        raise ValueError(f"Review or delivery URL does not match {key}")
                    receipt = decision | {
                        "status": "settled", "outcome": "posted", "at": now,
                        "postedURL": posted_url if node["type"] == "pr" else pr_url,
                    }
                    result.pop("contributorReview")
                    result["settledReviews"] = result.get("settledReviews", []) + [receipt]
                    if (
                        node["type"] == "branch"
                        and decision.get("kind", "proposal") == "proposal"
                        and "inactive" not in fields
                        and result.get("head") in (review_head, destinations[pr_url])
                        and not any(review.get("status") == "pending" for review in result.get("additionalReviews", []))
                    ):
                        result["inactive"] = True
                case _:
                    raise ValueError(f"Expected an exact pending decision and delivery URL for {key}")
        replacements.append((start, end, _record(result)))

    if added:
        end = max(end for _, _, end in records.values())
        replacements.append((end, end, "".join(",\n    " + _record(node) for node in added.values())))
    for start, end, contents in sorted(replacements, reverse=True):
        source = source[:start] + contents + source[end:]
    return source, [*updates, *added]
