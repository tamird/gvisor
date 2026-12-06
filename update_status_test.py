"""Collector history retention and reopening through the real main path."""

import copy
from datetime import datetime, timedelta, timezone
import importlib
import io
import json
from pathlib import Path
import re
import subprocess
import tempfile
import unittest
from unittest import mock

from work_states import check_qualifier, checks_passed, complete_checks, pr_states


updater = importlib.import_module("update-status")
OLD = "2000-01-01T00:00:00+00:00"
LATER = "2000-01-02T00:00:00+00:00"


class RepositoryTransferTest(unittest.TestCase):
    def test_graphql_import_identity_and_historical_footer(self) -> None:
        head = "e84407a2b6d59c3b522e15a5677e4845b1654981"
        source = "https://github.com/google/gvisor/pull/14338"
        for footer_url in (source, source.replace("google/gvisor", "gvisor/gvisor")):
            body = f"FUTURE_COPYBARA_INTEGRATE_REVIEW={footer_url} from tamird:checklocks-tcp-state {head}"
            candidate = {"number": 17355, "repository": {"nameWithOwner": "gvisor/gvisor"},
                         "url": "https://github.com/gvisor/gvisor/pull/17355",
                         "author": {"login": "copybara-service"}, "body": body}
            response = {"data": {"repository": {"pullRequest": candidate}, "rateLimit": {"cost": 1, "remaining": 100}}}
            result = subprocess.CompletedProcess([], 0, json.dumps(response), "")
            with self.subTest(footer_url=footer_url), mock.patch.multiple(updater, requests=0, query_cost=0, rate_remaining=None), mock.patch.object(
                    updater.subprocess, "run", return_value=result):
                data = updater.graphql("query { repository { pullRequest { number } } }")
            observed = data["repository"]["pullRequest"]
            self.assertEqual(observed["body"], body)
            self.assertEqual(observed["url"], "https://github.com/google/gvisor/pull/17355")
            self.assertEqual(observed["repository"]["nameWithOwner"], "google/gvisor")
            self.assertEqual(updater.import_source(observed, source, "tamird", "checklocks-tcp-state"), head)
            for field, value in (("repository", {"nameWithOwner": "other/gvisor"}),
                                 ("author", {"login": "other-service"}),
                                 ("body", body.replace("checklocks-tcp-state", "different-branch"))):
                self.assertIsNone(updater.import_source({**observed, field: value}, source, "tamird", "checklocks-tcp-state"))
            self.assertIsNone(updater.import_source(observed, source.replace("14338", "14339"), "tamird", "checklocks-tcp-state"))

    def test_transferred_footer_cannot_change_source_revision(self) -> None:
        source = "https://github.com/google/gvisor/pull/14338"
        candidate = {"number": 17355, "repository": {"nameWithOwner": "gvisor/gvisor"},
                     "author": {"login": "copybara-service"},
                     "body": f"FUTURE_COPYBARA_INTEGRATE_REVIEW={source} from tamird:topic " + "a" * 40 + "\n"
                             + f"FUTURE_COPYBARA_INTEGRATE_REVIEW={source.replace('google/gvisor', 'gvisor/gvisor')} from tamird:topic " + "b" * 40}
        with self.assertRaisesRegex(RuntimeError, "ambiguous source revisions"):
            updater.import_source(candidate, source, "tamird", "topic")


class ApprovedBranchTest(unittest.TestCase):
    def test_last_prerequisite_lands(self) -> None:
        proposal = {"id": "branch:waiter", "type": "branch", "repo": "tamird/gvisor", "ref": "research/waiter",
                    "title": "Store a single graph waiter",
                    "head": "abc", "url": "https://github.com/tamird/gvisor/commit/abc",
                    "status": "Contributor approved; awaiting prerequisites",
                    "settledReviews": [{"kind": "proposal", "head": "abc", "outcome": "approved"}],
                    "followup": {"owner": "Agent", "sourceHead": "abc", "nextAction": "Run the state tests."}}
        registry = {"nodes": [proposal], "edges": [
            {"from": "pr:16860", "to": proposal["id"], "type": "depends_on"},
            {"from": "pr:other/tool:16860", "to": proposal["id"], "type": "blocked_by"},
            {"from": "branch:integration", "to": proposal["id"], "type": "includes"},
        ]}
        parent = {"repo": "google/gvisor", "number": 16860, "status": "merged"}
        other = {**parent, "repo": "other/tool"}
        with mock.patch.object(updater, "REGISTRY", registry):
            def work(*prs, incoming=()):
                return updater.worker_handoff({"prs": prs}, list(incoming))

            for blockers in ([], [{**other, "status": "closed"}], [{**other, "status": "open"}]):
                self.assertIsNone(work(parent, *blockers)["nextWork"])
            row, = work(parent, other)["approvedBranchesAfterMerge"]
            self.assertEqual(row["prerequisites"], ["pr:16860", "pr:other/tool:16860"])
            self.assertEqual(row["followup"], "Run the state tests.")
            self.assertEqual(work(parent, other)["nextWork"], row)
            request = {"id": "incoming-review"}
            self.assertEqual(work(parent, other, incoming=[request])["nextWork"], request)
            published = {**parent, "number": 17502, "status": "open", "title": proposal["title"],
                         "url": "https://github.com/google/gvisor/pull/17502",
                         "headRepo": proposal["repo"], "ref": proposal["ref"]}
            self.assertIsNone(work(parent, other, published)["nextWork"])
            for earlier in ({**published, "ref": "delivery/waiter"}, {**published, "status": "closed"}):
                handoff = work(parent, other, earlier)["nextWork"]
                self.assertEqual(handoff["relatedPRs"], [published["url"]])
                self.assertIn("Compare", handoff["nextAction"])
            with mock.patch.dict(proposal, status="Approved; waiting for #16860"), mock.patch.dict(
                    proposal["followup"], owner="State workstream"):
                self.assertEqual(work(parent, other)["nextWork"], row)
            with mock.patch.dict(proposal["settledReviews"][0], {"kind": "proposal", "outcome": "approved",
                                                                 "squashedHead": "abc"}, clear=True):
                self.assertIsNone(work(parent, other)["nextWork"])
            with mock.patch.dict(proposal["settledReviews"][0], head="series", squashedHead="abc"):
                self.assertEqual(work(parent, other)["nextWork"], row)
                with mock.patch.dict(proposal["settledReviews"][0], squashedHead="other"):
                    self.assertIsNone(work(parent, other)["nextWork"])
                with mock.patch.dict(proposal["settledReviews"][0], outcome="changes-requested"):
                    self.assertIsNone(work(parent, other)["nextWork"])
            for changes in ({"head": "def"}, {"status": "Retired; prerequisite obsolete"}, {"inactive": True},
                            {"contributorChangesRequested": {"head": "abc"}},
                            {"contributorReview": {"status": "pending"}},
                            {"settledReviews": [*proposal["settledReviews"],
                                                {"kind": "proposal", "head": "abc", "outcome": "revise"}]}):
                with mock.patch.dict(proposal, changes):
                    self.assertIsNone(work(parent, other)["nextWork"])


class BranchCleanupTest(unittest.TestCase):
    def test_run_published_operator_from_a_different_checkout(self) -> None:
        command = updater.branch_cleanup_handoff({"meta": {"branchCleanup": {}}}, OLD)["command"]
        with tempfile.TemporaryDirectory() as checkout:
            subprocess.run(["git", "init", "--quiet", checkout], check=True)
            for args in ["", " --apply"]:
                result = subprocess.run(["bash", "-c", command + args], cwd=checkout, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
            subprocess.run(["git", "hash-object", "-w", updater.ROOT / "branch_cleanup.py"], cwd=checkout,
                           check=True, capture_output=True)
            help_text = subprocess.check_output(["bash", "-c", command + " --help"], cwd=checkout, text=True)
            self.assertIn("archive and delete the freshly planned branches", help_text)

    def test_rolls_forward_only_after_local_cleanup(self) -> None:
        task = {}
        registry = {"meta": {"branchCleanup": task}}

        def work(at: str, incoming: list[dict] | None = None) -> dict:
            cleanup = updater.branch_cleanup_handoff(registry, at)
            return updater.worker_handoff({"branchCleanup": cleanup}, incoming or [])

        self.assertIsNone(work(OLD)["nextWork"]["lastCompletedAt"])
        with self.assertRaisesRegex(ValueError, "audit time and its result"):
            updater.branch_cleanup_handoff({"meta": {"branchCleanup": {"lastCompletedAt": OLD}}}, LATER)
        task.update(lastCompletedAt="2000-01-01T18:00:00+00:00", lastResult="Removed two verified branches.")
        self.assertIsNone(work("2000-01-02T17:59:59+00:00")["nextWork"])
        for now in ["2000-01-02T18:00:00+00:00", "2000-01-03T18:00:00+00:00"]:
            due = work(now)["nextWork"]
            self.assertEqual((due["owner"], due["nextDueAt"], due["lastResult"]),
                             ("Agent", "2000-01-02T18:00:00+00:00", "Removed two verified branches."))
        request = {"id": "review"}
        self.assertEqual(work("2000-01-03T18:00:00+00:00", [request])["nextWork"], request)
        task.update(lastCompletedAt="2000-01-03T19:00:00+00:00", lastResult="No removable branches.")
        result = work("2000-01-03T19:05:00+00:00")
        self.assertIsNone(result["nextWork"])
        self.assertEqual(result["branchCleanup"]["nextDueAt"], "2000-01-04T19:00:00+00:00")
        self.assertEqual(work("2000-01-04T19:00:00+00:00")["nextWork"]["lastResult"], "No removable branches.")
        task.update(owner="root", lastCompletedAt="2026-11-13T03:43:50+00:00",
                    lastResult="Completed the full local/fork audit.",
                    lastCompletedScope="Full audit; merged-only completion is separate.",
                    nextAction="Do not repeat the completed 80-ref operation or infer broader deletion authority.",
                    recheckCondition="New eligible merged source or separately authorized broader scope.",
                    pendingApproval={"status": "Broader original plan not approved", "targetCount": 79},
                    mergedOnlyCompletion={"state": "VERIFIED complete", "forkBranchesDeleted": 80,
                                          "archiveCommit": "bae526bff1ec70318863066429a2b8977000d08f"})
        blocked = work("2026-11-22T19:34:37+00:00")
        self.assertIsNone(blocked["nextWork"])
        cleanup = blocked["branchCleanup"]
        self.assertTrue(cleanup["due"])
        self.assertEqual(cleanup["nextDueAt"], "2026-11-14T03:43:50+00:00")
        self.assertEqual({key: cleanup[key] for key in task}, task)


class FeedbackSweepTest(unittest.TestCase):
    def test_old_commit_force_push_and_merge_stay_queued_until_reviewed(self) -> None:
        review = {"id": "investigation:project-feedback", "status": "active", "lastReviewedAt": OLD}
        registry = {"investigations": [review], "nodes": []}
        old = {"url": "pr", "head": "old", "status": "open", "headCommittedAt": OLD}
        pushed = {**old, "head": "even-older"}
        merged = {**pushed, "status": "merged", "mergedAt": LATER}
        previous = {"checkedAt": OLD, "prs": [old]}
        report = updater.feedback_sweep(registry, [pushed], previous, LATER)
        self.assertEqual(report, {"lastReviewed": OLD, "dailyReviewDue": True,
                                  "changedWork": {"pr": {"head": "even-older", "status": "open"}}})
        previous = {"checkedAt": LATER, "prs": [pushed], "projectFeedbackReview": report}
        self.assertEqual(updater.feedback_sweep(registry, [pushed], previous, LATER), report)
        self.assertEqual(updater.feedback_sweep(registry, [merged], previous, LATER)["changedWork"]["pr"]["status"], "merged")
        review["lastReviewedAt"] = LATER
        previous["prs"] = [merged]
        self.assertEqual(updater.feedback_sweep(registry, [merged], previous, LATER),
                         {"lastReviewed": LATER, "dailyReviewDue": False, "changedWork": {}})

    def test_review_body_on_unchanged_head_stays_queued_until_reviewed(self) -> None:
        review = {"id": "investigation:project-feedback", "status": "active", "lastReviewedAt": OLD}
        registry = {"investigations": [review], "nodes": []}
        pr = {"url": "pr", "head": "same", "status": "open", "headCommittedAt": OLD}
        feedback = {"id": "review", "kind": "review", "updatedAt": LATER, "author": {"login": "coderabbitai"}}
        reviewed_pr = {**pr, "feedback": {"items": [feedback]}}
        previous = {"checkedAt": LATER, "prs": [reviewed_pr]}
        report = updater.feedback_sweep(registry, [reviewed_pr], previous, LATER)
        self.assertEqual(report["changedWork"], {"pr": {"head": "same", "status": "open"}})
        review["lastReviewedAt"] = LATER
        self.assertEqual(updater.feedback_sweep(registry, [reviewed_pr], previous, LATER)["changedWork"], {})
        previous["prs"] = [pr]
        backfilled = updater.feedback_sweep(registry, [reviewed_pr], previous, LATER)
        self.assertEqual(backfilled["changedWork"], report["changedWork"])


def raw_pr(number: int, state: str = "OPEN", *, author: str = "tamird", head: int | None = None) -> dict:
    oid = f"{head if head is not None else number:040x}"
    return {
        "number": number, "title": f"PR {number}", "url": f"https://github.com/google/gvisor/pull/{number}",
        "state": state, "isDraft": False, "headRefName": f"topic-{number}", "headRefOid": oid,
        "baseRefOid": "f" * 40, "baseRef": {"name": "master", "target": {"oid": "e" * 40}}, "updatedAt": OLD, "createdAt": OLD,
        "mergedAt": OLD if state == "MERGED" else None,
        "mergeCommit": {"oid": "e" * 40} if state == "MERGED" else None,
        "closedAt": OLD if state != "OPEN" else None,
        "headRepository": {"nameWithOwner": "tamird/gvisor", "owner": {"login": "tamird"}},
        "repository": {"nameWithOwner": "google/gvisor"}, "author": {"login": author},
        "reviewDecision": None, "mergeable": "MERGEABLE", "mergeStateStatus": "CLEAN",
        "commits": {"nodes": [{"commit": {"oid": oid, "committedDate": OLD, "statusCheckRollup": None}}]},
        "labels": {"nodes": [], "pageInfo": {"hasNextPage": False}},
        "labelHistory": {"nodes": [], "pageInfo": {"hasPreviousPage": False}},
        "comments": {"nodes": [], "pageInfo": {"hasPreviousPage": False}},
        "reviews": {"nodes": [], "pageInfo": {"hasPreviousPage": False}},
        "reviewDismissals": {"nodes": [], "pageInfo": {"hasPreviousPage": False}},
        "reviewRequests": {"nodes": [], "pageInfo": {"hasNextPage": False}},
        "reviewThreads": {"nodes": [], "totalCount": 0, "pageInfo": {"hasNextPage": False}},
        "timelineItems": {"nodes": [], "pageInfo": {"hasPreviousPage": False}},
        "headHistory": {"nodes": []}, "_retrievedAt": OLD,
    }


def imported(number: int, source: int, state: str = "OPEN", *, head: int | None = None) -> dict:
    pr = raw_pr(number, state, author="copybara-service", head=head)
    pr["body"] = (f"FUTURE_COPYBARA_INTEGRATE_REVIEW=https://github.com/google/gvisor/pull/{source} "
                  f"from tamird:topic-{source} {source:040x}")
    return pr


def retained(pr: dict, imports: list[dict] | None = None) -> dict:
    item = updater.normalize(pr)
    item.update(checkedAt=OLD, importPolicy="copybara", importsComplete=True, imports=imports or [])
    return item


def linked(pr: dict, source: int) -> dict:
    item = retained(pr)
    item.update(sourceHead=f"{source:040x}", matchesSourceHead=True, relationshipEvidence=item["url"])
    return item


class TerminalImportHandoffTest(unittest.TestCase):
    def source(self, number: int, final: str, export: int, imported: str) -> dict:
        item = linked(raw_pr(export, "MERGED", author="copybara-service"), int(imported, 16))
        item["matchesSourceHead"] = False
        return retained(raw_pr(number, "CLOSED", head=int(final, 16)), [item])

    def test_older_export_merges_while_source_is_still_open(self) -> None:
        source = self.source(16843, "a6e06bb65252c49143cae551eb556a6ff33ab73a", 17179,
                             "4ba049ba5c249f885a0a249c921b60931897ea5d")
        source.update(status="open", closedAt=None, headIntroducedAt=LATER)
        export, = source["imports"]
        # The old collector had already observed both heads and the merge.
        row = updater.terminal_import_handoff(source, source, {})
        self.assertEqual(row["imports"][0]["number"], 17179)
        self.assertIn("a6e06bb65", row["nextAction"])
        source["terminalImportHandoff"] = row
        self.assertEqual(updater.worker_handoff({"prs": [source]}, [])["nextWork"], row)
        followup = {"owner": "Agent", "sourceHead": source["head"], "observedAt": OLD,
                    "nextAction": "Qualify the missing archive install.", "evidence": [export["url"]]}
        self.assertEqual(updater.terminal_import_handoff(source, source, {"followup": followup}), row)
        followup["observedAt"] = LATER
        self.assertIsNone(updater.terminal_import_handoff(source, source, {"followup": followup}))

        for state in ("open", "draft", "merged", "closed"):
            replacement = {**export, "number": 2, "sourceHead": source["head"], "status": state}
            current = {**source, "status": "draft", "imports": [export, replacement]}
            expected = row if state == "closed" else None
            self.assertEqual(updater.terminal_import_handoff(current, source, {}), expected, state)
            self.assertEqual(updater.worker_handoff({"prs": [current]}, [])["nextWork"], expected, state)
        self.assertIsNone(updater.terminal_import_handoff({**source, "imports": [{**export, "status": "closed"}]}, source, {}))
        moved = {**source, "branchHead": "1" * 40, "revisionChanged": True}
        self.assertIsNone(updater.terminal_import_handoff(moved, source, {}))
        # Reusing the branch after closing the PR cannot change its recorded final head.
        self.assertEqual(updater.terminal_import_handoff({**moved, "status": "closed"}, source, {}), row)

    def test_review_then_track_the_omitted_inotify_deletion(self) -> None:
        pr = self.source(16812, "637158efcbee8244f5df020b57bb0296c0c15fe6", 16882,
                         "b79fa85f739884e7544fb47a248640073f22d8c2")
        export, = pr["imports"]
        node = {"url": pr["url"]}
        del pr["repo"], pr["authorLogin"]  # Older registered source records have only URL/fork provenance.
        prior = {**pr, "status": "open"}
        row = updater.terminal_import_handoff(pr, prior, node)
        self.assertEqual((row["action"], row["sourceHead"], row["imports"][0]["sourceHead"]),
                         ("inspect-terminal-import", pr["head"], export["sourceHead"]))
        pending = {**pr, "terminalImportHandoff": row}
        self.assertEqual(updater.terminal_import_handoff(pr, pending, node), row)
        followup = {"sourceHead": pr["head"], "observedAt": LATER, "owner": "Source PR owner",
                    "nextAction": "See the standalone Watch.OwnerID change.",
                    "evidence": [export["url"], "https://github.com/tamird/gvisor/commit/3cc383db9"]}
        self.assertIsNone(updater.terminal_import_handoff(pr, pending, {**node, "followup": followup}))
        for stale in ({"sourceHead": export["sourceHead"]}, {"observedAt": "1999-11-01T00:00:00Z"},
                      {"evidence": [pr["url"]]}):
            self.assertEqual(updater.terminal_import_handoff(pr, pending, {**node, "followup": {**followup, **stale}}), row)
        # Existing terminal rows are not new closures; an export merging later is new work.
        self.assertIsNone(updater.terminal_import_handoff(pr, pr, node))
        self.assertEqual(updater.terminal_import_handoff(pr, {**pr, "imports": [{**export, "status": "open"}]}, node), row)
        for changed in ({"importsComplete": False}, {"status": "merged"}, {"authorLogin": "another-author"},
                        {"url": "https://github.com/other/gvisor/pull/16812"},
                        {"imports": [export, {**export, "number": 2, "sourceHead": pr["head"]}]}):
            self.assertIsNone(updater.terminal_import_handoff({**pr, **changed}, pending, node))

    def test_equivalence_must_cover_the_merged_footer(self) -> None:
        pr = self.source(16382, "97aa81bc43f6d417a8a082c48f98adb87bb203ef", 16538,
                         "f5e35772f5ff7143e634613dc55a0e2356556cec")
        imported = pr["imports"][0]["sourceHead"]
        patch_id = "fa278fd8b01f2ece38c72ab541dd2ed59478bf4a"
        proof = {"method": "stable-patch-id", "head": pr["head"], "approvedHead": imported,
                 "oldPatchId": patch_id, "newPatchId": patch_id, "reviewId": "review",
                 "reviewer": "EtiennePerot", "submittedAt": OLD, "verifiedAt": LATER}
        pr["feedback"]["items"] = [{"kind": "review", "id": "review", "state": "APPROVED",
                                    "commit": {"oid": imported}, "submittedAt": OLD,
                                    "author": {"login": "EtiennePerot"}}]
        pr["feedback"]["items"][0]["author"]["__typename"] = "User"
        pr["maintainerReviewers"] = ["etienneperot"]
        node = {"approvedPatch": proof}
        self.assertIsNone(updater.terminal_import_handoff(pr, {}, node))
        # As on #15981, an approval of another equal revision alone cannot attest to this footer.
        pr["imports"][0]["sourceHead"] = "4cbfbc9d210184f78809d741642ece5f4e95b31a"
        self.assertEqual(updater.terminal_import_handoff(pr, {}, node)["action"], "inspect-terminal-import")

    def test_exact_landing_without_approval_equivalence(self) -> None:
        # Model #16053 after closure using its independent tree replay, without its approvedPatch.
        head = "5e04edceda66b502e1cb5be55e04019aaf9fcba8"
        pr = self.source(16053, head, 16326, "46aadd608aa19c1bbc33a425475d8900d6c9b5a7")
        tree = "bc4f33133291f2c571bdc5e4a863f0c7671e7be0"
        node = {"landedPatch": {"head": head, "upstreamHead": "0424a4b4fa3105cbe3271c301e8bf6cb8adf0277",
                                "method": "merge-tree-identical", "upstreamTree": tree, "replayedTree": tree,
                                "verifiedAt": "2026-10-27T18:39:29+00:00", "evidence": [pr["imports"][0]["url"]]}}
        self.assertIsNone(updater.terminal_import_handoff(pr, {}, node))
        changed = {**pr, "head": "1" * 40, "branchHead": "1" * 40}
        self.assertEqual(updater.terminal_import_handoff(changed, {}, node)["action"], "inspect-terminal-import")


class ReleaseObservationTest(unittest.TestCase):
    def observe(self, wait: dict, metadata: dict) -> tuple[str | None, str]:
        with mock.patch.object(updater.urllib.request, "urlopen",
                               return_value=io.BytesIO(json.dumps(metadata).encode())) as request:
            version = updater.release_version(wait)
        self.assertEqual(request.call_args.kwargs, {"timeout": 20})
        return version, request.call_args.args[0].full_url

    def test_bcr_excludes_yanked_versions(self) -> None:
        self.assertEqual(self.observe({"module": "llvm"}, {
            "versions": ["0.8.24", "0.8.25", "0.8.26"], "yanked_versions": {"0.8.26": "regression"},
        }), ("0.8.25", "https://bcr.bazel.build/modules/llvm/metadata.json"))
        self.assertEqual(self.observe({"module": "llvm"}, {
            "versions": ["0.8.26"], "yanked_versions": {"0.8.26": "regression"},
        })[0], None)

    def test_optional_bcr_observation_does_not_offer_a_downgrade(self) -> None:
        watch = {"module": "llvm", "checkedVersion": "0.8.26", "blocking": False}
        metadata = {"versions": ["0.8.25", "0.8.26", "0.8.27"], "yanked_versions": {}}
        self.assertEqual(self.observe(watch, metadata)[0], "0.8.27")
        metadata["yanked_versions"] = {"0.8.27": "withdrawn"}
        self.assertEqual(self.observe(watch, metadata)[0], "0.8.26")
        metadata["yanked_versions"]["0.8.26"] = "withdrawn"
        self.assertIsNone(self.observe(watch, metadata)[0])
        self.assertIsNone(self.observe({**watch, "checkedVersion": "unknown"}, metadata)[0])

    def test_github_uses_published_latest_release(self) -> None:
        wait = {"repository": "docker/compose"}
        release = {"tagName": "v2.40.3", "isDraft": False, "isPrerelease": False}
        with mock.patch.object(updater, "graphql", return_value={"repository": {"latestRelease": release}}) as fetch:
            self.assertEqual(updater.release_version(wait), "v2.40.3")
            self.assertEqual(fetch.call_args.args[1], {"owner": "docker", "name": "compose"})
        with mock.patch.object(updater, "graphql", return_value={"repository": {"latestRelease": None}}):
            self.assertIsNone(updater.release_version(wait))
        for fields in ({"isDraft": True}, {"isPrerelease": True}, {"tagName": ""}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                with mock.patch.object(updater, "graphql", return_value={"repository": {"latestRelease": release | fields}}):
                    updater.release_version(wait)

    def test_exact_open_head_only_and_provider_failure_clears_old_value(self) -> None:
        rows = [retained(raw_pr(number)) for number in range(1, 6)]
        nodes = [{"id": f"pr:{row['number']}", "type": "pr", "repo": "google/gvisor", "number": row["number"],
                  "releaseWait": {"head": row["head"], "module": "llvm", "checkedVersion": "0.8.24",
                                  "confirmedAt": OLD, "nextAction": "Check the new release"}} for row in rows]
        rows[1]["head"] = "a" * 40
        rows[2]["status"] = "merged"
        rows[3]["status"] = "closed"
        for failure in (OSError("BCR unavailable"), RuntimeError("GitHub query failed")):
            with self.subTest(failure=failure):
                for row in rows:
                    row["releaseVersion"] = "stale"
                with mock.patch.object(updater, "REGISTRY", {"nodes": nodes}), \
                        mock.patch.object(updater, "release_version", side_effect=[failure, "0.8.26"]) as fetch, \
                        mock.patch("sys.stderr", new_callable=io.StringIO) as diagnostic:
                    updater.observe_release_versions(rows)
                self.assertEqual(fetch.call_args_list, [mock.call(nodes[0]["releaseWait"]), mock.call(nodes[4]["releaseWait"])])
                self.assertEqual([row["releaseVersion"] for row in rows], [None, None, None, None, "0.8.26"])
                self.assertIn(f"pr:1: {failure}", diagnostic.getvalue())
        with mock.patch.object(updater, "REGISTRY", {"nodes": []}):
            updater.observe_release_versions(rows)
        self.assertEqual(["releaseVersion" in row for row in rows], [False] * 5)

    def test_malformed_metadata_is_unavailable_not_a_stale_version(self) -> None:
        for metadata in ({}, {"versions": "0.8.26", "yanked_versions": {}},
                         {"versions": [None], "yanked_versions": {}}):
            with self.subTest(metadata=metadata), self.assertRaises(ValueError):
                self.observe({"module": "llvm"}, metadata)


class RegisteredPRBatchTest(unittest.TestCase):
    def test_request_budget_reserves_each_supplier_batch(self) -> None:
        registry = {"meta": {"repo": "google/gvisor", "repositories": {"google/gvisor": "copybara"}},
                    "nodes": [{"type": "pr", "repo": "google/gvisor", "number": 1}]}
        for count, limit in ((0, 64), (8, 65), (9, 66), (32, 68), (34, 69)):
            with self.subTest(count=count):
                nodes = [{"type": "pr", "repo": "supplier/project", "number": n + 1} for n in range(count)]
                self.assertEqual(updater.snapshot_request_limit({**registry, "nodes": registry["nodes"] + nodes + nodes}),
                                 limit)

    def setUp(self) -> None:
        self.rows = {}
        self.nodes = []
        for index, count in enumerate((2, 3, 6, 1, 1, 1, 2, 1, 1)):
            repo = f"supplier{index}/project"
            for number in range(1, count + 1):
                row = raw_pr(number, "CLOSED" if number == 1 else "OPEN")
                row.update(repository={"nameWithOwner": repo}, url=f"https://github.com/{repo}/pull/{number}")
                self.rows[repo, number] = row
                self.nodes.append({"type": "pr", "repo": repo, "number": number})
        self.batches = []

    def graphql(self, query: str) -> dict:
        matches = re.findall(r'(r\d+):repository\(owner:"([^"]+)",name:"([^"]+)"\)\{pullRequest\(number:(\d+)\)', query)
        self.assertIn(updater.FIELDS, query)
        self.assertIn(updater.TIMELINE, query)
        batch = {alias: (f"{owner}/{name}", int(number)) for alias, owner, name, number in matches}
        self.assertGreater(len(batch), 0)
        self.assertLessEqual(len(batch), updater.PR_BATCH_SIZE)
        self.batches.append(list(batch.values()))
        return {alias: {"pullRequest": copy.deepcopy(self.rows[identity]), "visibility": "PUBLIC"} for alias, identity in batch.items()}

    def fetch(self) -> dict:
        repositories = {repo for repo, _ in self.rows}
        with mock.patch.object(updater, "REGISTRY", {"nodes": self.nodes}), \
                mock.patch.object(updater, "graphql", side_effect=self.graphql):
            return updater.fetch_registered_prs(repositories)

    def test_batches_keep_equal_numbers_in_different_repositories(self) -> None:
        # This is the nine-repository supplier inventory that previously used
        # nine calls. All 18 observations, including terminal PRs, remain fresh.
        result = self.fetch()
        self.assertEqual([len(batch) for batch in self.batches], [8, 8, 2])
        self.assertEqual([identity for batch in self.batches for identity in batch], sorted(self.rows))
        self.assertEqual(result.keys(), self.rows.keys())
        for identity, row in result.items():
            self.assertGreater(datetime.fromisoformat(row["_retrievedAt"]), datetime.fromisoformat(OLD))
            self.assertEqual({**row, "_retrievedAt": OLD}, self.rows[identity])

    def test_missing_extra_or_mismatched_alias_fails_closed(self) -> None:
        query = self.graphql
        for failure in ("missing", "extra", "repository", "number", "unavailable", "private", "internal", "missing visibility"):
            with self.subTest(failure=failure):
                def malformed(text: str) -> dict:
                    response = query(text)
                    if failure == "missing":
                        del response["r0"]
                    elif failure == "extra":
                        response["r99"] = response["r0"]
                    elif failure == "unavailable":
                        response["r0"] = None
                    elif failure in ("private", "internal"):
                        response["r0"]["visibility"] = failure.upper()
                    elif failure == "missing visibility":
                        del response["r0"]["visibility"]
                    elif failure == "number":
                        response["r0"]["pullRequest"]["number"] += 1
                    else:
                        response["r0"]["pullRequest"]["repository"]["nameWithOwner"] = "other/project"
                    return response

                with mock.patch.object(self, "graphql", side_effect=malformed), \
                        self.assertRaisesRegex(RuntimeError, "Registered PR"):
                    self.fetch()


class IssueInventoryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.nodes = [{"id": f"issue:{index}", "type": "issue", "repo": repo, "number": index}
                      for index, repo in enumerate(["buildbuddy-io/buildbuddy", "docker/compose"] * 5, 1)]
        self.rows = {f"i{index}": {"visibility": "PUBLIC", "issue": {
            "url": f'https://github.com/{node["repo"]}/issues/{node["number"]}',
            "state": "CLOSED", "stateReason": "NOT_PLANNED", "closedAt": OLD, "updatedAt": LATER,
            "comments": {"nodes": [], "pageInfo": {"hasNextPage": False}},
        }} for index, node in enumerate(self.nodes)}
        self.batches = []

    def graphql(self, query: str, *, missing_issue_aliases: set[str]) -> dict:
        aliases = re.findall(r"(i\d+):repository", query)
        self.batches.append(aliases)
        self.assertLessEqual(len(aliases), updater.PR_BATCH_SIZE)
        self.assertEqual(missing_issue_aliases, set(aliases))
        return {alias: copy.deepcopy(self.rows[alias]) for alias in aliases}

    def test_all_repositories_refresh_closure_reason_and_reopening_in_batches(self) -> None:
        with mock.patch.object(updater, "REGISTRY", {"nodes": self.nodes}), \
                mock.patch.object(updater, "graphql", side_effect=self.graphql):
            closed = updater.collect_issues({})
            self.rows["i0"]["issue"].update(state="OPEN", stateReason="REOPENED", closedAt=None)
            reopened = updater.collect_issues({"issues": closed})
        self.assertEqual(self.batches, [[f"i{i}" for i in range(8)], ["i8", "i9"]] * 2)
        self.assertEqual(set(closed), {node["id"] for node in self.nodes})
        self.assertEqual((closed["issue:1"]["githubState"], closed["issue:1"]["githubStateReason"]),
                         ("closed", "NOT_PLANNED"))
        self.assertEqual((reopened["issue:1"]["githubState"], reopened["issue:1"]["closedAt"]), ("open", None))
        self.assertEqual(reopened["issue:2"]["githubState"], closed["issue:2"]["githubState"])

    def test_missing_and_relocated_issue_retains_history_while_other_records_refresh(self) -> None:
        prior = {"githubState": "closed", "githubStateReason": "COMPLETED", "updatedAt": OLD, "checkedAt": OLD}
        for row in (None, {"issue": None}, {"issue": {**self.rows["i0"]["issue"],
                                                      "url": "https://github.com/other/repo/issues/99"}}):
            with self.subTest(row=row), mock.patch.object(updater, "REGISTRY", {"nodes": self.nodes[:2]}), \
                    mock.patch.object(updater, "graphql", return_value={"i0": row, "i1": self.rows["i1"]}):
                result = updater.collect_issues({"issues": {"issue:1": prior}})
                self.assertEqual({key: result["issue:1"][key] for key in prior}, prior)
                self.assertIn("Last observation retained", result["issue:1"]["unavailable"])
                self.assertEqual(result["issue:2"]["githubStateReason"], "NOT_PLANNED")
                unknown = updater.collect_issues({})["issue:1"]
                self.assertEqual(unknown["githubState"], "unknown")
                self.assertIn("No provider observation", unknown["unavailable"])
        with mock.patch.object(updater, "REGISTRY", {"nodes": self.nodes[:1]}), \
                mock.patch.object(updater, "graphql", return_value={}):
            with self.assertRaisesRegex(RuntimeError, "inventory is incomplete"):
                updater.collect_issues({})

    def test_issue_discussion_reports_new_edits_and_truncation_once(self) -> None:
        node = self.nodes[0]
        issue = self.rows["i0"]["issue"]
        original = {"url": issue["url"] + "#issuecomment-1", "updatedAt": OLD, "author": {"login": "reporter"}}
        edited = {**original, "updatedAt": "2000-01-03T00:00:00Z"}
        new = {**edited, "url": issue["url"] + "#issuecomment-2"}
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}), mock.patch.object(updater, "graphql", self.graphql):
            issue["comments"]["nodes"] = [original]
            before = updater.collect_issues({})
            self.assertEqual(list(updater.issue_discussions(before, {})), [{"issue": node["id"], "latest": original}])
            before[node["id"]]["checkedAt"] = LATER
            issue["comments"] = {"nodes": [new, edited], "pageInfo": {"hasNextPage": True}}
            after = updater.collect_issues({"issues": before})
        self.assertEqual(list(updater.issue_discussions(after, {"issues": before})), [
            {"issue": node["id"], "comment": new}, {"issue": node["id"], "comment": edited},
            {"issue": node["id"], "gap": issue["url"]}])
        self.assertEqual(list(updater.issue_discussions(after, {"issues": after})), [])

    def test_filed_issue_feedback_survives_refresh_until_its_exact_answer(self) -> None:
        repo, number = "hermeticbuild/hermetic-launcher", 95
        url = f"https://github.com/{repo}/issues/{number}"
        receipt = {"kind": "issue", "outcome": "approved", "postedURL": url}
        source = {"id": "parent", "type": "branch", "settledReviews": [receipt, receipt,
                  {"kind": "issue", "outcome": "approved", "url": url + "1"}], "evidence": [url + "2"]}
        registry = {"nodes": [source]}
        issue = self.rows["i0"]["issue"]
        issue.update(id="I95", url=url, author={"login": updater.OWNER}, state="OPEN")
        def comment(n, login, at, kind="User"):
            return {"id": f"C{n}", "url": f"{url}#issuecomment-{n}", "author": {"login": login, "__typename": kind},
                    "createdAt": at, "updatedAt": at}
        first, second = comment(1, "maintainer", OLD), comment(2, "maintainer", LATER)
        bot = comment(3, "robot", LATER, "Bot")
        now = "2000-01-03T00:00:00Z"
        answer = comment(4, updater.OWNER, now)
        page = [first]
        issue["comments"] = {"nodes": [second, bot], "pageInfo": {"hasNextPage": True, "endCursor": "page2"}}

        def fetch(query, variables=None, **kwargs):
            if variables is None:
                self.assertEqual(kwargs["missing_issue_aliases"], {"i0"})
                self.assertIn(f'issue(number:{number})', query)
                return {"i0": {"visibility": "PUBLIC", "issue": copy.deepcopy(issue)}}
            self.assertEqual(variables, {"id": "I95", "after": "page2"})
            return {"node": {"url": url, "updatedAt": LATER, "repository": {"visibility": "PUBLIC"},
                             "comments": {"nodes": copy.deepcopy(page), "pageInfo": {"hasNextPage": False}}}}

        with mock.patch.object(updater, "REGISTRY", registry), mock.patch.object(updater, "graphql", side_effect=fetch):
            def refresh(previous):
                return {"issues": updater.collect_issues(previous)}

            def selected(snapshot):
                work = updater.worker_handoff(snapshot, [])
                self.assertEqual(work["nextWork"], next(iter(work["issueFeedback"]), None))
                return [r["id"] for r in work["issueFeedback"]]

            observed = refresh({})
            self.assertEqual(selected(observed), ["C1", "C2"])
            # The same draft can cover two exact revisions. It remains visible
            # while the contributor decides and clears only on delivery.
            addresses = [{key: item[key] for key in ("id", "url", "updatedAt")} for item in [first, second]]
            draft = {"kind": "reply", "status": "pending", "url": second["url"], "addresses": addresses}
            source["contributorReview"] = draft
            proposed = updater.worker_handoff(refresh(observed), [])
            self.assertIsNone(proposed["nextWork"])
            self.assertEqual([(r["id"], r["claimed"]) for r in proposed["issueFeedback"]], [("C1", True), ("C2", True)])
            del source["contributorReview"]
            # An unlinked post and a decision without its delivery receipt cannot settle either comment.
            issue["comments"]["nodes"].insert(0, answer)
            decision = {"kind": "reply", "outcome": "approved", "at": now, "url": first["url"]}
            source["settledReviews"].append(decision)
            repeated = refresh(observed)
            self.assertEqual(selected(repeated), ["C1", "C2"])
            decision["postedURL"] = answer["url"]
            answered = refresh(repeated)
            self.assertEqual(selected(answered), ["C2"])
            self.assertEqual(selected(refresh(answered)), ["C2"])
            first["updatedAt"] = "2000-01-04T00:00:00Z"
            issue["state"] = "CLOSED"
            issue["comments"]["nodes"].insert(0, comment(5, "maintainer", "2000-01-05T00:00:00Z"))
            self.assertEqual(selected(refresh(answered)), ["C2", "C1", "C5"])
            source["reviewWatch"] = {"inspected": [{"id": second["id"], "url": second["url"],
                "updatedAt": second["updatedAt"], "evidence": url + "#issuecomment-4"}]}
            self.assertEqual(selected(refresh(answered)), ["C1", "C5"])
            second["updatedAt"] = "2000-01-06T00:00:00Z"
            self.assertEqual(selected(refresh(answered)), ["C1", "C5", "C2"])
            # A legacy, truncated closed issue didn't previously see page 2.
            # Only a new or edited message since it was checked is a new obligation.
            first["updatedAt"] = OLD
            identity = next(iter(observed["issues"]))
            legacy = {"issues": {identity: {"comments": [bot], "olderComments": True, "checkedAt": now}}}
            self.assertEqual(selected(refresh(legacy)), ["C5", "C2"])
            issue["author"] = {"login": "someone-else"}
            self.assertEqual(selected(refresh(observed)), [])
            # Removing publication authority clears even a stale snapshot from the worker.
            source["settledReviews"].clear()
            self.assertEqual(selected(observed), [])

    def test_retry_interrupted_query_within_request_budget(self) -> None:
        reply = {"data": {"viewer": {"login": "octocat"}, "rateLimit": {"cost": 1, "remaining": 4000}}}
        success = subprocess.CompletedProcess([], 0, json.dumps(reply), "")
        for diagnostic in (
            "gh: HTTP 503",
            "unexpected end of JSON input",
            "gh: Something went wrong while executing your query on 2026-11-09T17:17:37Z. "
            "Please include `D818:9757:37F92B:3CAE19:6AF20028` when reporting this issue.",
        ):
            failure = subprocess.CompletedProcess([], 1, "", diagnostic)
            with self.subTest(diagnostic=diagnostic), mock.patch.object(updater, "requests", updater.REQUEST_LIMIT - 2), \
                    mock.patch.object(updater, "query_cost", 0), mock.patch.object(updater, "rate_remaining", None), \
                    mock.patch.object(updater.subprocess, "run", side_effect=[failure, success]) as run:
                self.assertEqual(updater.graphql("{ viewer { login } }"), {"viewer": {"login": "octocat"}})
                first, retry = run.call_args_list
                self.assertEqual(first, retry)
                self.assertEqual((updater.requests, updater.query_cost, updater.rate_remaining),
                                 (updater.REQUEST_LIMIT, 1, 4000))
            with self.subTest(exhausted=diagnostic), mock.patch.object(updater, "requests", updater.REQUEST_LIMIT - 1), \
                    mock.patch.object(updater.subprocess, "run", return_value=failure) as run:
                with self.assertRaises(updater.GitHubTransportError):
                    updater.graphql("{ viewer { login } }")
                run.assert_called_once()
            with self.subTest(repeated=diagnostic), mock.patch.object(updater, "requests", 0), \
                    mock.patch.object(updater.subprocess, "run", return_value=failure) as run:
                with self.assertRaises(updater.GitHubTransportError):
                    updater.graphql("{ viewer { login } }")
                self.assertEqual((run.call_count, updater.requests), (2, 2))

    def test_partial_gh_exit_retains_missing_issue_and_refreshes_sibling(self) -> None:
        prior = {"githubState": "closed", "updatedAt": OLD, "checkedAt": OLD}
        response = {"data": {"i0": {"issue": None}, "i1": self.rows["i1"],
                             "rateLimit": {"cost": 1, "remaining": 4000}},
                    "errors": [{"type": "NOT_FOUND", "path": ["i0", "issue"],
                                "message": "Could not resolve to an Issue"}]}
        completed = subprocess.CompletedProcess([], 1, json.dumps(response), "gh: Could not resolve to an Issue")
        with mock.patch.object(updater, "REGISTRY", {"nodes": self.nodes[:2]}), \
                mock.patch.object(updater, "requests", 0), \
                mock.patch.object(updater, "query_cost", 0), \
                mock.patch.object(updater, "rate_remaining", None), \
                mock.patch.object(updater.subprocess, "run", return_value=completed) as run:
            result = updater.collect_issues({"issues": {"issue:1": prior}})
            self.assertEqual({key: result["issue:1"][key] for key in prior}, prior)
            self.assertIn("Last observation retained", result["issue:1"]["unavailable"])
            self.assertEqual(result["issue:2"]["updatedAt"], LATER)
            self.assertEqual(result["issue:2"]["githubState"], "closed")
            self.assertEqual((updater.requests, updater.query_cost, updater.rate_remaining), (1, 1, 4000))
            run.assert_called_once()

        for error in ({"type": "FORBIDDEN", "path": ["i0", "issue"]},
                      {"type": "NOT_FOUND", "path": ["unknown", "issue"]},
                      {"type": "NOT_FOUND", "path": ["i0", "pullRequest"]},
                      {"type": "NOT_FOUND", "path": ["i0"]}):
            with self.subTest(error=error), mock.patch.object(updater, "REGISTRY", {"nodes": self.nodes[:2]}), \
                    mock.patch.object(updater, "requests", 0), \
                    mock.patch.object(updater.subprocess, "run", return_value=subprocess.CompletedProcess(
                        [], 1, json.dumps({**response, "errors": [error]}), "gh: query failed")) as run:
                with self.assertRaisesRegex(RuntimeError, "GitHub query failed"):
                    updater.collect_issues({})
                run.assert_called_once()


class ChangedMasterMergeabilityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = "google/gvisor"
        self.master = "e" * 40
        self.previous = {"limits": {"repositories": {self.repo: {"masterHead": "a" * 40}}}}
        self.inventory = {self.repo: {"mergeabilityRecheck": {"status": "budget-exhausted"}}}
        self.refreshed = {}
        self.sources = []
        self.batches = []
        self.enterContext(mock.patch.object(updater, "requests", updater.REQUEST_LIMIT))
        self.enterContext(mock.patch.object(updater, "query_cost", 400))
        self.enterContext(mock.patch.object(updater, "rate_remaining", 4000))
        self.enterContext(mock.patch.object(updater.subprocess, "run", side_effect=self.response))

    def add(self, number: int, *, source: dict | None = None, state: str = "OPEN",
            repo: str = "google/gvisor", branch: str = "master", matches: bool = True) -> dict:
        raw = raw_pr(number, state)
        raw.update(mergeable="UNKNOWN", headRef={"name": raw["headRefName"], "target": {"oid": raw["headRefOid"]}})
        raw["baseRef"]["name"] = branch
        self.refreshed[repo, number] = raw
        row = retained(raw)
        row["repo"] = repo
        if source is None:
            self.sources.append(row)
        else:
            row.update(matchesSourceHead=matches, sourceHead=source["head"])
            source["imports"].append(row)
        return row

    def response(self, argv: list, **kwargs) -> subprocess.CompletedProcess:
        query = json.loads(kwargs["input"])["query"]
        batch = [int(n) for n in re.findall(r"p(\d+):pullRequest", query)]
        self.batches.append(batch)
        records = {f"p{n}": {**self.refreshed[self.repo, n], "mergeable": "CONFLICTING"} for n in batch}
        return subprocess.CompletedProcess(argv, 0, json.dumps({"data": {
            "repository": records, "rateLimit": {"cost": 1, "remaining": 3999}}}), "")

    def recheck(self) -> dict | None:
        return updater.recheck_changed_master(self.previous, self.inventory, self.sources, self.refreshed)

    def test_two_source_conflicts_and_current_export_after_master_moves(self) -> None:
        self.add(16871)
        source = self.add(17092)
        self.add(17124, source=source)
        self.add(17118, source=source, matches=False)
        self.add(16466, state="CLOSED")
        closed = self.add(17210, state="MERGED")
        self.add(17508, source=closed)
        self.add(12, repo="other/project")
        self.add(17201, branch="release")
        self.add(17202)["branchHead"] = "b" * 40
        self.add(17203)["mergeable"] = "MERGEABLE"
        self.add(17204)
        self.refreshed[self.repo, 17204]["_mergeabilityRetrievedAt"] = OLD
        result = self.recheck()
        self.assertEqual(self.batches, [[16871, 17092, 17124]])
        self.assertEqual((result["requests"], result["graphqlCost"]), (1, 1))
        self.assertEqual((result["status"], result["master"]), ("completed", self.master))
        self.assertEqual([source["mergeable"], source["imports"][0]["mergeable"]], ["CONFLICTING"] * 2)
        self.assertEqual(source["imports"][1]["mergeable"], "UNKNOWN")

    def test_limit_and_no_reserve_for_other_consumers(self) -> None:
        for number in range(1, 197):
            self.add(number)
        result = self.recheck()
        self.assertEqual([len(batch) for batch in self.batches], [64, 64, 64])
        self.assertEqual(result["status"], "budget-exhausted")
        self.assertEqual((result["requests"], result["graphqlCost"]), (3, 3))
        self.assertEqual([r["number"] for r in self.sources if r["mergeable"] == "UNKNOWN"], list(range(193, 197)))
        with self.assertRaisesRegex(RuntimeError, "request limit"):
            updater.graphql("query { viewer { login } }")
        self.assertEqual(len(self.batches), 3)

    def test_legacy_master_clock_requires_a_gvisor_watch(self) -> None:
        self.add(16871)
        watches = [{"id": repo, "repo": repo, "defaultBranchCheck": {"context": "test"}}
                   for repo in [self.repo, "another/repo"]]
        with mock.patch.object(updater, "REGISTRY", {"investigations": watches}):
            prior = {"branch": "master", "head": "a" * 40}
            self.previous = {"defaultBranchChecks": {"another/repo": prior}}
            self.assertIsNone(self.recheck())
            self.previous["defaultBranchChecks"][self.repo] = prior
            self.assertEqual(self.recheck()["numbers"], [16871])

    def test_no_new_master_or_no_unresolved_current_row(self) -> None:
        row = self.add(16871)
        self.previous["limits"]["repositories"][self.repo]["masterHead"] = self.master
        self.assertIsNone(self.recheck())
        self.previous["limits"]["repositories"][self.repo]["masterHead"] = "a" * 40
        row["mergeable"] = "MERGEABLE"
        self.assertIsNone(self.recheck())
        row["mergeable"] = "UNKNOWN"
        self.inventory[self.repo]["mergeabilityRecheck"]["status"] = "completed"
        self.assertIsNone(self.recheck())
        self.assertEqual(self.batches, [])
        self.assertEqual(self.inventory[self.repo]["masterHead"], self.master)


class MergeabilityBatchTest(unittest.TestCase):
    def setUp(self) -> None:
        self.enterContext(mock.patch.object(updater, "MERGEABILITY_BATCH_SIZE", 8))
        self.rows = [raw_pr(number) for number in range(1, 18)]
        for row in self.rows:
            row["mergeable"] = "UNKNOWN"
        self.batches = []

    def graphql(self, query: str) -> dict:
        numbers = [int(n) for n in re.findall(r"p(\d+):pullRequest", query)]
        self.batches.append(numbers)
        updater.requests += 1
        return {"repository": {f"p{n}": {**raw_pr(n),
                "mergeable": "CONFLICTING" if n == 13 else "MERGEABLE"} for n in numbers}}

    def test_large_unknown_inventory_uses_bounded_head_checked_batches(self) -> None:
        with mock.patch.object(updater, "requests", 0), \
                mock.patch.object(updater, "graphql", side_effect=self.graphql):
            result = updater.recheck_unknown_mergeability(self.rows)
        self.assertEqual(result, {"status": "completed", "numbers": list(range(1, 18))})
        self.assertEqual(self.batches, [list(range(1, 9)), list(range(9, 17)), [17]])
        self.assertEqual([row["number"] for row in self.rows if row["mergeable"] == "CONFLICTING"], [13])
        self.assertTrue(all("_mergeabilityRetrievedAt" in row for row in self.rows))

    def test_late_transport_failure_preserves_completed_batch_only(self) -> None:
        def fail_second(query: str) -> dict:
            if self.batches:
                raise updater.GitHubTransportError("HTTP 502")
            return self.graphql(query)

        with mock.patch.object(updater, "requests", 0), \
                mock.patch.object(updater, "graphql", side_effect=fail_second):
            result = updater.recheck_unknown_mergeability(self.rows)
        self.assertEqual(result["status"], "unavailable")
        self.assertEqual([row["mergeable"] for row in self.rows], ["MERGEABLE"] * 8 + ["UNKNOWN"] * 9)
        self.assertEqual([row["number"] for row in self.rows if "_mergeabilityRetrievedAt" in row], list(range(1, 9)))

    def test_request_budget_stops_before_next_batch(self) -> None:
        with mock.patch.object(updater, "requests", updater.REQUEST_LIMIT - 1), \
                mock.patch.object(updater, "graphql", side_effect=self.graphql):
            result = updater.recheck_unknown_mergeability(self.rows)
            self.assertEqual(updater.requests, updater.REQUEST_LIMIT)
        self.assertEqual(result["status"], "budget-exhausted")
        self.assertEqual(self.batches, [list(range(1, 9))])
        self.assertEqual([row["mergeable"] for row in self.rows], ["MERGEABLE"] * 8 + ["UNKNOWN"] * 9)

    def test_pending_recalculation_preserves_only_the_verified_head_and_base(self) -> None:
        row = retained(self.rows[0])
        row.update(status="open", mergeable="UNKNOWN", checkedAt=LATER, mergeabilityCheckedAt=LATER,
                   branchHead=row["head"], base="b" * 40)
        for state in ("MERGEABLE", "CONFLICTING"):
            row["mergeabilityObservation"] = {"state": state, "head": row["head"], "base": row["base"], "checkedAt": OLD}
            for change in ({}, {"head": "d" * 40}, {"branchHead": None}, {"base": "c" * 40}):
                with self.subTest(state=state, change=change):
                    sample = {**row, **change}
                    updater.recheck_snapshot_mergeability([], [sample], "google/gvisor")
                    self.assertEqual(sample["mergeable"], "UNKNOWN" if change else state)
                    self.assertEqual(sample["mergeabilityCheckedAt"], LATER if change else OLD)

    def test_recheck_rejects_changed_export_and_preserves_all_copies(self) -> None:
        first = retained(self.rows[12])
        second = copy.deepcopy(first)
        with mock.patch.object(updater, "graphql", side_effect=self.graphql), mock.patch.object(updater, "requests", 0):
            updater.recheck_snapshot_mergeability([self.rows[12]], [first, second], "google/gvisor")
            self.assertEqual(self.batches, [[13]])
            self.assertEqual(first["mergeabilityObservation"]["state"], "CONFLICTING")
            self.assertEqual(first["mergeabilityObservation"]["base"], self.rows[12]["baseRef"]["target"]["oid"])
            self.assertEqual(first, second)
            for row in (first, second):
                row["mergeable"] = "UNKNOWN"
            self.rows[12]["mergeable"] = "UNKNOWN"
            second["head"] = "a" * 40
            with self.assertRaisesRegex(RuntimeError, "changed during mergeability recheck"):
                updater.recheck_snapshot_mergeability([self.rows[12]], [first, second], "google/gvisor")

    def test_reread_clocks_pass_the_snapshot_validator(self) -> None:
        rows = [retained(raw) for raw in self.rows]
        previous = {"state": "CONFLICTING", "head": rows[0]["head"], "base": rows[0]["base"], "checkedAt": OLD}
        rows[0]["mergeabilityObservation"] = previous

        def recheck(query: str) -> dict:
            result = self.graphql(query)
            result["repository"]["p1"]["baseRef"]["target"]["oid"] = "b" * 40
            return result

        with mock.patch.object(updater, "requests", updater.REQUEST_LIMIT - 1), \
                mock.patch.object(updater, "graphql", side_effect=recheck):
            result = updater.recheck_snapshot_mergeability(self.rows, rows, "google/gvisor")
            self.assertEqual(updater.requests, updater.REQUEST_LIMIT)
        self.assertEqual(result["status"], "budget-exhausted")
        self.assertEqual(self.batches, [list(range(1, 9))])
        self.assertEqual([row["mergeable"] for row in rows], ["UNKNOWN"] + ["MERGEABLE"] * 7 + ["UNKNOWN"] * 9)
        self.assertEqual(rows[0]["mergeabilityObservation"], previous)
        for row in rows:
            self.assertEqual(row["checkedAt"], row["mergeabilityCheckedAt"])
        self.assertEqual([row["number"] for row in rows if row["checkedAt"] != OLD], list(range(1, 9)))

        # Validate the reobserved PRs independently of the last published snapshot.
        meta = {"repo": "google/gvisor", "owner": "tamird", "updatedAt": OLD}
        registry = {"meta": meta, "nodes": [], "edges": [], "groups": []}
        snapshot = {"schema": 1, "repo": meta["repo"], "owner": meta["owner"], "registryDate": OLD,
                    "checkedAt": rows[0]["checkedAt"], "prs": rows, "issues": {}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "app.js").symlink_to(updater.ROOT / "app.js")
            (root / "draft.js").symlink_to(updater.ROOT / "draft.js")
            (root / "registry.json").write_text(json.dumps(registry))
            (root / "github-status.json").write_text(json.dumps(snapshot))
            subprocess.run(["node", updater.ROOT / "metadata-preflight.mjs", root],
                           check=True, stdout=subprocess.DEVNULL, timeout=30)


class CollectorHistoryTest(unittest.TestCase):
    def test_open_inventory_keeps_more_than_200_authored_prs(self) -> None:
        expected = dict.fromkeys(range(1, 202), updater.OWNER)
        expected[202] = "other"
        self.open_rows = [{"number": number, "author": {"login": author}} for number, author in expected.items()]
        with mock.patch.object(updater, "requests", 0), mock.patch.object(updater, "graphql", side_effect=self.graphql):
            self.assertEqual(updater.open_inventory(), (expected, {}))
        self.assertEqual(self.inventory_pages, 3)

    def test_default_branch_status_is_read_with_only_the_first_inventory_page(self) -> None:
        identity = "investigation:master-pgo"
        context = "buildkite/pgo-profiles"
        self.registry["investigations"] = [{"id": identity, "status": "active", "defaultBranchCheck": {"context": context}}]
        url = "https://buildkite.com/gvisor/pgo-profiles/builds/37"
        for index, state in enumerate(("FAILURE", "ERROR", "PENDING", "EXPECTED", "SUCCESS", None), start=1):
            with self.subTest(state=state):
                head = str(index) * 40
                value = {"context": context, "state": state, "targetUrl": url, "description": "Build #37"} if state else None
                def query(text, variables):
                    result = self.graphql(text, variables)
                    if variables["after"] is None:
                        self.assertIn('context(name:"buildkite/pgo-profiles")', text)
                        result["repository"]["defaultBranchRef"] = {"name": "master", "target": {"oid": head, "status": {"c0": value}}}
                    else:
                        self.assertNotIn("defaultBranchRef", text)
                    return result
                with mock.patch.object(updater, "REGISTRY", self.registry), mock.patch.object(updater, "graphql", side_effect=query) as requests:
                    numbers, observed = updater.open_inventory()
                self.assertEqual(len(numbers), len(self.open_rows))
                self.assertEqual(requests.call_count, 2)
                self.assertEqual(observed, {identity: {"head": head, "branch": "master", "context": context,
                                                       "state": state or "MISSING", "url": url if state else None,
                                                       "description": "Build #37" if state else None}})

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.path = self.root / "github-status.json"
        self.registry = {"meta": {"repo": "google/gvisor", "owner": "tamird", "updatedAt": OLD},
                         "nodes": [{"id": "pr:5", "type": "pr", "repo": "google/gvisor", "number": 5}]}
        self.previous = {
            "schema": 1, "repo": "google/gvisor", "owner": "tamird", "checkedAt": OLD,
            "prs": [retained(raw_pr(1, "MERGED"), [linked(imported(101, 1), 1), linked(imported(102, 1, "CLOSED"), 1)]),
                    retained(raw_pr(2, "CLOSED", author="other")),
                    retained(raw_pr(3), [linked(imported(103, 3, "CLOSED"), 3), linked(imported(104, 3, "CLOSED"), 3)]),
                    retained(raw_pr(4))],
        }
        # Retained terminal history can grow without adding detail queries.
        self.previous["prs"].extend(retained(raw_pr(n, "MERGED")) for n in range(200, 300))
        self.original_bytes = (json.dumps(self.previous) + "\n").encode()
        self.path.write_bytes(self.original_bytes)
        self.raw = {2: raw_pr(2, author="other", head=202), 3: raw_pr(3), 4: raw_pr(4, "MERGED"),
                    5: raw_pr(5, "CLOSED"), 6: raw_pr(6), 101: imported(101, 1),
                    103: imported(103, 3, head=113), 104: imported(104, 3, "CLOSED"), 105: imported(105, 3)}
        self.raw[4].update(mergedAt=LATER, closedAt=LATER, updatedAt=LATER)
        self.raw[3]["timelineItems"]["nodes"] = [{"source": self.raw[n]} for n in (103, 104, 105)]
        self.open_rows = [{"number": n, "author": {"login": self.raw[n]["author"]["login"]}}
                          for n in (2, 3, 6, 101, 103, 105)]
        self.open_rows += [{"number": n, "author": {"login": "untracked"}} for n in range(500, 600)]
        self.requested: list[int] = []
        self.inventory_pages = 0
        self.failure: str | None = None

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        updater.requests += 1
        if updater.requests > updater.REQUEST_LIMIT:
            raise RuntimeError("request cap exceeded")
        if 'object(expression:"HEAD:MAINTAINERS.md")' in query:
            roster = ("<!-- Generated from governance/maintainers.yaml by\n"
                      "Name | GitHub | Areas\n--- | --- | ---\n"
                      "Maintainer | [@kerumeto](https://github.com/kerumeto) | Core\n"
                      "\n## Emeritus Maintainers\n")
            return {"repository": {"object": {"oid": "b" * 40, "text": roster},
                                   "areas": {"text": "areas: []"},
                                   "roster": {"text": 'maintainers: [{github: kerumeto, status: ACTIVE, areas: []}]'}}}
        if "reviewed-by:" in query:
            return {alias: {"nodes": []} for alias in re.findall(r"([ra]\d+):search", query)}
        if "formal:search(" in query:
            self.assertIn("repo:google/gvisor is:pr is:open", query)
            self.assertNotIn("repo:other/", query)
            empty = {"pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": []}
            return {"formal": empty, "mentioned": empty, "repository": {"latest": empty, "backfill": empty}}
        if "pullRequests(states:OPEN" in query:
            self.inventory_pages += 1
            offset = int((variables or {}).get("after") or 0)
            if self.failure == "inventory" and offset:
                raise updater.GitHubTransportError("inventory transport failed")
            rows = copy.deepcopy(self.open_rows[offset:offset + 100])
            return {"repository": {"pullRequests": {
                "totalCount": len(self.open_rows), "nodes": rows,
                "pageInfo": {"hasNextPage": offset + 100 < len(self.open_rows), "endCursor": str(offset + 100)},
            }}}
        if 'r0:repository(' in query:
            matches = re.findall(r'(r\d+):repository\(owner:"([^"]+)",name:"([^"]+)"\)\{pullRequest\(number:(\d+)\)', query)
            self.requested.extend(int(number) for _, _, _, number in matches)
            return {alias: {"pullRequest": copy.deepcopy(self.raw[int(number)]), "visibility": "PUBLIC"}
                    for alias, _, _, number in matches}
        numbers = [int(n) for n in re.findall(r"p(\d+):pullRequest", query)]
        self.assertTrue(numbers, query)
        self.requested.extend(numbers)
        if self.failure == "required":
            raise updater.GitHubTransportError("required detail transport failed")
        response = {f"p{n}": copy.deepcopy(self.raw[n]) for n in numbers}
        if self.failure == "footer" and "p105" in response:
            response["p105"]["body"] = response["p105"]["body"].replace(f"{3:040x}", "a" * 40)
        return {"repository": response}

    def collect(self) -> dict:
        updater.requests = 0
        with mock.patch.multiple(updater, ROOT=self.root, REGISTRY=self.registry), \
                mock.patch.object(updater, "graphql", side_effect=self.graphql), \
                mock.patch.object(updater.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            updater.main()
        return json.loads(self.path.read_text())

    def test_derive_snapshot_preserves_observations_without_api_calls(self) -> None:
        self.registry["meta"]["branchCleanup"] = {
            "owner": "root", "nextAction": "Keep broader cleanup blocked.",
            "pendingApproval": {"status": "Broader original plan not approved"}}
        self.previous["branchCleanup"] = {"owner": "Agent", "due": True}
        source = self.previous["prs"][3]
        export = linked(imported(105, 4, "MERGED"), 4)
        export.update(sourceHead="9" * 40, matchesSourceHead=False)
        source["imports"] = [export]
        source["terminalImportHandoff"] = updater.terminal_import_handoff(source, {}, {})
        self.assertEqual(source["terminalImportHandoff"]["action"], "inspect-terminal-import")
        self.registry["nodes"].append({"id": "pr:4", "type": "pr", "repo": "google/gvisor", "number": 4,
                                      "followup": {"owner": "root", "sourceHead": source["head"],
                                                   "observedAt": LATER, "evidence": [export["url"]],
                                                   "nextAction": "Current source remains unimported; await maintainer review."}})
        conflicted = self.previous["prs"][2]
        conflicted["mergeable"] = "CONFLICTING"
        self.registry["nodes"].append({"id": "pr:3", "type": "pr", "repo": "google/gvisor", "number": 3,
                                      "followup": {"owner": "root", "sourceHead": conflicted["head"], "base": conflicted["base"],
                                                   "mergeable": "CONFLICTING", "nextAction": "Keep sensitive work held."}})
        self.previous["mergeabilityHandoff"] = [{"number": 3, "owner": "Agent"}]
        self.previous["workStates"] = {"pr:3": {"conflicts": {
            "scope": conflicted["head"], "since": OLD, "basis": "observed"}}}
        watched = retained(raw_pr(500, author="contributor"))
        reply = {"id": "reply", "url": watched["url"] + "#reply", "kind": "comment",
                 "body": "@tamird, updated.", "author": {"login": "contributor", "__typename": "User"},
                 "createdAt": LATER, "updatedAt": LATER}
        watched["feedback"] = {"complete": True, "items": [reply]}
        self.previous["reviewPRs"] = [watched]
        self.registry["investigations"] = [{"id": "investigation:external-reviews", "reviewWatch": {
            "repo": watched["repo"], "numbers": [500], "owner": "Reviewer", "reviewers": ["tamird"], "since": OLD,
            "inspected": [{"id": "reply", "url": reply["url"], "head": watched["head"],
                           "updatedAt": LATER, "evidence": reply["url"]}]}}]
        self.path.write_text(json.dumps(self.previous))
        expected = copy.deepcopy(self.previous)
        expected["prs"][3].pop("terminalImportHandoff")
        with mock.patch.multiple(updater, ROOT=self.root, REGISTRY=self.registry), \
                mock.patch.object(updater, "graphql", side_effect=AssertionError("Unexpected API call")) as api, \
                mock.patch.object(updater.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            expected["registryDate"] = self.registry["meta"]["updatedAt"]
            expected["repositories"] = updater.repository_policies(self.registry)
            expected["publishedDecisions"] = updater.published_decisions(expected["prs"], self.registry, self.previous)
            expected["reviewerHandoff"] = updater.reviewer_handoff(expected["prs"], self.previous)
            expected["reviewWatchHandoff"] = updater.review_watch_handoff(expected["prs"] + expected["reviewPRs"], self.previous)
            expected["mergeabilityHandoff"] = updater.mergeability_handoff(updater.check_report(expected["prs"], self.previous), self.previous)
            expected["branchCleanup"] = updater.branch_cleanup_handoff(self.registry, OLD)
            expected["workStates"] = updater.record_states(expected["prs"], self.registry, self.previous, OLD)
            updater.derive_snapshot()
        actual = json.loads(self.path.read_text())
        self.assertEqual(actual, expected)
        self.assertEqual(actual["checkedAt"], OLD)
        inspected, = actual["reviewPRs"]
        self.assertEqual(inspected.pop("inspectedReviewHeads"), {"reply": watched["head"]})
        self.assertEqual(inspected, watched)
        self.assertEqual(actual["prs"], expected["prs"])
        preserved = copy.deepcopy(actual["prs"])
        preserved[3]["terminalImportHandoff"] = source["terminalImportHandoff"]
        self.assertEqual(preserved, self.previous["prs"])
        with mock.patch.object(updater, "REGISTRY", self.registry):
            self.assertIsNone(updater.worker_handoff(actual, [])["nextWork"])
        self.assertEqual(actual["reviewWatchHandoff"], [])
        conflict, = actual["mergeabilityHandoff"]
        self.assertEqual((conflict["owner"], conflict["action"], conflict["conflictObservedSince"]),
                         ("root", "Keep sensitive work held.", OLD))
        api.assert_not_called()

    def test_publication_hands_incoming_request_to_supervisor(self) -> None:
        pr = self.raw[2]
        message = {"body": "@tamird PTAL", "createdAt": OLD, "updatedAt": OLD,
                   "author": {"login": "other", "__typename": "User"},
                   "id": "request", "url": pr["url"] + "#issuecomment-123"}
        self.registry["nodes"].append({"id": "pr:2", "type": "pr", "repo": "google/gvisor", "number": 2,
                                      "reviewWatch": {"inspected": [{"id": message["id"], "url": message["url"],
                                         "head": pr["headRefOid"], "updatedAt": OLD,
                                         "evidence": "https://github.com/tamird/gvisor/actions/runs/42245055323"}]}})
        pr["comments"]["nodes"].append(message)
        with mock.patch("builtins.print") as log:
            snapshot = self.collect()
        request, = snapshot["incomingReviewRequests"]
        self.assertEqual((request["repo"], request["id"], request["url"]), ("google/gvisor", "request", message["url"]))
        self.assertIn(mock.call(json.dumps({"incomingReviewRequest": request})), log.call_args_list)

        pr["reviews"]["nodes"].append({"id": "submitted", "url": pr["url"] + "#pullrequestreview-5804754005",
                                      "body": "I checked the updated implementation.", "submittedAt": LATER,
                                      "updatedAt": LATER, "state": "COMMENTED", "authorAssociation": "CONTRIBUTOR",
                                      "author": {"login": "tamird", "__typename": "User"},
                                      "commit": {"oid": pr["headRefOid"]}})
        self.assertEqual(self.collect()["incomingReviewRequests"], [])

    def test_main_publishes_fresh_release_observation_and_survives_unavailability(self) -> None:
        self.registry["nodes"].append({"id": "pr:3", "type": "pr", "repo": "google/gvisor", "number": 3,
                                       "releaseWait": {"head": f"{3:040x}", "module": "llvm"}})
        with mock.patch.object(updater, "release_version", side_effect=[
            "0.8.26", updater.http.client.IncompleteRead(b"partial", 20),
        ]):
            first = self.collect()
            second = self.collect()
        self.assertEqual(next(pr for pr in first["prs"] if pr["number"] == 3)["releaseVersion"], "0.8.26")
        self.assertIsNone(next(pr for pr in second["prs"] if pr["number"] == 3)["releaseVersion"])
        self.assertEqual([pr["number"] for pr in second["prs"]], [pr["number"] for pr in first["prs"]])

    def test_explicit_external_review_subscription_and_event_deduplication(self) -> None:
        watch = {"owner": "root", "reviewers": ["hostinet_delivery", "node_tls_sni", "work_map_current"]}
        self.registry["nodes"].append({"id": "pr:500", "type": "pr", "repo": "google/gvisor",
                                       "number": 500, "reviewWatch": watch})
        self.raw[500] = raw_pr(500, author="EtiennePerot")
        current = self.collect()
        self.assertIn(500, self.requested)
        pr = next(pr for pr in current["prs"] if pr["number"] == 500)
        with mock.patch.object(updater, "REGISTRY", self.registry):
            events = updater.review_watch_report(current["prs"], self.previous)
            self.assertEqual([(event["number"], event["head"], event["owner"]) for event in events],
                             [(500, pr["head"], "root")])
            self.assertEqual(updater.review_watch_report(current["prs"], current), [])
            changed = copy.deepcopy(pr)
            changed["head"] = "a" * 40
            self.assertEqual(updater.review_watch_report([changed], current)[0]["head"], "a" * 40)
            review = {"id": "external-review", "kind": "review", "body": "The measured CPU includes GC.",
                      "updatedAt": LATER, "author": {"login": "review-bot", "__typename": "Bot"}}
            changed = copy.deepcopy(pr)
            changed["feedback"]["items"].append(review)
            event = updater.review_watch_report([changed], current)[0]
            self.assertEqual([item["id"] for item in event["feedback"]], ["external-review"])
            seen = {"prs": [copy.deepcopy(changed)]}
            self.assertEqual(updater.review_watch_report([changed], seen), [])
            review["body"] = "Updated GC finding."
            self.assertEqual(len(updater.review_watch_report([changed], seen)), 1)
            review["author"]["login"] = "tamird"
            self.assertEqual(updater.review_watch_report([changed], current), [])
            review["author"]["login"] = "external"
            review["body"] = ""
            self.assertEqual(updater.review_watch_report([changed], current), [])
            changed = copy.deepcopy(pr)
            changed["status"] = "merged"
            self.assertEqual(updater.review_watch_report([changed], current)[0]["status"], "merged")
            self.assertEqual(updater.review_watch_report([changed], {"prs": [changed]}), [])

    def test_posted_review_starts_handoff_without_another_subscription(self) -> None:
        pr = retained(raw_pr(500, author="contributor"))
        own = {"id": "review", "url": pr["url"] + "#pullrequestreview-11", "kind": "review",
               "author": {"login": "tamird", "__typename": "User"}, "submittedAt": OLD}
        incoming = {"id": "response", "url": pr["url"] + "#issuecomment-12", "kind": "comment",
                    "author": {"login": "maintainer", "__typename": "User"},
                    "body": "@tamird, can you check this revision?", "updatedAt": LATER, "createdAt": LATER}
        pr["feedback"] = {"complete": True, "items": [own, incoming]}
        node = {"id": "pr:500", "type": "pr", "repo": pr["repo"], "number": 500,
                "settledReviews": [{"kind": "review", "outcome": "approved", "url": own["url"]}]}
        self.registry["nodes"].append(node)
        with mock.patch.object(updater, "REGISTRY", self.registry):
            self.assertNotIn((pr["repo"], 500), updater.review_watches())  # No extra fetch.
            self.assertEqual(updater.review_watch_handoff([pr], {}), [])
            self.assertIsNone(updater.posted_review(pr, {}, {}))  # Unregistered review.
            self.assertIsNone(updater.posted_review({**pr, "authorLogin": "tamird"}, node, {}))
            self.assertIsNone(updater.posted_review({**pr, "status": "merged"}, node, {}))
            self.assertIsNone(updater.posted_review({**pr, "feedback": {"items": [
                {**own, "author": incoming["author"]}]}}, node, {}))  # Not our posted review.
            receipt = updater.posted_review(pr, node, {})
            self.assertEqual(receipt, {"id": "review", "url": own["url"], "at": OLD})
            pr["postedReview"] = receipt
            record, = updater.review_watch_handoff([pr], {})
            self.assertEqual((record["id"], record["assigned"]), ("response", False))
            partial = {**pr, "feedback": {"complete": False, "items": []}}
            self.assertEqual(updater.posted_review(partial, node, pr), receipt)
            again, = updater.review_watch_handoff([partial], {"reviewWatchHandoff": [record]})
            self.assertEqual(again["id"], "response")
            self.assertFalse(again["feedbackComplete"])
            invitation = {"number": 77}
            def work():
                retained = updater.review_watch_handoff([pr], {})
                return updater.worker_handoff({"reviewPRs": [pr], "reviewWatchHandoff": retained}, [invitation])

            self.assertEqual(work()["nextWork"]["id"], incoming["id"])
            node["followup"] = {"sourceHead": pr["head"], "observedAt": OLD, "owner": "Test owner",
                                "nextAction": "Run both modes.", "evidence": [incoming["url"]]}
            self.assertFalse(work()["nextWork"]["claimed"])  # Old waiting note.
            node["followup"]["observedAt"] = LATER
            claimed = work()
            self.assertEqual(claimed["nextWork"], invitation)
            self.assertEqual([(r["action"], r["owner"]) for r in claimed["reviewFollowups"]],
                             [("Run both modes.", "Test owner")])
            another = {**incoming, "id": "another", "url": pr["url"] + "#issuecomment-13"}
            pr["feedback"]["items"].append(another)
            self.assertEqual(work()["nextWork"]["url"], another["url"])
            pr["feedback"]["items"].pop()
            incoming["updatedAt"] = "2000-01-03T01:00:00Z"
            self.assertEqual(work()["nextWork"]["id"], incoming["id"])
            moved = {**pr, "head": "d" * 40}
            stale = updater.worker_handoff({"prs": [moved], "reviewWatchHandoff": [record]}, [invitation])
            self.assertEqual(stale["reviewFollowups"], [])
            self.assertEqual(stale["nextWork"], invitation)
            pr["status"] = "closed"
            self.assertEqual(work()["reviewFollowups"], [])
            pr["status"] = "open"
            self.assertIsNone(updater.posted_review(partial, {}, pr))  # Registration removed.

    def test_investigation_tracks_external_review_without_a_delivery_row(self) -> None:
        self.registry["investigations"] = [{"id": "investigation:external-reviews", "reviewWatch": {
            "repo": "google/gvisor", "numbers": [500], "owner": "Netstack", "reviewers": ["tamird"],
        }}]
        self.raw[500] = raw_pr(500, author="outside-author")
        current = self.collect()
        self.assertNotIn(500, [pr["number"] for pr in current["prs"]])
        pr, = current["reviewPRs"]
        self.assertEqual(pr["number"], 500)
        with mock.patch.object(updater, "REGISTRY", self.registry):
            self.assertEqual([(event["number"], event["owner"]) for event in
                              updater.review_watch_report([pr], self.previous)], [(500, "Netstack")])
            self.assertEqual(updater.review_watch_report([pr], current), [])

    def test_directed_external_feedback_survives_refresh_until_inspected(self) -> None:
        watch = {"repo": "google/gvisor", "numbers": [500], "owner": "Netstack",
                 "reviewers": ["tamird"], "since": OLD}
        self.registry["investigations"] = [{"id": "investigation:external-reviews", "reviewWatch": watch}]
        self.raw[500] = raw_pr(500, author="contributor")
        pr, = self.collect()["reviewPRs"]
        def message(name, author, body, kind="comment"):
            return {"id": name, "url": pr["url"] + "#" + name, "kind": kind, "body": body,
                    "author": {"login": author, "__typename": "User"}, "createdAt": LATER,
                    "updatedAt": LATER}
        request = {**message("review", "maintainer", "@tamird, can you confirm?", "review"),
                   "commit": {"oid": pr["head"]}, "state": "COMMENTED"}
        author_request = message("squash", "maintainer", "Could you squash your commits?")
        root = {**message("root", "tamird", "What happens on TCP reconnect?", "inline"),
                "threadId": "thread", "createdAt": OLD}
        reply = {**message("reply", "contributor", "I added a socket test.", "inline"), "threadId": "thread"}
        pr["feedback"] = {"complete": True, "items": [author_request, request, root, reply]}
        with mock.patch.object(updater, "REGISTRY", self.registry):
            first = updater.review_watch_handoff([pr], {})
            by_id = {item["id"]: item for item in first}
            self.assertEqual(set(by_id), {"reply", "review"})
            self.assertEqual(by_id["reply"]["rootId"], "root")
            self.assertEqual(by_id["review"]["reviewHead"], pr["head"])
            prior = {"reviewWatchHandoff": first}
            self.assertEqual(updater.review_watch_handoff([pr], prior), first)
            watch["inspected"] = [{"id": request["id"], "url": request["url"], "head": pr["head"],
                                   "updatedAt": LATER, "evidence": pr["url"] + "#response"}]
            self.assertEqual([entry["id"] for entry in updater.review_watch_handoff([pr], prior)], ["reply"])
            partial = {**pr, "feedback": {"complete": False, "items": [request]}}
            missing, = updater.review_watch_handoff([partial], prior)
            self.assertEqual(missing["id"], "reply")
            self.assertFalse(missing["feedbackComplete"])
            watch["inspected"].append({"id": reply["id"], "url": reply["url"], "head": pr["head"],
                                       "updatedAt": LATER, "evidence": reply["url"]})
            self.assertEqual(updater.review_watch_handoff([pr], prior), [])
            inspected = {"reviewPRs": [copy.deepcopy(pr)], "reviewWatchHandoff": []}
            changed_head = {**pr, "head": "f" * 40}
            self.assertEqual(updater.review_watch_handoff([changed_head], inspected), [])
            after_push = {"reviewPRs": [changed_head], "reviewWatchHandoff": []}
            with mock.patch.dict(reply, updatedAt="2026-12-01T00:00:00Z"):
                reopened, = updater.review_watch_handoff([changed_head], after_push)
                self.assertEqual((reopened["id"], reopened["firstObservedHead"]), (reply["id"], pr["head"]))
            request["updatedAt"] = "2026-12-01T00:00:00Z"
            root_response = {**root, "id": "response", "createdAt": "2026-12-01T00:00:00Z"}
            pr["feedback"]["items"].append(root_response)
            self.assertEqual([entry["id"] for entry in updater.review_watch_handoff([pr], prior)], ["review"])

    def test_retention_reopening_closure_and_active_imports(self) -> None:
        current = self.collect()
        self.assertEqual(next(pr for pr in current["prs"] if pr["number"] == 4)["mergeCommit"], "e" * 40)
        self.assertEqual(self.inventory_pages, 2)
        self.assertEqual(set(self.requested), {2, 3, 4, 5, 6, 101, 103, 105})
        self.assertEqual(len(self.requested), 8)
        self.assertLess(updater.requests, 10)
        prs = {pr["number"]: pr for pr in current["prs"]}
        self.assertEqual(set(prs), {1, 2, 3, 4, 5, 6, *range(200, 300)})
        self.assertEqual(prs[1]["checkedAt"], OLD)
        self.assertEqual(prs[200], self.previous["prs"][4])
        checked_at = prs[2]["checkedAt"]
        self.assertGreater(datetime.fromisoformat(checked_at), datetime.fromisoformat(OLD))
        self.assertLessEqual(datetime.fromisoformat(checked_at), datetime.fromisoformat(current["checkedAt"]))
        self.assertEqual((prs[2]["status"], prs[2]["head"]), ("open", f"{202:040x}"))
        self.assertEqual(prs[4]["status"], "merged")
        self.assertEqual(prs[4]["checkedAt"], checked_at)
        imports = {item["number"]: item for pr in prs.values() for item in pr["imports"]}
        self.assertEqual(imports[101]["checkedAt"], checked_at)
        self.assertEqual(imports[102], self.previous["prs"][0]["imports"][1])
        self.assertEqual((imports[103]["status"], imports[103]["head"]), ("open", f"{113:040x}"))
        self.assertEqual(imports[103]["checkedAt"], checked_at)
        self.assertEqual(imports[104]["checkedAt"], OLD)
        self.assertTrue(imports[105]["matchesSourceHead"])
        self.assertEqual(current["workStates"]["pr:1"]["merged"]["observedAt"], OLD)
        self.assertEqual(current["limits"]["retainedSources"], 101)
        self.assertEqual(current["limits"]["retainedImports"], 2)

    def test_native_policy_derivation_preserves_observations_and_import_history(self) -> None:
        self.registry["meta"]["repositories"] = {"google/gvisor": "none"}
        with mock.patch.multiple(updater, ROOT=self.root, REGISTRY=self.registry), \
                mock.patch.object(updater, "graphql", side_effect=AssertionError("Unexpected API call")), \
                mock.patch.object(updater.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")):
            updater.derive_snapshot()
        current = json.loads(self.path.read_text())
        self.assertEqual(current["checkedAt"], self.previous["checkedAt"])
        self.assertEqual(current["repositories"], {"google/gvisor": "none"})
        for before, after in zip(self.previous["prs"], current["prs"], strict=True):
            self.assertEqual(after["importPolicy"], "none")
            self.assertEqual((after["publicImportDisposition"]["state"], after["publicImportDisposition"]["action"]),
                             ("not-applicable", None))
            self.assertEqual({k: v for k, v in after.items() if k not in {"importPolicy", "publicImportDisposition"}},
                             {k: v for k, v in before.items() if k not in {"importPolicy", "publicImportDisposition"}})

    def test_native_merge_retains_known_exports_without_discovering_new_ones(self) -> None:
        self.registry["meta"]["repositories"] = {"google/gvisor": "none"}
        self.raw[103]["body"] = "The historical export now uses native review."
        current = self.collect()
        source = next(pr for pr in current["prs"] if pr["number"] == 3)
        self.assertEqual(source["importPolicy"], "none")
        self.assertEqual([item["number"] for item in source["imports"]], [103, 104])
        self.assertEqual(source["imports"][0]["head"], f"{113:040x}")
        self.assertIn(103, self.requested)
        self.assertNotIn(105, self.requested)
        self.assertIsNone(updater.terminal_import_handoff(source, source, {}))
        self.assertEqual((source["publicImportDisposition"]["state"], source["publicImportDisposition"]["action"]),
                         ("not-applicable", None))

    def test_known_export_merges_after_source_closes(self) -> None:
        export = linked(imported(101, 1), 1)
        export["matchesSourceHead"] = False
        self.previous["prs"][0] = retained(raw_pr(1, "CLOSED", head=201), [export])
        self.path.write_text(json.dumps(self.previous))
        self.raw[101] = imported(101, 1, "MERGED")
        self.raw[101].update(mergedAt=LATER, closedAt=LATER, updatedAt=LATER)
        self.open_rows = [row for row in self.open_rows if row["number"] != 101]
        with mock.patch("builtins.print") as log:
            current = self.collect()
        self.assertNotIn(1, self.requested)
        self.assertIn(101, self.requested)
        source = next(pr for pr in current["prs"] if pr["number"] == 1)
        row = source["terminalImportHandoff"]
        self.assertEqual((row["action"], row["sourceHead"], row["imports"][0]["sourceHead"]),
                         ("inspect-terminal-import", f"{201:040x}", f"{1:040x}"))
        self.assertEqual(row["imports"][0]["mergedAt"], LATER)
        self.assertIn(mock.call(json.dumps({"publicImportHandoff": row})), log.call_args_list)
        self.requested.clear()
        repeated = self.collect()
        self.assertNotIn(101, self.requested)
        self.assertEqual(next(pr for pr in repeated["prs"] if pr["number"] == 1)["terminalImportHandoff"], row)

    def test_required_repositories_and_issues_get_budget_before_unknown_rechecks(self) -> None:
        second_repo = "other/project"
        self.registry["meta"].update(repositories={"google/gvisor": "copybara", second_repo: "none"},
                                     registeredOnlyRepositories=[second_repo])
        self.registry["nodes"].extend([
            {"id": "other:17", "type": "pr", "repo": second_repo, "number": 17},
            {"id": "issue:19", "type": "issue", "repo": second_repo, "number": 19},
        ])
        self.raw[3]["mergeable"] = "UNKNOWN"
        self.raw[17] = raw_pr(17)
        self.raw[17]["repository"]["nameWithOwner"] = second_repo
        self.raw[17]["url"] = f"https://github.com/{second_repo}/pull/17"
        regular_query = self.graphql

        def query(text: str, variables: dict | None = None, *, missing_issue_aliases: set[str] | None = None) -> dict:
            if missing_issue_aliases is not None:
                updater.requests += 1
                self.assertEqual(missing_issue_aliases, {"i0"})
                return {"i0": {"visibility": "PUBLIC", "issue": {"url": f"https://github.com/{second_repo}/issues/19", "state": "OPEN",
                                         "stateReason": None, "closedAt": None, "updatedAt": LATER,
                                         "comments": {"nodes": [], "pageInfo": {"hasNextPage": False}}}}}
            return regular_query(text, variables)

        # Two inventory pages, two PR detail queries, the second repository,
        # and its issue use all six requests. There is no optional read left.
        with mock.patch.object(self, "graphql", side_effect=query), mock.patch.object(updater, "REQUEST_LIMIT", 7):
            snapshot = self.collect()
        self.assertEqual(snapshot["limits"]["requests"], 7)
        self.assertEqual(snapshot["issues"]["issue:19"]["githubState"], "open")
        prs = {pr["number"]: pr for pr in snapshot["prs"]}
        self.assertEqual(prs[17]["repo"], second_repo)
        self.assertEqual(prs[3]["mergeable"], "UNKNOWN")
        self.assertEqual(snapshot["limits"]["repositories"]["google/gvisor"]["mergeabilityRecheck"],
                         {"status": "budget-exhausted", "numbers": [3]})

    def test_required_failure_or_footer_race_preserves_snapshot(self) -> None:
        for failure in ("inventory", "required", "footer"):
            with self.subTest(failure=failure):
                self.failure = failure
                with self.assertRaises(RuntimeError):
                    self.collect()
                self.assertEqual(self.path.read_bytes(), self.original_bytes)
                self.assertFalse((self.root / ".github-status.json.tmp").exists())

    def test_large_check_inventory_keeps_following_feedback_in_cli_logs(self) -> None:
        # A retained workflow emitted a 136 KiB aggregate line. gh run view's
        # default bufio.Scanner then omitted that line and the feedback tail.
        observation = {"repo": "google/gvisor", "source": 15931, "number": 15931,
                       "sourceHead": "5c36118d69d861a79bd6f97df9b77e0a64d44ddf",
                       "failedChecks": [{"name": "feedback/copybara", "state": "FAILURE",
                                         "description": "Internal check diagnostic " * 20}]}
        blocker = {**observation, "url": "https://github.com/google/gvisor/pull/15931", "scope": "source",
                   "head": observation["sourceHead"], "branchHead": None, "base": "f" * 40,
                   "mergeable": "CONFLICTING", "checkedAt": OLD, "mergeabilityCheckedAt": OLD,
                   "sourceBranchMismatch": False, "followup": {"owner": "root"}}
        report = {"checkFailures": [observation] * 100, "changedChecks": [], "mergeabilityIssues": [blocker]}
        self.assertGreater(len(json.dumps(report).encode()), 64 * 1024)
        comment = {"id": "inline-new", "url": "https://github.com/google/gvisor/pull/3#discussion_r1",
                   "body": "The sysctl write can return EACCES.", "createdAt": LATER, "updatedAt": LATER,
                   "author": {"login": "reviewer", "__typename": "User"}}
        self.raw[3]["reviewThreads"].update(totalCount=1, nodes=[
            {"id": "thread-new", "isResolved": False, "isOutdated": False, "path": "setup.cc", "line": 1,
             "comments": {"nodes": [comment], "pageInfo": {"hasPreviousPage": False}}}])
        with mock.patch.object(updater, "check_report", return_value=report), mock.patch("builtins.print") as output:
            current = self.collect()
        lines = [call.args[0] for call in output.call_args_list]
        self.assertLess(max(len(line.encode()) for line in lines), 64 * 1024)
        events = [json.loads(line) for line in lines if line.startswith("{")]
        self.assertEqual([item for event in events for item in event.get("checkFailures", [])],
                         report["checkFailures"])
        self.assertEqual(current["checkFailures"], report["checkFailures"])
        self.assertIn({"changedChecks": []}, events)
        feedback = [item for event in events for item in event.get("feedback", [])]
        self.assertEqual([item["id"] for item in feedback], [comment["id"]])
        self.assertEqual(next(pr for pr in current["prs"] if pr["number"] == 3)["threads"]["unresolved"], 1)
        handoff = [event for event in events if "reviewerHandoff" in event]
        self.assertEqual(handoff[0]["reviewerHandoff"][0]["id"], comment["id"])
        self.assertLess(events.index(handoff[0]), next(i for i, event in enumerate(events) if "checkFailures" in event))
        self.assertEqual(current["reviewerHandoff"], handoff[0]["reviewerHandoff"])
        blockers = [event for event in events if "mergeabilityHandoff" in event]
        self.assertEqual(current["mergeabilityHandoff"], blockers[0]["mergeabilityHandoff"])
        self.assertLess(events.index(handoff[0]), events.index(blockers[0]))
        self.assertLess(events.index(blockers[0]), next(i for i, event in enumerate(events) if "checkFailures" in event))

    def test_later_repository_failure_retains_provisional_human_handoff_only(self) -> None:
        self.registry["meta"]["repositories"] = {
            "google/gvisor": "copybara", "buildbuddy-io/buildbuddy": "none"}
        self.registry["nodes"].append({"id": "pr:3", "type": "pr", "repo": "google/gvisor",
                                       "number": 3, "followup": {"owner": "root"}})
        comment = {"id": "reviewer-question", "url": self.raw[3]["url"] + "#issuecomment-1",
                   "body": "Does this preserve the original error?", "createdAt": LATER, "updatedAt": LATER,
                   "author": {"login": "reviewer", "__typename": "User"}}
        self.raw[3]["comments"]["nodes"] = [comment]
        collect_repository = updater.collect_repository

        def fail_later(repo: str, policy: str, previous: dict, registered: dict | None = None) -> tuple:
            if repo == "buildbuddy-io/buildbuddy":
                raise RuntimeError("Open PR inventory changed during retrieval")
            return collect_repository(repo, policy, previous, registered)

        with mock.patch.object(updater, "collect_repository", side_effect=fail_later), \
                mock.patch("builtins.print") as output, \
                self.assertRaisesRegex(RuntimeError, "inventory changed"):
            self.collect()
        events = [json.loads(call.args[0]) for call in output.call_args_list if call.args[0].startswith("{")]
        provisional, = [event for event in events if "reviewerHandoffProvisional" in event]
        record, = provisional["reviewerHandoffProvisional"]
        self.assertEqual((record["id"], record["head"], record["owner"], record["requiresLiveRecheck"]),
                         (comment["id"], self.raw[3]["headRefOid"], "Agent", True))
        self.assertTrue(record["needsTriage"])
        self.assertTrue(next(call.kwargs["flush"] for call in output.call_args_list
                             if "reviewerHandoffProvisional" in call.args[0]))
        self.assertFalse(any("reviewerHandoff" in event for event in events))
        self.assertEqual(self.path.read_bytes(), self.original_bytes)
        self.assertFalse((self.root / ".github-status.json.tmp").exists())

    def test_explicit_rebase_request_on_mergeable_owned_source_expires_after_push(self) -> None:
        raw = raw_pr(16590)
        comment = {"id": "etienne-request", "author": {"login": "EtiennePerot", "__typename": "User"},
                   "body": "Can you rebase?", "createdAt": "2026-11-10T03:54:04Z",
                   "updatedAt": "2026-11-10T03:54:04Z", "url": raw["url"] + "#issuecomment-6758509238"}
        raw["comments"]["nodes"].append(comment)
        pr = retained(raw)
        self.assertEqual(pr["mergeable"], "MERGEABLE")
        self.assertEqual(pr["rebaseRequest"], {"id": comment["id"], "head": pr["head"], "updatedAt": comment["updatedAt"]})
        rows = updater.reviewer_handoff([pr], {})
        self.assertEqual([(r["owner"], r["awaitingAuthor"], r["url"]) for r in rows], [("Agent", True, comment["url"])])
        self.assertEqual(updater.import_author_block(pr, {}, "tamird"), "rebase-request-not-yet-followed-by-source-update")

        previous = {"prs": [pr], "reviewerHandoff": rows}
        new = raw_pr(16590, head=16591)
        new["comments"]["nodes"].append(comment)
        new["headHistory"]["nodes"] = [{"createdAt": "2026-11-10T11:25:00Z", "afterCommit": {"oid": new["headRefOid"]}}]
        pushed = retained(new)
        self.assertNotIn("rebaseRequest", pushed)
        self.assertEqual(updater.reviewer_handoff([pushed], previous), [])
        self.assertIsNone(updater.import_author_block(pushed, {}, "tamird"))

        new["headHistory"]["nodes"] = []
        first = updater.normalize(new, pr)
        for observed in (first, updater.normalize(new, first)):
            self.assertEqual(observed["rebaseRequest"]["head"], pr["head"])
            self.assertIsNone(updater.current_rebase_request(observed, "tamird"))
        raw["author"]["login"] = "other-author"
        other = retained(raw)
        self.assertNotIn("rebaseRequest", other)
        self.assertEqual(updater.reviewer_handoff([other], {}), [])

        # A push can update old review metadata. Only a later approval by the
        # requester for this exact source retires the request.
        raw = raw_pr(17492)
        requested = {"__typename": "User", "login": "another-reviewer"}
        raw["reviewRequests"]["nodes"] = [{"requestedReviewer": requested}]
        pushed_at = "2026-11-21T09:28:42Z"
        raw["headHistory"]["nodes"] = [{"createdAt": pushed_at, "afterCommit": {"oid": raw["headRefOid"]}}]
        request = {"id": "old-request", "url": raw["url"] + "#review-1", "body": "Needs rebase",
                   "author": {"login": "EtiennePerot", "__typename": "User"}, "state": "APPROVED",
                   "submittedAt": "2026-11-21T09:04:42Z", "updatedAt": pushed_at,
                   "commit": {"oid": raw["headRefOid"]}}
        raw["reviews"]["nodes"] = [request]
        current = retained(raw)
        self.assertEqual(updater.current_rebase_request(current, "tamird")["id"], request["id"])
        approved = {**request, "id": "new-approval", "body": "", "submittedAt": "2026-11-21T09:30:17Z",
                    "updatedAt": "2026-11-21T09:30:17Z"}
        for changed in ({"author": {"login": "another-reviewer", "__typename": "User"}},
                        {"commit": {"oid": "f" * 40}}, {"submittedAt": "2026-11-21T09:00:00Z"}):
            with self.subTest(approval=changed):
                current["feedback"]["items"] = [{"kind": "review", **request}, {"kind": "review", **approved, **changed}]
                self.assertEqual(updater.current_rebase_request(current, "tamird")["id"], request["id"])
        raw["reviews"]["nodes"].append(approved)
        current = retained(raw)
        self.assertIsNone(updater.current_rebase_request(current, "tamird"))
        self.assertEqual(current["reviewRequests"], [requested])
        current["mergeable"] = "CONFLICTING"
        conflict, = updater.mergeability_handoff(updater.check_report([current], {}), {})
        self.assertEqual(conflict["mergeable"], "CONFLICTING")
        edited = {"kind": "review", **request, "body": "Please rebase onto master.", "updatedAt": "2026-11-21T09:31:00Z"}
        current["feedback"]["items"] = [edited, {"kind": "review", **approved}]
        self.assertEqual(updater.current_rebase_request(current, "tamird")["id"], request["id"])
        renewed = {**edited, "id": "renewed-request", "submittedAt": edited["updatedAt"]}
        current["feedback"]["items"] = [{"kind": "review", **request}, {"kind": "review", **approved}, renewed]
        self.assertEqual(updater.current_rebase_request(current, "tamird")["id"], renewed["id"])

    def test_published_branch_feedback_uses_its_unique_exact_owner(self) -> None:
        source = retained(raw_pr(16869))
        finding = {"id": "finding", "kind": "inline", "threadId": "thread", "isResolved": False,
                   "body": "Please preserve the write error.", "createdAt": OLD, "updatedAt": OLD,
                   "url": source["url"] + "#discussion_r1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        source["feedback"]["items"] = [finding]
        branch = {"type": "branch", "repo": source["headRepo"], "ref": source["ref"],
                  "head": source["head"], "followup": {"owner": "root", "sourceHead": source["head"],
                  "observedAt": OLD, "evidence": [finding["url"]]}}
        registry = {"nodes": [branch]}

        def assignment() -> tuple[str, bool]:
            row, = updater.reviewer_handoff([source], {})
            return row["owner"], row["claimed"]

        with mock.patch.object(updater, "REGISTRY", registry):
            self.assertEqual(assignment(), ("root", True))
            alias = finding["url"].replace("google/gvisor", "gvisor/gvisor")
            with mock.patch.dict(branch["followup"], evidence=[alias]):
                self.assertEqual(assignment(), ("root", True))
            for unrelated in (alias.replace("discussion_r1", "discussion_r2"),
                              alias.replace("gvisor/gvisor", "other/gvisor")):
                with self.subTest(evidence=unrelated), mock.patch.dict(branch["followup"], evidence=[unrelated]):
                    self.assertEqual(assignment(), ("Agent", False))
            for field, other in (("repo", "other/gvisor"), ("ref", "another-branch"), ("head", "b" * 40),
                                 ("repo", None), ("ref", None), ("head", None)):
                with self.subTest(identity=field, value=other), mock.patch.dict(branch, {field: other}):
                    self.assertEqual(assignment(), ("Agent", False))
            registry["nodes"].append(copy.deepcopy(branch))
            self.assertEqual(assignment(), ("Agent", False))
            registry["nodes"].pop()
            direct = {"type": "pr", "repo": "google/gvisor", "number": source["number"],
                      "followup": {**branch["followup"], "owner": "pr-owner"}}
            registry["nodes"].append(direct)
            self.assertEqual(assignment(), ("pr-owner", True))

    def test_retained_branch_feedback_revalidates_current_claim(self) -> None:
        source = retained(raw_pr(16869))
        finding = {"id": "finding", "kind": "inline", "threadId": "thread", "isResolved": False,
                   "body": "Please preserve the write error.", "createdAt": OLD, "updatedAt": OLD,
                   "url": source["url"] + "#discussion_r1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        source["feedback"]["items"] = [finding]
        followup = {"owner": "root", "sourceHead": source["head"], "observedAt": OLD,
                    "evidence": [finding["url"]]}
        branch = {"type": "branch", "repo": source["headRepo"], "ref": source["ref"],
                  "head": source["head"], "followup": followup}
        registry = {"nodes": [branch]}
        with mock.patch.object(updater, "REGISTRY", registry):
            first = updater.reviewer_handoff([source], {})
            self.assertTrue(first[0]["claimed"])
            previous = {"prs": [copy.deepcopy(source)], "reviewerHandoff": first}
            partial = copy.deepcopy(source)
            partial["feedback"].update(complete=False, items=[])

            def assignment() -> tuple[str, bool]:
                row, = updater.reviewer_handoff([partial], previous)
                return row["owner"], row["claimed"]

            self.assertEqual(assignment(), ("root", True))
            registry["nodes"].append(copy.deepcopy(branch))
            self.assertEqual(assignment(), ("Agent", False))
            rows = updater.reviewer_handoff([partial], previous)
            work = updater.worker_handoff({"prs": [partial], "reviewerHandoff": rows}, [])
            self.assertEqual(work["nextWork"]["id"], finding["id"])
            registry["nodes"].pop()
            direct = {"type": "pr", "repo": "google/gvisor", "number": source["number"],
                      "followup": {**followup, "owner": "pr-owner"}}
            registry["nodes"].append(direct)
            self.assertEqual(assignment(), ("pr-owner", True))
            direct["followup"] = {"owner": "root"}
            self.assertEqual(assignment(), ("Agent", False))
            registry["nodes"].pop()
            with mock.patch.dict(followup, evidence=[]):
                self.assertEqual(assignment(), ("Agent", False))
            with mock.patch.dict(followup, {}, clear=True):
                unclaimed = updater.reviewer_handoff([source], {})
                overdue = updater.reviewer_handoff([source], {
                    "prs": [copy.deepcopy(source)], "reviewerHandoff": unclaimed})
                self.assertTrue(overdue[0]["overdue"])
                row, = updater.reviewer_handoff([partial], {
                    "prs": [copy.deepcopy(source)], "reviewerHandoff": overdue})
                self.assertEqual((row["owner"], row["claimed"], row["overdue"]), ("Agent", False, True))

    def test_retained_manual_claim_keeps_its_head_binding_and_known_date(self) -> None:
        source = retained(raw_pr(16869))
        message = {"id": "note", "kind": "comment", "body": "Please update the test.",
                   "createdAt": OLD, "updatedAt": OLD, "url": source["url"] + "#issuecomment-1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        source["feedback"]["items"] = [message]
        assignment = {"head": source["head"], "commentId": message["id"], "url": message["url"]}
        node = {"type": "pr", "repo": "google/gvisor", "number": source["number"],
                "followup": {"owner": "root", "actionableComment": assignment}}
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            previous = {"prs": [copy.deepcopy(source)], "reviewerHandoff": updater.reviewer_handoff([source], {})}
            self.assertTrue(previous["reviewerHandoff"][0]["claimed"])
            partial = copy.deepcopy(source)
            partial["feedback"].update(complete=False, items=[])
            for _ in range(2):
                rows = updater.reviewer_handoff([partial], previous)
                self.assertEqual((rows[0]["owner"], rows[0]["claimed"]), ("root", True))
                previous = {"prs": [copy.deepcopy(partial)], "reviewerHandoff": rows}
            assignment["head"] = "b" * 40
            row, = updater.reviewer_handoff([partial], previous)
            self.assertEqual((row["owner"], row["claimed"]), ("Agent", False))

    def test_reviewer_handoff_tracks_latest_reply_and_top_level_events(self) -> None:
        pr = retained(raw_pr(5))
        pr.update(reviewDecision="APPROVED", approvedHead=pr["head"])
        finding = {"id": "finding", "kind": "inline", "threadId": "thread", "isResolved": False,
                   "isOutdated": False, "body": "[🤖] Recycled allocation is slower.", "createdAt": OLD,
                   "updatedAt": OLD, "authorAssociation": "CONTRIBUTOR", "url": pr["url"] + "#discussion_r1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        pr["feedback"]["items"] = [finding]
        pr["threads"] = {"complete": True, "total": 1, "unresolved": 1}
        self.registry["nodes"][0]["followup"] = {"owner": "root"}
        with mock.patch.object(updater, "REGISTRY", self.registry):
            first = updater.reviewer_handoff([pr], {})
            self.assertEqual((first[0]["owner"], first[0]["newOrChanged"], first[0]["awaitingAuthor"]),
                             ("Agent", True, True))
            previous = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": first}
            self.assertFalse(updater.reviewer_handoff([pr], previous)[0]["newOrChanged"])
            bot = {**finding, "id": "bot", "threadId": "bot-thread", "createdAt": LATER, "updatedAt": LATER,
                   "url": pr["url"] + "#discussion_r2", "author": {"login": "review-bot", "__typename": "Bot"}}
            bot_review = {**bot, "id": "bot-review", "kind": "review", "state": "COMMENTED"}
            pr["feedback"]["items"].extend((bot, bot_review))
            handoff = updater.reviewer_handoff([pr], previous)
            self.assertEqual([item["id"] for item in handoff if item["awaitingAuthor"]], ["finding"])
            self.assertEqual({item["id"] for item in handoff if item.get("needsTriage")}, {"bot", "bot-review"})
            recorded = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": handoff}
            self.assertEqual({item["id"] for item in updater.reviewer_handoff([pr], recorded)
                              if item.get("needsTriage")}, {"bot", "bot-review"})
            bot_reply = {**bot, "id": "bot-reply", "author": {"login": "tamird", "__typename": "User"}}
            pr["feedback"]["items"].append(bot_reply)
            self.assertEqual({item["id"] for item in updater.reviewer_handoff([pr], recorded)
                              if item.get("needsTriage")}, {"bot-review"})
            pr["feedback"]["items"] = [finding]
            binding = {field: pr.get(field) for field in (
                "reviewDecision", "approvedHead", "approvedAt", "headCommittedAt", "headIntroducedAt",
                "headHistoryComplete", "threads", "feedback")}
            binding["sourceHead"] = pr["head"]
            self.registry["nodes"][0]["followup"]["attentionDispositions"] = [
                {"reason": "author-feedback", "binding": copy.deepcopy(binding)}]
            disposition = self.registry["nodes"][0]["followup"]["attentionDispositions"][0]
            disposition["action"] = "batch-cleanup"
            handoff = updater.reviewer_handoff([pr], previous)
            self.assertEqual([item["id"] for item in handoff if item["awaitingAuthor"]], ["finding"])
            self.assertEqual(updater.worker_handoff({"prs": [pr], "reviewerHandoff": handoff}, [])["nextWork"]["id"], "finding")
            self.assertEqual(updater.reviewer_handoff([{**pr, "status": "merged"}], previous), [])
            del disposition["action"]
            self.assertEqual(updater.reviewer_handoff([pr], previous), [])
            with mock.patch.dict(finding, {"authorAssociation": "MEMBER"}):
                observed = copy.deepcopy(pr)
                self.assertEqual(updater.reviewer_handoff([pr], previous), [])
                self.assertEqual(pr, observed)
                for change in ({"body": "A revised finding."}, {"updatedAt": LATER},
                               {"author": {"login": "another-reviewer", "__typename": "User"}},
                               {"state": "CHANGES_REQUESTED"}):
                    with self.subTest(change=change), mock.patch.dict(finding, change):
                        self.assertTrue(updater.reviewer_handoff([pr], previous))
            reply = {**finding, "id": "reply", "createdAt": LATER, "updatedAt": LATER,
                     "body": "I am measuring the affected path.", "author": {"login": "tamird", "__typename": "User"}}
            pr["feedback"]["items"].append(reply)
            self.assertEqual(updater.reviewer_handoff([pr], previous), [])
            previous = {"prs": [copy.deepcopy(pr)]}
            followup = {**finding, "id": "followup", "createdAt": "2000-01-03T00:00:00+00:00",
                        "updatedAt": "2000-01-03T00:00:00+00:00", "body": "Please include cold pages."}
            pr["feedback"]["items"].append(followup)
            self.assertEqual([item["id"] for item in updater.reviewer_handoff([pr], previous)], ["followup"])
            followup["isResolved"] = True
            self.assertEqual(updater.reviewer_handoff([pr], previous), [])
            comment = {**followup, "id": "comment", "kind": "comment", "url": pr["url"] + "#issuecomment-1"}
            pr["feedback"]["items"].append(comment)
            self.assertEqual([item["id"] for item in updater.reviewer_handoff([pr], previous)], ["comment"])
            continued = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": updater.reviewer_handoff([pr], previous)}
            pending = updater.reviewer_handoff([pr], continued)
            self.assertEqual([item["id"] for item in pending], ["comment"])
            self.assertFalse(pending[0]["newOrChanged"])
            incomplete = copy.deepcopy(pr)
            incomplete["feedback"] = {"complete": False, "items": []}
            retained_handoff = updater.reviewer_handoff([incomplete], continued)
            self.assertEqual([item["id"] for item in retained_handoff], ["comment"])
            self.assertFalse(retained_handoff[0]["feedbackComplete"])
            self.registry["nodes"][0]["followup"]["actionableComment"] = {
                "head": pr["head"], "commentId": comment["id"], "url": comment["url"]}
            assigned = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": updater.reviewer_handoff([pr], continued)}
            self.assertTrue(assigned["reviewerHandoff"][0]["assigned"])
            del self.registry["nodes"][0]["followup"]["actionableComment"]
            self.assertEqual(updater.reviewer_handoff([pr], assigned), [])
            binding["feedback"] = copy.deepcopy(pr["feedback"])
            self.registry["nodes"][0]["followup"]["attentionDispositions"][0]["binding"] = copy.deepcopy(binding)
            self.assertEqual(updater.reviewer_handoff([pr], continued), [])
            pr["feedback"]["items"].append({**comment, "kind": "review", "state": "COMMENTED",
                                              "id": "top-review", "body": "Please also measure another case."})
            outstanding = updater.reviewer_handoff([pr], continued)
            resumed = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": outstanding}
            self.assertIn("top-review", [item["id"] for item in updater.reviewer_handoff([pr], resumed)])
            review = pr["feedback"]["items"][-1]
            review["url"] = pr["url"] + "#pullrequestreview-1"
            self.registry["nodes"][0]["followup"]["actionableComment"] = {
                "kind": "review", "head": pr["head"], "commentId": review["id"], "url": review["url"]}
            assigned = next(item for item in updater.reviewer_handoff([pr], resumed) if item["id"] == review["id"])
            self.assertTrue(assigned["assigned"] and assigned["awaitingAuthor"])
            review["state"] = "DISMISSED"
            self.assertNotIn("top-review", [item["id"] for item in updater.reviewer_handoff([pr], resumed)])
            del self.registry["nodes"][0]["followup"]["actionableComment"]
            pr["feedback"]["items"].pop()
            comment["author"] = {"login": "bot", "__typename": "Bot"}
            self.assertEqual(updater.reviewer_handoff([pr], previous), [])
            comment["author"] = finding["author"]
            pr["status"] = "merged"
            self.assertEqual(updater.reviewer_handoff([pr], previous), [])

    def test_worker_selects_unclaimed_feedback_before_new_review_requests(self) -> None:
        pr = retained(raw_pr(5))
        incoming = [{"number": 6, "url": "https://github.com/google/gvisor/pull/6"}]
        finding = {"id": "finding", "kind": "inline", "threadId": "thread", "isResolved": False,
                   "isOutdated": False, "body": "[🤖] This test fails after restore.", "createdAt": OLD,
                   "updatedAt": OLD, "url": pr["url"] + "#discussion_r1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        pr["feedback"]["items"] = [finding]
        source = self.registry["nodes"][0]
        source["followup"] = {"owner": "root", "sourceHead": pr["head"], "observedAt": LATER, "evidence": []}
        snap = {"prs": [pr]}
        with mock.patch.object(updater, "REGISTRY", self.registry):
            snap["reviewerHandoff"] = updater.reviewer_handoff([pr], {})
            work = updater.worker_handoff(snap, incoming)
            self.assertEqual((work["nextWork"]["id"], work["unclaimed"], work["overdue"]), ("finding", 1, 0))
            snap["reviewerHandoff"] = updater.reviewer_handoff([pr], snap)
            self.assertEqual(updater.worker_handoff(snap, incoming)["overdue"], 1)
            source["followup"]["evidence"] = [finding["url"]]
            snap["reviewerHandoff"] = updater.reviewer_handoff([pr], snap)
            work = updater.worker_handoff(snap, incoming)
            self.assertEqual(work["nextWork"], incoming[0])
            self.assertTrue(work["authorFeedback"][0]["claimed"])
            self.assertEqual(work["authorFeedback"][0]["owner"], "root")
            finding["updatedAt"] = "2000-01-03T00:00:00+00:00"
            snap["reviewerHandoff"] = updater.reviewer_handoff([pr], snap)
            self.assertEqual(updater.worker_handoff(snap, incoming)["unclaimed"], 1)
            pr["authorLogin"] = "another-author"
            self.assertEqual(updater.worker_handoff(snap, incoming)["authorFeedback"], [])

    def test_registered_supplier_feedback_reaches_worker_without_other_personal_prs(self) -> None:
        source = retained(raw_pr(5))
        supplier = "example/compiler"
        pr = {**source, "repo": supplier, "url": f"https://github.com/{supplier}/pull/5"}
        item = {"id": "question", "kind": "inline", "threadId": "thread", "isResolved": False,
                "isOutdated": False, "body": "How is this input used?", "createdAt": OLD, "updatedAt": OLD,
                "url": pr["url"] + "#discussion_r1", "author": {"login": "reviewer", "__typename": "User"}}
        pr["feedback"] = {"complete": True, "items": [item]}
        node = {"id": f"pr:{supplier}:5", "type": "pr", "number": 5, "repo": supplier}
        with mock.patch.object(updater, "REGISTRY", self.registry):
            snap = {"prs": [source, pr], "reviewerHandoff": updater.reviewer_handoff([pr], {})}
            self.assertIsNone(updater.worker_handoff(snap, [])["nextWork"])
            self.registry["nodes"].append(node)
            work = updater.worker_handoff(snap, [])
            self.assertEqual((work["nextWork"]["repo"], work["unclaimed"]), (supplier, 1))
            pr["head"] = "f" * 40
            self.assertIsNone(updater.worker_handoff(snap, [])["nextWork"])
            pr["head"] = source["head"]
            pr["feedback"]["items"].append({**item, "id": "answer", "createdAt": LATER, "updatedAt": LATER,
                                            "author": {"login": "tamird", "__typename": "User"}})
            snap["reviewerHandoff"] = updater.reviewer_handoff([pr], snap)
            self.assertIsNone(updater.worker_handoff(snap, [])["nextWork"])

    def test_closing_supplier_comment_stays_in_triage_until_read(self) -> None:
        repo = "example/compiler"
        pr = {**retained(raw_pr(5)), "repo": repo, "status": "closed"}
        comment = {"id": "closing-comment", "kind": "comment", "body": "Please open an issue for this use case.",
                   "createdAt": LATER, "updatedAt": LATER, "url": f"https://github.com/{repo}/pull/5#issuecomment-1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        node = {"id": f"pr:{repo}:5", "type": "pr", "number": 5, "repo": repo}
        before = {"prs": [{**copy.deepcopy(pr), "status": "open"}], "checkedAt": OLD}
        pr["feedback"]["items"] = [comment]

        def refresh(previous: dict) -> dict:
            return {"prs": [copy.deepcopy(pr)], "reviewerHandoff": updater.reviewer_handoff([pr], previous)}

        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            bot = {**comment, "id": "bot-review", "kind": "review", "state": "COMMENTED",
                   "author": {"login": "review-bot", "__typename": "Bot"}}
            open_pr = {**pr, "status": "open", "feedback": {"complete": True, "items": [bot]}}
            before["reviewerHandoff"] = updater.reviewer_handoff([open_pr], before)
            self.assertEqual([item["id"] for item in before["reviewerHandoff"]], ["bot-review"])
            partial = {**pr, "feedback": {"complete": False, "items": [comment]}}
            self.assertEqual([item["id"] for item in updater.reviewer_handoff([partial], before)], [comment["id"]])
            for prior in (before, refresh(before)):
                work = updater.worker_handoff(refresh(prior), [])
                self.assertEqual((work["nextWork"]["id"], work["unclaimed"]), (comment["id"], 1))
            node["followup"] = {"owner": "Agent", "sourceHead": pr["head"], "observedAt": LATER,
                                "evidence": [comment["url"]]}
            self.assertIsNone(updater.worker_handoff(refresh(before), [])["nextWork"])
        with mock.patch.object(updater, "REGISTRY", {"nodes": []}):
            self.assertIsNone(updater.worker_handoff(refresh(before), [])["nextWork"])

    def test_top_level_lint_report_reaches_the_worker_without_assigning_a_reply(self) -> None:
        pr = retained(raw_pr(15106))
        old = {"prs": [copy.deepcopy(pr)], "checkedAt": OLD}
        message = {"id": "IC_kwDOB9IlXs8AAAABlZythA", "kind": "comment", "createdAt": LATER, "updatedAt": LATER,
                   "body": "Genearlly approve, other than it is currently failing the linter and first pass CI.",
                   "url": pr["url"] + "#issuecomment-6805040516",
                   "author": {"login": "zkoopmans", "__typename": "User"}}
        pr["feedback"]["items"] = [message]
        node = {"id": "pr:15106", "type": "pr", "repo": updater.REPO, "number": pr["number"],
                "followup": {"owner": "Upstream review", "sourceHead": pr["head"], "observedAt": OLD}}
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            def advance(previous: dict) -> dict:
                return {"prs": [copy.deepcopy(pr)], "reviewerHandoff": updater.reviewer_handoff([pr], previous)}

            bot = {**message, "id": "bot-review", "kind": "review", "state": "COMMENTED", "updatedAt": OLD,
                   "author": {"login": "review-bot", "__typename": "Bot"}}
            pr["feedback"]["items"].append(bot)
            bot_and_human = advance(old)
            self.assertEqual({item["id"] for item in bot_and_human["reviewerHandoff"] if item.get("needsTriage")},
                             {message["id"], "bot-review"})
            row = updater.worker_handoff(bot_and_human, [])["nextWork"]
            self.assertEqual((row["id"], row["owner"], row["needsTriage"], row["awaitingAuthor"]),
                             (message["id"], "Agent", True, False))
            pr["feedback"]["items"].pop()
            first = advance(old)
            del first["reviewerHandoff"][0]["needsTriage"]  # A published snapshot from before this change.
            self.assertEqual(updater.worker_handoff(advance(first), [])["nextWork"]["id"], message["id"])
            pr["feedback"]["items"].append({**message, "id": "unrelated", "body": "Other changes landed.",
                                           "author": {"login": "tamird", "__typename": "User"}})
            continued = advance(first)
            self.assertEqual(updater.worker_handoff(continued, [])["nextWork"]["id"], message["id"])
            node["followup"].update(observedAt=LATER, evidence=[message["url"]])
            claimed = advance(continued)
            self.assertIsNone(updater.worker_handoff(claimed, [])["nextWork"])
            self.assertIsNone(updater.worker_handoff(advance(claimed), [])["nextWork"])
            message["updatedAt"] = "2000-01-03T00:00:00+00:00"
            self.assertEqual(updater.worker_handoff(advance(claimed), [])["nextWork"]["id"], message["id"])
            node["settledReviews"] = [{"kind": "reply", "url": message["url"], "at": message["updatedAt"],
                                       "postedURL": pr["url"] + "#issuecomment-2"}]
            self.assertIsNone(updater.worker_handoff(advance(claimed), [])["nextWork"])
            reply = node["settledReviews"][0]
            del reply["postedURL"]
            for outcome in ("posted", "answered-separately"):
                reply["outcome"] = outcome
                self.assertIsNone(updater.worker_handoff(advance(claimed), [])["nextWork"])
            reply["outcome"] = "approved"
            self.assertEqual(updater.worker_handoff(advance(claimed), [])["nextWork"]["id"], message["id"])
            del node["settledReviews"]
            edited = advance(claimed)
            pr["head"] = "a" * 40
            moved = advance(edited)
            row = updater.worker_handoff(moved, [])["nextWork"]
            self.assertEqual((row["head"], row["id"], row["awaitingAuthor"]), (pr["head"], message["id"], False))
            pr["status"] = "merged"
            self.assertIsNone(updater.worker_handoff(advance(moved), [])["nextWork"])

    def test_unread_feedback_on_earlier_open_export_stays_out_of_worker_handoff(self) -> None:
        source, export = retained(raw_pr(15368)), retained(raw_pr(17430))
        source["imports"] = [export]
        export.update(matchesSourceHead=True, sourceHead=source["head"])
        previous = {"prs": [copy.deepcopy(source)]}
        export["feedback"]["items"] = [{"id": "export-note", "kind": "comment", "body": "The export changed formatting.",
            "createdAt": LATER, "updatedAt": LATER, "url": export["url"] + "#issuecomment-1",
            "author": {"login": "reviewer", "__typename": "User"}}]
        rows = updater.reviewer_handoff([source], previous)
        snap = {"prs": [source], "reviewerHandoff": rows}
        self.assertTrue(updater.worker_handoff(snap, [])["nextWork"]["needsTriage"])
        source["head"] = "a" * 40
        export["matchesSourceHead"] = False
        self.assertIsNone(updater.worker_handoff(snap, [])["nextWork"])
        self.assertFalse(updater.reviewer_handoff([source], previous)[0]["needsTriage"])
        export["feedback"].update(complete=False, items=[])
        self.assertFalse(updater.reviewer_handoff([source], snap)[0]["needsTriage"])

    def test_feedback_receipts_and_generic_approvals_remain_quiet(self) -> None:
        for kind, body in [("comment", "[🤖] Invalidating approval due to rebase as a means to notify "
                             "@carzh to re-review. Current diff looks different from pre-rebase diff."),
                           ("review", "[🤖] Review agent has no findings.\n\n---\nAutomated review agent."),
                           ("review", "LGTM!")]:
            with self.subTest(body=body):
                self.assertFalse(updater.top_level_triage({"kind": kind, "body": body}, {}, True))

    def test_approval_with_generated_footer_only_settles_a_generic_body(self) -> None:
        footer = ("\n\n---\n[🤖] This review is part of an experimental auto-review process to help speed up "
                  "gVisor review velocity. It is a work in progress. Assisted-By: Gemini Carbon")
        for body, needs_triage in [
            ("LGTM." + footer, False),
            ("LGTM.\n\nPlease bound the caller's input.\n\nRecommend approval." + footer, True),
            ("LGTM." + footer + " Please fix the test.", True),
            ("LGTM.\n\n---\nA different review footer.", True),
        ]:
            with self.subTest(body=body):
                item = {"kind": "review", "state": "APPROVED", "body": body}
                self.assertEqual(updater.top_level_triage(item, {}, True), needs_triage)

    def test_reviewer_edit_releases_a_manually_claimed_comment(self) -> None:
        pr = retained(raw_pr(5))
        comment = {"id": "note", "kind": "comment", "createdAt": OLD, "updatedAt": OLD,
                   "body": "Please update the test.", "url": pr["url"] + "#issuecomment-1",
                   "author": {"login": "reviewer", "__typename": "User"}}
        pr["feedback"]["items"] = [comment]
        self.registry["nodes"][0]["followup"] = {"owner": "root", "observedAt": OLD,
            "actionableComment": {"head": pr["head"], "commentId": "note", "url": comment["url"]}}
        with mock.patch.object(updater, "REGISTRY", self.registry):
            self.assertTrue(updater.reviewer_handoff([pr], {})[0]["claimed"])
            comment["updatedAt"] = LATER
            self.assertFalse(updater.reviewer_handoff([pr], {})[0]["claimed"])

    def test_import_reviewer_handoff_routes_to_source_owner(self) -> None:
        source = retained(raw_pr(5))
        target = linked(imported(105, 5), 5)
        target["feedback"]["items"] = [{"id": "import-comment", "kind": "comment", "body": "Please fix the export.",
            "updatedAt": LATER, "url": target["url"] + "#issuecomment-1",
            "author": {"login": "reviewer", "__typename": "User"}}]
        source["imports"] = [target]
        self.registry["nodes"][0]["followup"] = {"owner": "root"}
        with mock.patch.object(updater, "REGISTRY", self.registry):
            record = updater.reviewer_handoff([source], {})[0]
            self.assertEqual((record["number"], record["sourceNumber"], record["owner"]), (105, 5, "root"))
            source["status"] = "merged"
            self.assertEqual(updater.reviewer_handoff([source], {}), [])

    def test_review_body_and_edited_inline_survive_an_answer_to_another_message(self) -> None:
        pr = retained(raw_pr(5))
        finding = {"id": "inline", "kind": "inline", "threadId": "t", "isResolved": False,
                   "body": "Fix inline Y.", "createdAt": OLD, "updatedAt": OLD,
                   "url": pr["url"] + "#discussion_r1", "pullRequestReview": {"id": "review"},
                   "author": {"login": "reviewer", "__typename": "User"}}
        review = {"id": "review", "kind": "review", "body": "Also fix X.", "state": "COMMENTED",
                  "updatedAt": OLD, "url": pr["url"] + "#pullrequestreview-1", "author": finding["author"]}
        pr["feedback"]["items"] = [finding, review]
        with mock.patch.object(updater, "REGISTRY", self.registry):
            previous = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": updater.reviewer_handoff([pr], {})}
            pr["feedback"]["items"].append({**finding, "id": "reply", "createdAt": LATER, "updatedAt": LATER,
                "body": "Fixed Y.", "author": {"login": "tamird", "__typename": "User"}})
            remaining = updater.reviewer_handoff([pr], previous)
            self.assertEqual([item["id"] for item in remaining], ["review"])
            previous = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": remaining}
            finding.update(body="Y also fails for cold pages.", updatedAt="2000-01-03T00:00:00+00:00")
            remaining = updater.reviewer_handoff([pr], previous)
            self.assertEqual({item["id"] for item in remaining}, {"review", "inline"})
            self.assertFalse(next(item for item in remaining if item["id"] == "inline")["awaitingAuthor"])
            previous = {"prs": [copy.deepcopy(pr)], "reviewerHandoff": remaining}
            self.assertEqual({item["id"] for item in updater.reviewer_handoff([pr], previous)}, {"review", "inline"})

    def test_same_number_keeps_repository_history_and_direct_review_policy(self) -> None:
        repo = "buildbuddy-io/buildbuddy"
        self.registry["meta"]["repositories"] = {"google/gvisor": "copybara", repo: "none"}
        self.registry["nodes"].append({"id": f"pr:{repo}:5", "type": "pr", "repo": repo, "number": 5})
        raw = raw_pr(5)
        raw.update(repository={"nameWithOwner": repo}, url=f"https://github.com/{repo}/pull/5",
                   headRepository={"nameWithOwner": "tamird/buildbuddy", "owner": {"login": "tamird"}})
        primary_graphql = self.graphql

        def graphql(query: str, variables: dict | None = None) -> dict:
            if (variables or {}).get("owner") == "buildbuddy-io":
                return {"repository": {"pullRequests": {"totalCount": 1,
                        "nodes": [{"number": 5, "author": {"login": "tamird"}}],
                        "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            if 'owner:"buildbuddy-io"' in query:
                self.assertIn("CROSS_REFERENCED_EVENT", query)
                return {"repository": {"p5": copy.deepcopy(raw)}}
            return primary_graphql(query, variables)

        with mock.patch.object(self, "graphql", side_effect=graphql):
            current = self.collect()
        records = {(pr["repo"], pr["number"]): pr for pr in current["prs"]}
        self.assertEqual(records[("google/gvisor", 5)]["status"], "closed")
        self.assertEqual((records[(repo, 5)]["status"], records[(repo, 5)]["importPolicy"]), ("open", "none"))
        self.assertEqual(records[(repo, 5)]["imports"], [])
        self.assertIn("closed", current["workStates"]["pr:5"])
        self.assertIn("maintainer-review", current["workStates"][f"pr:{repo}:5"])
        self.assertEqual(current["repositories"], self.registry["meta"]["repositories"])

    def test_registered_only_refreshes_exact_pairs_without_discovery(self) -> None:
        repo = "nodejs/node"
        self.registry["meta"]["repositories"] = {"google/gvisor": "copybara", repo: "none"}
        self.registry["meta"]["registeredOnlyRepositories"] = [repo]
        for number in (66835, 66874):
            self.registry["nodes"].append({"id": f"pr:{repo}:{number}", "type": "pr", "repo": repo, "number": number})
        raw = {number: raw_pr(number, "MERGED" if number == 66835 else "OPEN", head=number + 1)
               for number in (66835, 66874)}
        for number, row in raw.items():
            row.update(repository={"nameWithOwner": repo}, url=f"https://github.com/{repo}/pull/{number}")
            prior = retained(row)
            prior.update(status="closed", head="a" * 40, importPolicy="none")
            self.previous["prs"].append(prior)
        unrelated = copy.deepcopy(self.previous["prs"][-1])
        unrelated.update(number=99999, status="open")
        self.previous["prs"].append(unrelated)
        primary_graphql = self.graphql
        node_requests = []

        def graphql(query: str, variables: dict | None = None) -> dict:
            self.assertNotEqual((variables or {}).get("owner"), "nodejs", "Registered-only mode must not discover PRs")
            if 'owner:"nodejs"' in query:
                numbers = [int(number) for number in re.findall(r"pullRequest\(number:(\d+)\)", query)]
                node_requests.extend(numbers)
                self.assertEqual(numbers, [66835, 66874])
                return {f"r{index}": {"pullRequest": copy.deepcopy(raw[number]), "visibility": "PUBLIC"}
                        for index, number in enumerate(numbers)}
            return primary_graphql(query, variables)

        with mock.patch.object(self, "graphql", side_effect=graphql):
            current = self.collect()
        self.assertEqual(node_requests, [66835, 66874])
        records = {row["number"]: row for row in current["prs"] if row["repo"] == repo}
        self.assertEqual(set(records), {66835, 66874})
        self.assertEqual(records[66835]["status"], "merged")
        self.assertEqual(records[66874]["status"], "open")
        self.assertEqual(records[66874]["head"], raw[66874]["headRefOid"])
        self.assertEqual(records[66874]["imports"], [])
        self.assertNotEqual(records[66874]["checkedAt"], OLD)
        inventory = current["limits"]["repositories"][repo]
        self.assertEqual((inventory["scope"], inventory["registeredCount"], inventory["openInventoryTotal"]),
                         ("registered-only", 2, None))

    def test_unlisted_supplier_prs_refresh_by_identity_without_discovery(self) -> None:
        registered = {2510: "bazel-contrib/bazel-gazelle", 4772: "bazel-contrib/rules_go"}
        for number, repo in registered.items():
            url = f"https://github.com/{repo}/pull/{number}"
            self.registry["nodes"].append({"id": f"pr:{repo}:{number}", "type": "pr",
                                           "repo": repo, "number": number, "url": url})
            self.raw[number] = raw_pr(number) | {"url": url, "repository": {"nameWithOwner": repo}}
        node_queries = []
        original = self.graphql

        def graphql(query: str, variables: dict | None = None) -> dict:
            self.assertNotEqual((variables or {}).get("owner"), "bazel-contrib")
            if 'owner:"bazel-contrib"' in query:
                node_queries.append(query)
            return original(query, variables)

        with mock.patch.object(self, "graphql", side_effect=graphql):
            for _ in range(2):
                current = self.collect()
                rows = [(p["number"], p["repo"]) for p in current["prs"] if p["repo"] in registered.values()]
                self.assertCountEqual(rows, registered.items())
                for repo in registered.values():
                    self.assertEqual(current["repositories"][repo], "none")
                    scope = current["limits"]["repositories"][repo]
                    self.assertEqual((scope["scope"], scope["openInventoryTotal"], scope["registeredCount"]),
                                     ("registered-only", None, 1))
                self.assertFalse(current["incomingReviewRequests"])
        self.assertEqual(len(node_queries), 2)
        self.assertTrue(all(query.count("pullRequest(number:") == 2 for query in node_queries))

    def test_registered_only_requires_direct_review_policy(self) -> None:
        self.registry["meta"]["registeredOnlyRepositories"] = ["google/gvisor"]
        with self.assertRaisesRegex(ValueError, "registered-only"):
            self.collect()
        self.assertEqual(self.path.read_bytes(), self.original_bytes)

    def test_cross_references_surface_without_creating_relationships(self) -> None:
        repo = "buildbuddy-io/buildbuddy"
        self.registry["meta"]["repositories"] = {"google/gvisor": "copybara", repo: "none"}
        self.registry["nodes"].append({"id": f"pr:{repo}:13803", "type": "pr", "repo": repo, "number": 13803})
        raw = raw_pr(13803)
        raw.update(repository={"nameWithOwner": repo}, url=f"https://github.com/{repo}/pull/13803")
        replacement = {"id": "reference-13826", "createdAt": LATER, "source": {
            "__typename": "PullRequest", "number": 13826, "url": f"https://github.com/{repo}/pull/13826",
            "title": "Enable vhost-net", "body": "This supersedes #13803.", "updatedAt": LATER,
            "headRefOid": "a" * 40, "author": {"login": "bduffany"}, "repository": {"nameWithOwner": repo, "isPrivate": False},
        }}
        mention = copy.deepcopy(replacement)
        mention.update(id="unrelated-reference")
        mention["source"].update(number=99, url="https://github.com/other/repo/pull/99", body="Related discussion #13803.",
                                 repository={"nameWithOwner": "other/repo", "isPrivate": False}, author={"login": "other"})
        private = copy.deepcopy(mention)
        private.update(id="private-reference")
        private["source"].update(repository={"nameWithOwner": "other/private", "isPrivate": True}, body="Private description")
        raw["timelineItems"]["nodes"] = [replacement, mention, private,
                                        {"id": "unavailable-reference", "source": None},
                                        {"id": "issue-reference", "source": {"__typename": "Issue"}}]
        original_registry = copy.deepcopy(self.registry)
        primary_graphql = self.graphql

        def graphql(query: str, variables: dict | None = None) -> dict:
            if (variables or {}).get("owner") == "buildbuddy-io":
                return {"repository": {"pullRequests": {"totalCount": 2,
                        "nodes": [{"number": 13803, "author": {"login": "tamird"}},
                                  {"number": 13826, "author": {"login": "bduffany"}}],
                        "pageInfo": {"hasNextPage": False, "endCursor": None}}}}
            if 'owner:"buildbuddy-io"' in query:
                self.assertIn("CROSS_REFERENCED_EVENT", query)
                self.assertNotIn("p13826:", query)
                return {"repository": {"p13803": copy.deepcopy(raw)}}
            return primary_graphql(query, variables)

        with mock.patch.object(self, "graphql", side_effect=graphql):
            for expected in ([replacement, mention], [], [replacement]):
                with mock.patch("builtins.print") as output:
                    current = self.collect()
                pr = next(pr for pr in current["prs"] if pr["repo"] == repo and pr["number"] == 13803)
                self.assertEqual(pr["crossReferences"], {"complete": True, "items": [replacement, mention]})
                self.assertEqual(pr["imports"], [])
                self.assertNotIn(13826, [pr["number"] for pr in current["prs"]])
                events = [json.loads(call.args[0]) for call in output.call_args_list
                          if call.args[0].startswith('{') and '"crossReferences"' in call.args[0]]
                self.assertEqual([event["crossReferences"] for event in events if event["number"] == 13803],
                                 [expected] if expected else [])
                self.assertNotIn("Private description", self.path.read_text())
                self.assertNotIn("Private description", str(output.call_args_list))
                if not expected:
                    replacement["source"]["body"] = "Updated supersession explanation."
            raw["timelineItems"]["pageInfo"]["hasPreviousPage"] = True
            with mock.patch("builtins.print") as output:
                current = self.collect()
            self.assertTrue(any('"crossReferencesComplete": false' in call.args[0] for call in output.call_args_list))
        self.assertEqual(self.registry, original_registry)


class CheckReportTest(unittest.TestCase):
    def test_actionable_checks_on_matching_open_copybara_export(self) -> None:
        source = retained(raw_pr(15368))
        source.update(repo="google/gvisor", head="403195966ebb7900501ebb8ef40fa859c12fe71c")
        source["branchHead"] = source["head"]
        imported = retained(raw_pr(17430))
        imported.update(repo="google/gvisor", head="649ad252f2c93094fad7ff627e962ca487ee70db", sourceHead=source["head"])
        imported["branchHead"] = imported["head"]
        lint = {"id": "CR_kwDOB9IlXs8AAAAeT8W9-A", "kind": "check-run", "name": "lint", "state": "FAILURE",
                "url": "https://github.com/google/gvisor/actions/runs/42918605079/job/130187378168"}
        pipeline = {"id": "SC_kwDOB9IlXs8AAAANo-xg0g", "kind": "status", "name": "buildkite/pipeline",
                    "state": "FAILURE", "url": "https://buildkite.com/gvisor/pipeline/builds/54318"}
        imported["checks"] = {"state": "FAILURE", "complete": True, "total": 2, "contexts": [lint, pipeline]}
        source["imports"] = [imported]
        source["checks"] = {"state": "SUCCESS", "complete": True, "total": 1, "contexts": [dict(lint, state="SUCCESS")]}
        waiting = {"owner": "Upstream review", "sourceHead": "886a52af8c85864aa628d04550ce5508dd91e8bc"}
        node = {"type": "pr", "repo": "google/gvisor", "number": 15368, "followup": waiting}
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            row, = updater.check_report([source], {"prs": [copy.deepcopy(source)]})["checkFailures"]
            self.assertEqual((row["scope"], row["source"], row["number"]), ("current-source-import", 15368, 17430))
            self.assertEqual(row["actionCheckIds"], [lint["id"], pipeline["id"]])
            self.assertEqual(row["recordedFollowup"], waiting)
            for record, changes in [(source, {"branchHead": "d" * 40}), (imported, {"branchHead": "e" * 40}),
                                    (imported, {"sourceHead": "a" * 40}), (imported, {"revisionChanged": True}),
                                    (imported, {"status": "draft"})]:
                with self.subTest(changes=changes), mock.patch.dict(record, changes):
                    row, = updater.check_report([source], {})["checkFailures"]
                    self.assertNotIn("actionCheckIds", row)
                    self.assertEqual(row["failedChecks"], [lint, pipeline])

            private = dict(pipeline, id="internal", name="buildkite/internal",
                           url="https://buildkite.com/gvisor/internal/builds/36116")
            linkless = dict(pipeline, id="go", name="go tests", url=None)
            imported["checks"].update(total=5, contexts=[lint, pipeline, private, linkless, dict(lint, state="SUCCESS")])
            row, = updater.check_report([source], {})["checkFailures"]
            self.assertEqual(row["actionCheckIds"], [lint["id"], pipeline["id"]])
            self.assertIn(private, row["failedChecks"])
            imported["checks"].update(total=2, contexts=[private, linkless])
            row, = updater.check_report([source], {})["checkFailures"]
            self.assertNotIn("action", row)

    def test_failed_source_check_after_recorded_review_wait(self) -> None:
        source = retained(raw_pr(17181))
        waiting = {"owner": "Upstream review", "sourceHead": source["head"],
                   "nextAction": "Follow for maintainer review and import."}
        node = {"type": "pr", "repo": "google/gvisor", "number": 17181, "followup": waiting}
        previous = {"prs": [copy.deepcopy(source)]}
        lint = {"id": "lint-job", "kind": "check-run", "name": "lint", "state": "FAILURE",
                "url": "https://github.com/google/gvisor/actions/runs/42370336532/job/128396962778"}
        internal = {"id": "feedback", "kind": "status", "name": "feedback/copybara", "state": "FAILURE",
                    "url": "https://github.com/google/gvisor/pull/17181"}
        source["checks"] = {"state": "FAILURE", "complete": True, "total": 2, "contexts": [internal, lint]}
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            first = updater.check_report([source], previous)
            row, = first["checkFailures"]
            self.assertEqual(row["actionCheckIds"], [lint["id"]])
            self.assertEqual(row["head"], source["head"])
            self.assertIn(lint, row["failedChecks"])
            self.assertIn("original results", row["action"])
            self.assertIn("Keep status-only findings on the work map", row["action"])
            self.assertIn("diagnosis, a requested interpretation, or a verified fix", row["action"])
            self.assertEqual(row["recordedFollowup"], waiting)
            self.assertNotIn("followup", row)
            stable = updater.check_report([source], {"prs": [copy.deepcopy(source)]})
            self.assertEqual(stable["checkFailures"], first["checkFailures"])
            self.assertEqual(stable["changedChecks"], [])
            source["branchHead"] = "b" * 40
            mismatch, = updater.check_report([source], {})["checkFailures"]
            self.assertNotIn("actionCheckIds", mismatch)
            self.assertIn(lint, mismatch["failedChecks"])
            self.assertEqual(mismatch["recordedFollowup"], waiting)
            source["branchHead"] = source["head"]
            lint["state"] = "SUCCESS"
            internal_only, = updater.check_report([source], {})["checkFailures"]
            self.assertNotIn("action", internal_only)
            self.assertNotIn("actionCheckIds", internal_only)

    def test_delivered_head_keeps_raw_conflict_without_requesting_a_rebase(self) -> None:
        current = retained(raw_pr(16467))
        current["mergeable"] = "CONFLICTING"
        proof = {"head": current["head"], "upstreamHead": "a" * 40, "upstreamTree": "b" * 40,
                 "replayedTree": "b" * 40, "verifiedAt": LATER, "method": "merge-tree-identical",
                 "evidence": ["https://github.com/google/gvisor/pull/16734"]}
        node = {"type": "pr", "repo": "google/gvisor", "number": 16467, "landedPatch": proof}
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            report = updater.check_report([current], {})
            self.assertEqual(report["mergeabilityIssues"][0]["mergeable"], "CONFLICTING")
            self.assertEqual(updater.mergeability_handoff(report, {}), [])
            current.update(head="c" * 40, branchHead="c" * 40)
            handoff, = updater.mergeability_handoff(updater.check_report([current], {}), {})
            self.assertEqual(handoff["sourceHead"], current["head"])

    def test_unchanged_conflict_and_branch_mismatch_remain_owned(self) -> None:
        current = retained(raw_pr(15376))
        current.update(mergeable="CONFLICTING", branchHead="b" * 40)
        previous = {"prs": [copy.deepcopy(current)], "workStates": {
            "pr:15376": {"conflicts": {"scope": current["head"], "since": OLD}}}}
        registry = {"nodes": [{"type": "pr", "repo": "google/gvisor", "number": 15376,
                              "followup": {"owner": "root", "sourceHead": "b" * 40,
                                           "nextAction": "Wait for provider synchronization; no repush."}}]}
        with mock.patch.object(updater, "REGISTRY", registry):
            for _ in range(2):
                report = updater.check_report([current], previous)
                self.assertEqual(report["changedMergeability"], [])
                handoff = updater.mergeability_handoff(report, previous)
                self.assertEqual(len(handoff), 1)
                self.assertEqual(handoff[0]["owner"], "root")
                self.assertEqual(handoff[0]["conflictObservedSince"], OLD)
                self.assertIn("independently check both", handoff[0]["action"])
                self.assertIn("Wait for provider", handoff[0]["recordedFollowup"]["nextAction"])
                previous["mergeabilityHandoff"] = handoff
            # Provider MERGEABLE cannot clear a still-divergent fork branch.
            current["mergeable"] = "MERGEABLE"
            self.assertEqual(len(updater.mergeability_handoff(updater.check_report([current], previous), previous)), 1)
            current["head"] = current["branchHead"]
            self.assertEqual(updater.mergeability_handoff(updater.check_report([current], previous), previous), [])
            current.update(mergeable="CONFLICTING", status="closed")
            self.assertEqual(updater.mergeability_handoff(updater.check_report([current], previous), previous), [])

    def test_published_branch_conflict_uses_its_unique_exact_owner(self) -> None:
        source = retained(raw_pr(17336))
        source.update(mergeable="CONFLICTING", headRepo="tamird/gvisor", ref="review/shared-testprocess-systrap-wait")
        followup = {"owner": "root", "sourceHead": source["head"], "base": source["base"],
                    "mergeable": "CONFLICTING", "nextAction": "Rebase the published lifecycle tests."}
        branch = {"type": "branch", "repo": source["headRepo"], "ref": source["ref"],
                  "head": source["head"], "followup": followup}

        def row():
            result, = updater.mergeability_handoff(updater.check_report([source], {}), {})
            return result

        registry = {"nodes": [branch]}
        with mock.patch.object(updater, "REGISTRY", registry):
            self.assertEqual((row()["owner"], row()["action"]), ("root", followup["nextAction"]))
            for field, other in (("repo", "other/gvisor"), ("ref", "another-branch"), ("head", "b" * 40)):
                with self.subTest(identity=field):
                    original = branch[field]
                    branch[field] = other
                    self.assertEqual(row()["owner"], "Agent")
                    branch[field] = original
            registry["nodes"].append(copy.deepcopy(branch))
            self.assertEqual(row()["owner"], "Agent")
            registry["nodes"].pop()
            # An explicitly registered PR remains authoritative over its branch.
            direct = {"type": "pr", "repo": "google/gvisor", "number": 17336,
                      "followup": {**followup, "owner": "pr-owner"}}
            registry["nodes"].append(direct)
            self.assertEqual(row()["owner"], "pr-owner")

    def test_owned_source_conflict_keeps_current_followup_owner(self) -> None:
        source = retained(raw_pr(16458), [linked(imported(17300, 16458), 16458)])
        source["mergeable"] = source["imports"][0]["mergeable"] = "CONFLICTING"
        followup = {"owner": "Maintainer", "sourceHead": source["head"], "nextAction": "Review the MySQL image."}
        node = {"type": "pr", "repo": "google/gvisor", "number": 16458, "followup": followup}
        def rows():
            return updater.mergeability_handoff(updater.check_report([source], {}), {})
        with mock.patch.object(updater, "REGISTRY", {"nodes": [node]}):
            ours, export = rows()
            self.assertEqual((ours["owner"], export["owner"]), ("Maintainer", "Maintainer"))
            repair = updater.check_report([source], {})["mergeabilityIssues"][0]["action"]
            self.assertIn("prepare the rebase", repair)
            self.assertEqual(ours["action"], repair)
            self.assertEqual(ours["recordedFollowup"], followup)
            followup.update(owner="root", nextAction="Keep sensitive work held.")
            ours, _ = rows()
            self.assertEqual((ours["owner"], ours["action"]), ("root", repair))
            self.assertEqual(ours["recordedFollowup"], followup)
            self.assertEqual(rows()[0]["mergeable"], "CONFLICTING")
            followup["sourceHead"] = "b" * 40
            self.assertEqual(rows()[0]["owner"], "Agent")
            self.assertIn("prepare the rebase", rows()[0]["action"])
            followup["sourceHead"] = source["head"]
            followup["mergeable"] = "CONFLICTING"
            # A verified disposition owns this exact conflict, rather than
            # adding a second sourceConflict owner/action record.
            followup.update(owner="root", nextAction="Prepare the image conflict repair.", base=source["base"])
            ours, export = rows()
            self.assertEqual((ours["owner"], ours["action"]), ("root", followup["nextAction"]))
            legacy = {"sourceHead": source["head"], "owner": "legacy-owner", "nextAction": "Resolve the conflict."}
            node["sourceConflict"] = legacy
            ours, export = rows()
            self.assertEqual((ours["owner"], ours["action"]), (legacy["owner"], legacy["nextAction"]))
            for conflict in ({**legacy, "sourceHead": "b" * 40},
                             {"sourceHead": source["head"], "nextAction": legacy["nextAction"]},
                             {"sourceHead": source["head"], "owner": legacy["owner"]}):
                with self.subTest(legacy=conflict):
                    node["sourceConflict"] = conflict
                    ours, export = rows()
                    self.assertEqual((ours["owner"], ours["action"]), ("root", followup["nextAction"]))
            del node["sourceConflict"]
            for field, stale in (("base", "f" * 40), ("mergeable", "MERGEABLE")):
                with self.subTest(changed=field):
                    original = followup[field]
                    followup[field] = stale
                    self.assertEqual((rows()[0]["owner"], rows()[0]["action"]),
                                     ("root", repair))
                    followup[field] = original
            followup["owner"] = "Maintainer"
            node["sourceConflict"] = {"owner": "image-owner", "sourceHead": source["head"],
                                      "nextAction": "Hold the image rebase for its maintainer."}
            source["base"] = "c" * 40
            ours, export = rows()
            self.assertEqual((ours["owner"], ours["action"]), ("image-owner", node["sourceConflict"]["nextAction"]))
            self.assertEqual(export["owner"], "Maintainer")
            node["sourceConflict"]["sourceHead"] = "b" * 40
            self.assertEqual((rows()[0]["owner"], rows()[0]["action"]),
                             ("Maintainer", repair))
            source.update(authorLogin="upstream", headOwner="upstream")
            self.assertEqual((rows()[0]["owner"], rows()[0]["action"]),
                             ("Maintainer", followup["nextAction"]))
            source["mergeable"] = "MERGEABLE"
            self.assertEqual([row["number"] for row in rows()], [17300])

    def test_import_handoff_requires_current_source_identity(self) -> None:
        current = retained(raw_pr(7), [linked(imported(107, 7), 7)])
        current["imports"][0]["mergeable"] = "CONFLICTING"
        handoff = updater.mergeability_handoff(updater.check_report([current], {}), {})
        self.assertEqual([(row["number"], row["scope"]) for row in handoff], [(107, "current-source-import")])
        current["imports"][0]["sourceHead"] = "a" * 40
        report = updater.check_report([current], {})
        self.assertEqual(len(report["mergeabilityIssues"]), 1)
        self.assertEqual(updater.mergeability_handoff(report, {}), [])

    def test_branch_ref_mismatch_retains_raw_checks_and_conflict(self) -> None:
        raw = raw_pr(15153)
        raw["mergeable"] = "CONFLICTING"
        raw["headRef"] = {"name": raw["headRefName"], "target": {"oid": "b" * 40}}
        current = retained(raw)
        self.assertEqual(current["head"], raw["headRefOid"])
        self.assertEqual(current["branchHead"], "b" * 40)
        row = updater.check_report([current], {})["mergeabilityIssues"][0]
        self.assertTrue(row["sourceBranchMismatch"])
        self.assertEqual(row["mergeable"], "CONFLICTING")
        previous = {"prs": [copy.deepcopy(current)]}
        current["branchHead"] = current["head"]
        self.assertFalse(updater.check_report([current], previous)["changedMergeability"][0]["sourceBranchMismatch"])
        current.update(mergeable="MERGEABLE", branchHead="b" * 40)
        previous = {"prs": [copy.deepcopy(current)]}
        current["head"] = current["branchHead"]
        report = updater.check_report([current], previous)
        self.assertEqual(report["mergeabilityIssues"], [])
        self.assertFalse(report["changedMergeability"][0]["sourceBranchMismatch"])
        raw["headRef"] = None
        self.assertIsNone(retained(raw)["branchHead"])
        raw["headRef"] = {"name": "wrong-branch", "target": {"oid": "b" * 40}}
        with self.assertRaisesRegex(RuntimeError, "invalid source branch identity"):
            retained(raw)

    def test_conflicts_unknown_and_resolution_remain_visible_without_failed_checks(self) -> None:
        source = retained(raw_pr(3))
        old_import = linked(imported(103, 3), 3)
        source["imports"] = [old_import]
        source["mergeable"] = "CONFLICTING"
        old_import["mergeable"] = "UNKNOWN"
        previous = {"prs": [copy.deepcopy(source)]}
        report = updater.check_report([source], previous)
        self.assertEqual([(item["number"], item["mergeable"]) for item in report["mergeabilityIssues"]],
                         [(3, "CONFLICTING"), (103, "UNKNOWN")])
        self.assertEqual(report["changedMergeability"], [])
        source["head"] = "b" * 40
        report = updater.check_report([source], previous)
        self.assertEqual(report["changedMergeability"][0]["head"], source["head"])
        self.assertEqual(report["mergeabilityIssues"][1]["scope"], "older-source-import")
        source["mergeable"] = "MERGEABLE"
        old_import["status"] = "closed"
        report = updater.check_report([source], previous)
        self.assertEqual(report["mergeabilityIssues"], [])
        self.assertEqual([(item["number"], item["status"], item["mergeable"])
                          for item in report["changedMergeability"]],
                         [(3, "open", "MERGEABLE"), (103, "closed", "UNKNOWN")])

    def test_current_failure_old_import_and_resolution_remain_distinct(self) -> None:
        source = retained(raw_pr(3))
        old_import = linked(imported(103, 3), 3)
        failure = {"id": "status-1", "kind": "status", "name": "buildkite/pipeline", "state": "FAILURE"}
        old_import["checks"] = {"state": "FAILURE", "total": 1, "complete": True, "contexts": [failure]}
        source["imports"] = [old_import]
        previous = {"prs": [copy.deepcopy(source)]}
        source["head"] = "b" * 40
        old_import["matchesSourceHead"] = False
        report = updater.check_report([source], previous)
        self.assertEqual([(item["number"], item["scope"], item["sourceHead"], item["importedSourceHead"])
                          for item in report["checkFailures"]], [(103, "older-source-import", "b" * 40, f"{3:040x}")])
        self.assertEqual(report["activeImports"][0]["head"], old_import["head"])
        # An unchanged failed import remains visible in every sweep.
        self.assertEqual(report["changedChecks"], [])
        old_import["checks"] = {"state": "SUCCESS", "total": 1, "complete": True,
                                  "contexts": [{**failure, "state": "SUCCESS"}]}
        report = updater.check_report([source], previous)
        self.assertEqual(report["checkFailures"], [])
        self.assertEqual(report["changedChecks"][0]["checksState"], "SUCCESS")

    def test_internal_status_and_incomplete_rollup_are_reported(self) -> None:
        source = retained(raw_pr(3))
        failure = {"id": "copybara-1", "kind": "status", "name": "feedback/copybara", "state": "FAILURE"}
        source["checks"] = {"state": "FAILURE", "total": 1, "complete": True, "contexts": [failure]}
        report = updater.check_report([source], {})
        self.assertEqual(report["checkFailures"][0]["failedChecks"], [failure])
        previous = {"prs": [copy.deepcopy(source)]}
        source["head"] = "b" * 40
        self.assertEqual(len(updater.check_report([source], previous)["changedChecks"]), 1)
        source["checks"] = {"state": "FAILURE", "total": 101, "complete": False, "contexts": []}
        report = updater.check_report([source], previous)
        self.assertEqual((report["checkFailures"][0]["checksState"], report["checkFailures"][0]["checksComplete"]),
                         ("FAILURE", False))
        previous = {"prs": [copy.deepcopy(source)]}
        source["status"] = "closed"
        report = updater.check_report([source], previous)
        self.assertEqual(report["checkFailures"], [])
        self.assertEqual(report["changedChecks"][0]["status"], "closed")

    def test_first_pass_raw_status_is_retained_without_ci_failure_intake(self) -> None:
        source = retained(raw_pr(16522))
        first_pass = {"id": "first-pass-588", "kind": "status", "name": "buildkite/first-pass",
                      "state": "FAILURE", "description": "Build #588 failed",
                      "url": "https://buildkite.com/gvisor/first-pass/builds/588"}
        lint = {"kind": "check-run", "name": "lint", "state": "SUCCESS"}
        source["checks"] = {"state": "FAILURE", "total": 2, "complete": True, "contexts": [first_pass, lint]}
        export = linked(imported(16900, 16522), 16522)
        export["checks"] = copy.deepcopy(source["checks"])
        source["imports"] = [export]
        report = updater.check_report([source], {})
        self.assertEqual(report["checkFailures"], [])
        self.assertEqual(report["changedChecks"], [])
        self.assertEqual(report["activeImports"][0]["failedChecks"], [])
        self.assertEqual(source["checks"]["contexts"][0], first_pass)
        self.assertEqual(export["checks"]["contexts"][0], first_pass)
        lint["state"] = "FAILURE"
        self.assertEqual(updater.check_report([source], {})["checkFailures"][0]["failedChecks"], [lint])
        source["repo"] = "other/gvisor"
        self.assertIn(first_pass, updater.check_report([source], {})["checkFailures"][0]["failedChecks"])

    def test_canceled_job_is_excluded_from_the_failure_handoff(self) -> None:
        source = retained(raw_pr(17050))
        canceled = {"kind": "check-run", "name": "gazelle", "state": "CANCELLED"}
        source["checks"] = {"state": "FAILURE", "total": 1, "complete": True, "contexts": [canceled]}
        previous = {"prs": [copy.deepcopy(source)]}
        source["head"] = "b" * 40
        report = updater.check_report([source], previous)
        self.assertEqual(report["checkFailures"], [])
        self.assertEqual(report["changedChecks"], [])
        failure = {"kind": "check-run", "name": "lint", "state": "FAILURE"}
        source["checks"].update(total=2, contexts=[canceled, failure])
        report = updater.check_report([source], previous)
        self.assertEqual(report["checkFailures"][0]["failedChecks"], [failure])
        self.assertEqual(report["changedChecks"][0]["failedChecks"], [failure])

    def test_terminal_source_keeps_failed_import_history_out_of_current_attention(self) -> None:
        source = retained(raw_pr(3))
        old_import = linked(imported(103, 3), 3)
        failure = {"id": "generate-1", "kind": "check-run", "name": "generate", "state": "FAILURE"}
        old_import["checks"] = {"state": "FAILURE", "total": 1, "complete": True, "contexts": [failure]}
        old_import["mergeable"] = "CONFLICTING"
        source["imports"] = [old_import]
        previous = {"prs": [copy.deepcopy(source)]}
        for status in ("merged", "closed"):
            with self.subTest(status=status):
                source["status"] = status
                retained_source = copy.deepcopy(source)
                report = updater.check_report([source], previous)
                for field in ("checkFailures", "activeImports", "mergeabilityIssues"):
                    self.assertEqual(report[field], [], field)
                for field in ("changedChecks", "changedMergeability"):
                    self.assertEqual([(item["number"], item["sourceStatus"], item["status"])
                                      for item in report[field]], [(103, status, "open")])
                self.assertEqual(source, retained_source)
                repeated = updater.check_report([source], {"prs": [retained_source]})
                self.assertEqual(repeated["changedChecks"], [])
                self.assertEqual(repeated["changedMergeability"], [])
        terminal = {"prs": [copy.deepcopy(source)]}
        source["status"] = "open"
        reopened = updater.check_report([source], terminal)
        self.assertEqual([item["number"] for item in reopened["checkFailures"]], [103])


class ScopedApprovalTest(unittest.TestCase):
    def test_scoped_detail_retains_approval_and_force_push_boundary(self) -> None:
        pr = raw_pr(7)
        pr["reviewDecision"] = "APPROVED"
        pr["headHistory"]["nodes"] = [{"createdAt": LATER, "afterCommit": {"oid": pr["headRefOid"]}}]
        review = {"id": "review-7", "url": pr["url"] + "#pullrequestreview-7", "body": "",
                  "state": "APPROVED", "submittedAt": LATER, "updatedAt": LATER,
                  "author": {"login": "reviewer", "__typename": "User"},
                  "commit": {"oid": pr["headRefOid"]}}
        pr["reviews"]["nodes"] = [review]
        pr["latestOpinionatedReviews"] = {"pageInfo": {"hasNextPage": False}, "nodes": [review]}

        def graphql(query: str) -> dict:
            self.assertIn("latestOpinionatedReviews(first:100)", query)
            response = copy.deepcopy(pr)
            # Return only requested history, as the service does. A detail-only
            # query must still retrieve the evidence used to judge approval.
            if "headHistory:timelineItems" not in query:
                response.pop("headHistory")
            return {"repository": {"p7": response}}

        with mock.patch.object(updater, "graphql", side_effect=graphql):
            for submitted, expected in [(LATER, "APPROVED"), (OLD, "REVIEW_REQUIRED")]:
                with self.subTest(submitted=submitted):
                    review["submittedAt"] = submitted
                    result = updater.with_maintainer_reviewers(updater.normalize(updater.fetch_numbers([7], timeline=False)[7]), frozenset({"reviewer"}))
                    self.assertEqual(result["headHistoryComplete"], True)
                    self.assertEqual(result["headIntroducedAt"], LATER)
                    self.assertEqual(result["reviewDecision"], expected)
                    self.assertEqual(result["reviewOpinions"], {"head": pr["headRefOid"], "complete": True, "items": [review]})


class ProviderStatusTest(unittest.TestCase):
    @staticmethod
    def check(identity: str, state: str, run: int, *, attempt: int = 1,
              workflow: str = "lint-workflow", app: str = "actions-app") -> dict:
        return {"__typename": "CheckRun", "id": identity, "name": "lint", "status": "COMPLETED",
                "conclusion": state, "detailsUrl": f"https://github.com/test/actions/runs/{run}",
                "checkSuite": {"app": {"id": app, "name": "GitHub Actions", "slug": "github-actions"},
                               "workflowRun": {"runNumber": run, "runAttempt": attempt,
                                               "workflow": {"id": workflow, "name": "Lint"}}}}

    def normalize_checks(self, checks: list[dict], *, complete: bool = True) -> dict:
        pr = raw_pr(15647)
        pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = {
            "state": "FAILURE", "contexts": {"totalCount": len(checks), "nodes": checks,
                                               "pageInfo": {"hasNextPage": not complete}}}
        return updater.normalize(pr)

    def test_current_head_without_a_rollup_has_no_published_checks(self) -> None:
        raw = raw_pr(293)
        commit = raw["commits"]["nodes"][0]["commit"]
        commit["statusCheckRollup"] = None
        pr = updater.normalize(raw)
        self.assertTrue(complete_checks(pr))
        self.assertEqual(check_qualifier(pr), "No published checks")
        self.assertFalse(checks_passed(pr))
        self.assertNotIn("waiting-merge", pr_states({**pr, "importPolicy": "none", "mergeable": "MERGEABLE"}))
        incomplete = self.normalize_checks([], complete=False)
        self.assertFalse(complete_checks(incomplete))
        self.assertFalse(checks_passed(incomplete))
        self.assertFalse(complete_checks({"checks": None}))
        del commit["statusCheckRollup"]
        with self.assertRaises(KeyError):
            updater.normalize(raw)
        commit.update(oid="f" * 40, statusCheckRollup=None)
        with self.assertRaisesRegex(RuntimeError, "head changed"):
            updater.normalize(raw)

    def test_new_attempt_replaces_cancellation_without_changing_raw_rollup(self) -> None:
        old, current = self.check("old", "CANCELLED", 5957), self.check("new", "SUCCESS", 5958)
        result = self.normalize_checks([current, old])
        self.assertEqual([check["id"] for check in result["checks"]["contexts"]], ["new"])
        self.assertEqual([check["id"] for check in result["checks"]["supersededContexts"]], ["old"])
        self.assertEqual((result["checks"]["state"], result["checks"]["total"], result["checks"]["reportedTotal"]),
                         ("FAILURE", 1, 2))
        self.assertEqual(updater.check_states(result), {"SUCCESS"})
        self.assertEqual(updater.check_report([result], {})["checkFailures"], [])
        # A complete inventory explains the obsolete aggregate, but does not
        # change GitHub's merge gate or permit an incomplete list to pass.
        self.assertFalse(checks_passed(result))
        incomplete = self.normalize_checks([old, current], complete=False)
        self.assertIn("FAILURE", updater.check_states(incomplete))

    def test_latest_failure_pending_and_rerun_are_not_hidden(self) -> None:
        for state, expected in [("FAILURE", "FAILURE"), ("IN_PROGRESS", "IN_PROGRESS")]:
            newer = self.check("new", state, 5957, attempt=2)
            if state == "IN_PROGRESS":
                newer.update(status=state, conclusion=None)
            result = self.normalize_checks([self.check("old", "CANCELLED", 5957), newer])
            self.assertEqual(updater.check_states(result), {expected})
            self.assertEqual([check["id"] for check in result["checks"]["contexts"]], ["new"])
            self.assertEqual(bool(updater.check_report([result], {})["checkFailures"]), state == "FAILURE")

    def test_different_workflows_apps_and_same_attempt_jobs_remain_distinct(self) -> None:
        checks = [self.check("old", "CANCELLED", 1),
                  self.check("workflow", "SUCCESS", 2, workflow="other-workflow"),
                  self.check("app", "SUCCESS", 2, app="other-app"),
                  self.check("same-attempt", "SUCCESS", 1)]
        result = self.normalize_checks(checks)
        self.assertEqual([check["id"] for check in result["checks"]["contexts"]],
                         ["old", "workflow", "app", "same-attempt"])
        self.assertEqual(result["checks"]["supersededContexts"], [])
        self.assertEqual(result["checks"]["contexts"][0]["state"], "CANCELLED")
        self.assertFalse(checks_passed(result))

    def test_missing_provider_identity_does_not_supersede_checks(self) -> None:
        for field in ("app", "workflowRun"):
            old = self.check("old", "CANCELLED", 1)
            old["checkSuite"][field] = None
            result = self.normalize_checks([old, self.check("new", "SUCCESS", 2)])
            self.assertEqual(result["checks"]["supersededContexts"], [])
            self.assertEqual(len(result["checks"]["contexts"]), 2)
        missing_rank = self.check("old", "CANCELLED", 1)
        del missing_rank["checkSuite"]["workflowRun"]["runAttempt"]
        self.assertEqual(self.normalize_checks([missing_rank, self.check("new", "SUCCESS", 2)])
                         ["checks"]["supersededContexts"], [])

    def test_provider_description_survives_collection(self):
        pr = raw_pr(13855)
        pr["repository"]["nameWithOwner"] = "buildbuddy-io/buildbuddy"
        check = {"__typename": "StatusContext", "id": "status", "context": "Test (darwin_arm64)",
                 "state": "ERROR", "description": "Check requires approving review",
                 "targetUrl": "https://app.buildbuddy.io"}
        pr["commits"]["nodes"][0]["commit"]["statusCheckRollup"] = {
            "state": "FAILURE", "contexts": {"totalCount": 1, "nodes": [check], "pageInfo": {"hasNextPage": False}}}
        result = updater.normalize(pr)
        self.assertEqual(result["checks"]["contexts"][0]["description"], check["description"])
        self.assertEqual(result["checks"]["contexts"][0]["state"], "ERROR")
        self.assertIn("description", updater.CHECKS.split("... on StatusContext", 1)[1])


class PostingModeTest(unittest.TestCase):
    def test_direct_post_cannot_bypass_a_pause_or_unreadable_switch(self):
        for sender in (updater.reapproval_reminders, updater.review_outreach):
            with mock.patch.object(updater, "fetch_maintainers") as inventory:
                for mode in ("paused", "unknown"):
                    with mock.patch.object(updater, "live_posting_mode", return_value=mode):
                        sender(post=True)
                with mock.patch.object(updater, "live_posting_mode", side_effect=subprocess.TimeoutExpired("gh", 30)):
                    with self.assertRaises(subprocess.TimeoutExpired):
                        sender(post=True)
                inventory.assert_not_called()
        with mock.patch.object(updater, "live_posting_mode", return_value="rotations"), mock.patch.object(updater, "fetch_maintainers") as inventory:
            updater.reapproval_reminders(post=True)
            inventory.assert_not_called()


class ReapprovalReminderTest(unittest.TestCase):

    def test_twice_rebased_export_reminder(self):
        row = json.loads(Path(__file__).with_name("import-trigger-fixtures.json").read_text())["twoRebaseExport"]
        pr, node = row["pr"], row["node"]
        patch = node["approvedPatch"]
        export = pr["imports"][0]
        monday = datetime.fromisoformat("2026-11-09T18:00:00+00:00")

        def plan(at=monday):
            return updater.reminder_plan(pr, node, at, "tamird", frozenset({"carzh", "zkoopmans"}))

        active = plan()
        self.assertEqual(active["status"], "due", active.get("reason"))
        self.assertEqual((active["action"], active["approvers"]), ("reapprove-amendment", ["carzh"]))
        self.assertEqual(active["approvedHead"], patch["approvedHead"])
        self.assert_commit_links(active, pr["head"], patch["approvedHead"], export["sourceHead"])
        self.assertIn("#16879", active["body"])
        with mock.patch.dict(pr["reviewDismissals"], {"complete": False}):
            self.assertEqual(plan()["reason"], "incomplete-review-or-comment-history")
        weekend = plan(datetime.fromisoformat(row["checkedAt"]))
        self.assertEqual((weekend["status"], weekend["reason"]), ("deferred", "outside-pacific-business-hours"))
        for key, value in (("number", 16878), ("sourceHead", "a"*40), ("comparedHead", "b"*40),
                           ("newPatchId", "c"*40), ("method", "stable-patch-id")):
            with self.subTest(key=key), mock.patch.dict(patch["earlierExport"], {key: value}):
                self.assertFalse(plan()["publicImportDisposition"]["binding"]["imports"])
                self.assertNotEqual(plan()["status"], "due")
        with mock.patch.dict(pr, {"mergeable": "CONFLICTING"}):
            self.assertFalse(plan()["publicImportDisposition"]["binding"]["eligible"])
            self.assertNotEqual(plan()["status"], "due")
        with mock.patch.dict(export, {"mergeable": "MERGEABLE"}):
            self.assertEqual(plan()["action"], "reapprove-amendment")
            with mock.patch.dict(export, {"number": export["number"] + 1}):
                self.assertNotEqual(plan()["status"], "due")
        fresh = dict(export, number=17000, matchesSourceHead=True, sourceHead=pr["head"], mergeable="MERGEABLE")
        with mock.patch.dict(pr, {"imports": [export, fresh]}):
            self.assertEqual(plan()["publicImportDisposition"]["scope"], "exact")
            self.assertNotEqual(plan()["status"], "due")
        approval = next(r for r in pr["feedback"]["items"] if r["id"] == patch["reviewId"])
        fresh_review = dict(approval, id="fresh", commit={"oid": pr["head"]}, submittedAt=monday.isoformat(),
                            updatedAt=monday.isoformat())
        with mock.patch.dict(pr["feedback"], {"items": [*pr["feedback"]["items"], fresh_review]}):
            self.assertTrue(plan()["publicImportDisposition"]["binding"]["currentApproval"])
            self.assertNotEqual(plan()["status"], "due")
        with mock.patch.dict(export, {"status": "closed"}):
            self.assertEqual(plan()["reason"], "import-trigger-present-awaiting-replacement")
            removal = {"__typename": "UnlabeledEvent", "id": "removed", "label": {"name": "ready to pull"},
                       "actor": {"login": "EtiennePerot"}, "createdAt": "2026-11-07T04:22:00Z"}
            history = [*pr["labelHistory"]["items"], removal]
            with mock.patch.dict(pr, {"labels": [], "labelHistory": {"complete": True, "items": history}}):
                closed = plan()
                self.assertEqual((closed["status"], closed.get("action")), ("due", "restore-import-label"), closed.get("reason"))
                self.assertIn("#16879", closed["body"])

    def setUp(self) -> None:
        self.enterContext(mock.patch.object(updater, "live_posting_mode", return_value="all"))
        self.enterContext(mock.patch.object(updater, "snapshot_posting_mode", return_value="all"))
        self.maintainers = frozenset({"maintainer", "another-maintainer", "nybidari", "aaltinaydev"})
        self.now = datetime(2026, 10, 22, 16, 30, tzinfo=timezone.utc)
        self.raw = raw_pr(7, head=8)
        self.review = {"kind": "review", "id": "approval-7", "url": "https://github.com/google/gvisor/pull/7#review",
                       "body": "", "state": "APPROVED", "submittedAt": OLD, "updatedAt": OLD,
                       "author": {"login": "maintainer", "__typename": "User"},
                       "authorAssociation": "MEMBER", "commit": {"oid": f"{7:040x}"}}
        self.raw["reviews"]["nodes"] = [self.review]
        self.node = {"id": "pr:7", "type": "pr", "repo": "google/gvisor", "number": 7,
                     "reapproval": {"kind": "content-amendment", "method": "reviewed-source-diff",
                                    "head": f"{8:040x}", "approvedHead": f"{7:040x}", "diffSha256": "c" * 64,
                                    "summary": "Make now invokes the declared builder.",
                                    "evidence": "https://github.com/google/gvisor/compare/old..new"}}

    def plan(self, now: datetime | None = None) -> dict:
        return updater.reminder_plan(retained(self.raw), self.node, now or self.now, "tamird", self.maintainers)

    def assert_commit_links(self, plan: dict, *heads: str) -> None:
        links = re.findall(r"\[([0-9a-f]+)\]\(https://github\.com/google/gvisor/commit/([^)]+)\)", plan["body"])
        self.assertEqual(links, [(head[:9], head[:9]) for head in heads])
        self.assertIn(f"<!-- codex-reapproval-reminder:v1 head={plan['head']} ", plan["body"])

    def test_import_trigger_alarm_replays_three_actual_missing_labels(self) -> None:
        fixture = json.loads((Path(__file__).parent / "import-trigger-fixtures.json").read_text())
        now = datetime.fromisoformat(fixture["cutoff"].replace("Z", "+00:00"))
        maintainers = frozenset({"etienneperot", "lsfriend", "manninglucas"})
        for row in fixture["rows"]:
            pr, node = row["pr"], row["node"]
            with self.subTest(number=pr["number"]):
                observed = datetime.fromisoformat(row.get("observedAt", fixture["cutoff"]).replace("Z", "+00:00"))
                plan = updater.reminder_plan(pr, node, observed, "tamird", maintainers)
                self.assertEqual(plan.get("action"), row["expectedAction"])
                if row["expectedAction"] == "reapprove-amendment":
                    self.assertEqual(plan["status"], "due")
                    self.assertIn("please reapprove the current source head", plan["body"])
                    continue
                if row["expectedAction"] is None:
                    self.assertNotEqual(plan["status"], "due")
                    self.assertEqual(plan["publicImportDisposition"]["state"],
                                     "open" if pr["number"] == 16382 else "conflicting")
                    continue
                self.assertEqual(row["previousPlan"], {"status": "skipped", "reason": "reviewed-patch-preserving-rebase"})
                self.assertEqual((plan["status"], plan["approvers"]), ("due", ["EtiennePerot"]))
                self.assertIn("restore `ready to pull`", plan["body"])
                self.assertNotIn("please reapprove", plan["body"])
                self.assertEqual(plan["publicImportDisposition"]["trigger"]["state"], "missing")
                with mock.patch.dict(pr, {"labels": ["ready to pull"]}):
                    current = updater.reminder_plan(pr, node, now, "tamird", maintainers)
                    self.assertEqual(current["reason"], "import-trigger-present-awaiting-replacement")
                    self.assertIsNone(current["publicImportDisposition"]["action"])
                for change in ({"labelsComplete": False}, {"labelHistory": {"complete": False, "items": []}},
                               {"importsComplete": False}, {"mergeable": "CONFLICTING"},
                               {"branchHead": "f" * 40}, {"revisionChanged": True}):
                    with self.subTest(change=change), mock.patch.dict(pr, change):
                        self.assertNotEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["status"], "due")
                with mock.patch.dict(pr, {"labelHistory": {"complete": True, "items": []}}):
                    self.assertNotEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["status"], "due")
                comment = {"kind": "comment", "body": updater.reminder_plan(pr, node, now, "tamird", maintainers)["body"],
                           "author": {"login": "tamird"}, "createdAt": now.isoformat()}
                pr["feedback"]["items"].append(comment)
                try:
                    for hours, expected in [(2.99, "skipped"), (3, "due")]:
                        result = updater.reminder_plan(pr, node, now + timedelta(hours=hours), "tamird", maintainers)
                        self.assertEqual(result["status"], expected)
                    result = updater.reminder_plan(pr, node, datetime(2026, 10, 31, 19, 50, tzinfo=timezone.utc), "tamird", maintainers)
                    self.assertEqual(result["reason"], "outside-pacific-business-hours")
                finally:
                    pr["feedback"]["items"].pop()

    def test_content_amendment_keeps_prior_export_and_original_cooldown(self) -> None:
        fixture = json.loads((Path(__file__).parent / "import-trigger-fixtures.json").read_text())
        row = fixture["amendedExportRows"][0]
        pr, node = row["pr"], row["node"]
        maintainers = frozenset({"manninglucas"})
        observed = datetime.fromisoformat(row["observedAt"])
        eligible = datetime.fromisoformat(row["expectedNextEligibleAt"])
        plan = updater.reminder_plan(pr, node, observed, "tamird", maintainers)
        disposition = plan["publicImportDisposition"]
        self.assertEqual((disposition["scope"], disposition["state"], disposition["action"]),
                         ("amended", "open", "maintainer-reapproval"))
        self.assertEqual([item["number"] for item in disposition["binding"]["imports"]], [16647])
        self.assertFalse(disposition["binding"]["currentApproval"])
        self.assertEqual(plan["reason"], "reminded-within-three-hours")
        self.assertEqual(updater.reminder_plan(pr, node, eligible - timedelta(seconds=1), "tamird", maintainers)["reason"],
                         "reminded-within-three-hours")
        due = updater.reminder_plan(pr, node, eligible, "tamird", maintainers)
        self.assertEqual((due["status"], due["action"], due["approvers"]),
                         ("due", "reapprove-amendment", ["manninglucas"]))
        self.assertTrue(due["importReapproval"])
        self.assertIn("[#16647](https://github.com/google/gvisor/pull/16647)", due["body"])
        for kind, anchor in [("inline", "discussion_r123"), ("comment", "issuecomment-123")]:
            url = f"https://github.com/google/gvisor/pull/{pr['number']}#{anchor}"
            reply = {"kind": kind, "url": url, "author": {"login": "tamird"}, "createdAt": eligible.isoformat(),
                     "body": f"Moved in {pr['head'][:9]}. Could you re-approve that commit?"}
            with self.subTest(kind=kind), mock.patch.dict(node["reapproval"], {"evidence": url}), \
                    mock.patch.dict(pr["feedback"], {"items": [*pr["feedback"]["items"], reply]}):
                for seconds, status in [(10799, "skipped"), (10800, "due")]:
                    at = eligible + timedelta(seconds=seconds)
                    self.assertEqual(updater.reminder_plan(pr, node, at, "tamird", maintainers)["status"], status)
                for change in [{"author": {"login": "outsider"}}, {"url": url + "0"},
                               {"body": "Could you re-approve the old version?"}, {"body": f"Fixed in {pr['head'][:9]}."}]:
                    with self.subTest(change=change), mock.patch.dict(reply, change):
                        self.assertEqual(updater.reminder_plan(pr, node, eligible, "tamird", maintainers)["status"], "due")
        self.assertIn("does not contain this amendment", due["body"])
        self.assert_commit_links(due, pr["head"], node["reapproval"]["approvedHead"])
        self.assertNotIn("patch-preserving", due["body"])
        self.assertNotIn("restore", due["body"].split("\n\n")[0])
        advisory = {"kind": "status", "name": "buildkite/first-pass", "state": "FAILURE"}
        with mock.patch.dict(pr, {"checks": {"complete": True, "total": 1, "state": "FAILURE", "contexts": [advisory]}}):
            self.assertEqual(updater.reminder_plan(pr, node, eligible, "tamird", maintainers)["action"], "reapprove-amendment")

        for change in ({"importsComplete": False}, {"reviewsComplete": False},
                       {"reviewDismissals": {"complete": False, "items": []}},
                       {"branchHead": "f" * 40}, {"mergeable": "CONFLICTING"}):
            with self.subTest(change=change), mock.patch.dict(pr, change):
                self.assertNotEqual(updater.reminder_plan(pr, node, eligible, "tamird", maintainers)["status"], "due")
        with mock.patch.dict(node["reapproval"], {"diffSha256": "invalid"}):
            invalid = updater.reminder_plan(pr, node, eligible, "tamird", maintainers)
            self.assertIsNone(invalid["publicImportDisposition"]["action"])
            self.assertEqual(invalid["status"], "needs-evidence")
        successor = {**pr["imports"][0], "number": 99999, "head": "f" * 40,
                     "sourceHead": pr["head"], "matchesSourceHead": True, "mergeable": "MERGEABLE"}
        with mock.patch.dict(pr, {"imports": [*pr["imports"], successor]}):
            replaced = updater.reminder_plan(pr, node, eligible, "tamird", maintainers)
            self.assertEqual(replaced["publicImportDisposition"]["scope"], "exact")
            self.assertEqual(replaced["reason"], "current-head-export-present")
        with mock.patch.dict(pr["imports"][0], {"sourceHead": "f" * 40}):
            unrelated = updater.reminder_plan(pr, node, eligible, "tamird", maintainers)
            self.assertEqual(unrelated["publicImportDisposition"]["binding"]["imports"], [])
            self.assertNotIn("#16647", unrelated["body"])
        old = next(item for item in pr["feedback"]["items"] if item.get("kind") == "review"
                   and (item.get("commit") or {}).get("oid") == node["reapproval"]["approvedHead"])
        with mock.patch.dict(old, {"commit": {"oid": "f" * 40}}), mock.patch.dict(pr, {
                "githubReviewDecision": "APPROVED", "reviewDecision": "APPROVED",
                "approvedHead": "f" * 40, "approvedAt": old["submittedAt"]}):
            unrelated_approval = updater.reminder_plan(pr, node, eligible, "tamird", maintainers)
            self.assertIsNone(unrelated_approval["publicImportDisposition"]["action"])
            self.assertFalse(unrelated_approval["publicImportDisposition"]["binding"]["eligible"])
            self.assertEqual(unrelated_approval["reason"], "no-matching-prior-maintainer-approval")
        fresh = {**old, "id": "fresh", "commit": {"oid": pr["head"]},
                 "submittedAt": eligible.isoformat(), "updatedAt": eligible.isoformat(), "body": ""}
        with mock.patch.dict(pr, {"feedback": {**pr["feedback"], "items": [*pr["feedback"]["items"], fresh]}}):
            current = updater.reminder_plan(pr, node, eligible, "tamird", maintainers)
            self.assertEqual(current["reason"], "current-head-approved")
            self.assertTrue(current["publicImportDisposition"]["binding"]["currentApproval"])
            self.assertIn("wait for Copybara", current["publicImportDisposition"]["description"])

    def test_actual_open_earlier_exports_require_source_reapproval(self) -> None:
        fixture = json.loads((Path(__file__).parent / "import-trigger-fixtures.json").read_text())
        maintainers = frozenset({"etienneperot", "lsfriend", "manninglucas"})
        for row in fixture["openExportRows"]:
            pr, node = row["pr"], row["node"]
            now = datetime.fromisoformat(row["observedAt"])
            with self.subTest(number=pr["number"]):
                plan = updater.reminder_plan(pr, node, now, "tamird", maintainers)
                self.assertEqual(plan.get("action"), row["expectedAction"])
                if row["expectedAction"] is None:
                    self.assertNotEqual(plan["status"], "due")
                    continue
                self.assertEqual((plan["status"], plan["approvers"]), ("due", ["EtiennePerot"]))
                self.assertIn("please reapprove the current source head", plan["body"])
                self.assert_commit_links(plan, pr["head"], node["approvedPatch"]["approvedHead"])
                self.assertNotIn("resolve", plan["body"])
                self.assertNotIn("restore", plan["body"])
                self.assertNotIn("preserve", plan["body"].split("The source rebase")[0])
                if pr["number"] == 15929:
                    self.assertLess(now - datetime.fromisoformat(pr["headIntroducedAt"].replace("Z", "+00:00")), timedelta(hours=3))
                for change in ({"importsComplete": False}, {"mergeable": "CONFLICTING"},
                               {"branchHead": "f" * 40}, {"threads": {"complete": True, "unresolved": 1}}):
                    with mock.patch.dict(pr, change):
                        self.assertNotEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["status"], "due")
                successor = {**pr["imports"][0], "number": 99999, "head": "f" * 40,
                             "sourceHead": pr["head"], "matchesSourceHead": True, "mergeable": "MERGEABLE"}
                with mock.patch.dict(pr, {"imports": [*pr["imports"], successor]}):
                    self.assertNotEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["status"], "due")
                review = next(item for item in pr["feedback"]["items"] if item["id"] == node["approvedPatch"]["reviewId"])
                fresh = {**review, "id": "fresh", "commit": {"oid": pr["head"]},
                         "submittedAt": now.isoformat(), "updatedAt": now.isoformat(), "body": ""}
                with mock.patch.dict(pr["feedback"], {"items": [*pr["feedback"]["items"], fresh]}):
                    fresh_plan = updater.reminder_plan(pr, node, now, "tamird", maintainers)
                    if pr["number"] == 15940:
                        self.assertEqual(fresh_plan["action"], "restore-import-label")
                    else:
                        self.assertEqual(fresh_plan["reason"], "current-head-approved")
                for reviewer in ("EtiennePerot", "lsfriend"):
                    for labels in ([], ["ready to pull"]):
                        current_review = {**fresh, "author": {**fresh["author"], "login": reviewer}}
                        with mock.patch.dict(pr, {"githubReviewDecision": "REVIEW_REQUIRED", "labels": labels}), \
                                mock.patch.dict(pr["feedback"], {"items": [*pr["feedback"]["items"], current_review]}):
                            current_plan = updater.reminder_plan(pr, node, now, "tamird", maintainers)
                            self.assertTrue(current_plan["publicImportDisposition"]["binding"]["currentApproval"])
                            if pr["number"] == 15940 and not labels:
                                self.assertEqual((current_plan["action"], current_plan["status"], current_plan["approvers"]),
                                                 ("restore-import-label", "due", [reviewer]))
                                self.assertIn("#16324", current_plan["body"])
                                self.assertNotIn("closed", current_plan["body"])
                            else:
                                self.assertEqual(current_plan["reason"], "current-head-approved")
                                self.assertIsNone(current_plan["publicImportDisposition"]["action"])
                for login, kind in (("outsider", "User"), ("tamird", "User"), ("review-bot", "Bot")):
                    unqualified = {**fresh, "author": {"login": login, "__typename": kind}, "authorAssociation": "NONE"}
                    with mock.patch.dict(pr, {"githubReviewDecision": "REVIEW_REQUIRED"}), \
                            mock.patch.dict(pr["feedback"], {"items": [*pr["feedback"]["items"], unqualified]}):
                        unqualified_plan = updater.reminder_plan(pr, node, now, "tamird", maintainers)
                        self.assertEqual(unqualified_plan["status"], "due")
                        self.assertFalse(unqualified_plan["publicImportDisposition"]["binding"]["currentApproval"])
                sent = {"kind": "comment", "author": {"login": "tamird"}, "body": plan["body"],
                        "createdAt": (now - timedelta(hours=2, minutes=59)).isoformat()}
                with mock.patch.dict(pr["feedback"], {"items": [*pr["feedback"]["items"], sent]}):
                    self.assertEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["reason"], "reminded-within-three-hours")

    def test_reapproval_after_label_removal_does_not_need_a_patch_comparison(self) -> None:
        fixture = json.loads((Path(__file__).parent / "import-trigger-fixtures.json").read_text())
        row = next(row for row in fixture["openExportRows"] if row["pr"]["number"] == 15940)
        pr, node = row["pr"], row["node"]
        old = next(item for item in pr["feedback"]["items"] if item["id"] == node["approvedPatch"]["reviewId"])
        pr["feedback"]["items"].append({**old, "id": "fresh", "body": "", "commit": {"oid": pr["head"]},
                                        "submittedAt": "2026-10-27T21:50:56Z", "updatedAt": "2026-10-27T21:50:56Z"})
        pr["githubReviewDecision"] = "APPROVED"
        now = datetime(2026, 10, 28, 17, tzinfo=timezone.utc)
        def plan(node):
            return updater.reminder_plan(pr, node, now, "tamird", frozenset({"etienneperot"}))

        reminder = plan({})
        self.assertEqual(reminder["action"], "restore-import-label")
        self.assert_commit_links(reminder, pr["head"])
        self.assertTrue(reminder["body"].endswith(f"head={pr['head']} action=restore-import-label -->"))
        # A listed maintainer may only be a CONTRIBUTOR on GitHub (#16551).
        fresh = pr["feedback"]["items"][-1]
        # An author response followed by the same reviewer's current-head
        # approval can leave GitHub's outdated thread unresolved (#16594).
        finding = {"kind": "inline", "threadId": "old", "isResolved": False, "isOutdated": True,
                   "author": fresh["author"], "body": "Use the early return.",
                   "createdAt": "2026-10-27T19:00:00Z", "updatedAt": "2026-10-27T19:00:00Z"}
        answer = {**finding, "author": {"login": "tamird"}, "body": "Applied in the current head.",
                  "createdAt": "2026-10-27T20:00:00Z", "updatedAt": "2026-10-27T20:00:00Z"}
        with mock.patch.dict(pr["threads"], {"complete": True, "unresolved": 1}), \
                mock.patch.dict(pr["feedback"], {"complete": True, "items": [*pr["feedback"]["items"], finding, answer]}):
            self.assertEqual(plan({})["action"], "restore-import-label")
            with mock.patch.dict(finding, {"isOutdated": False}), mock.patch.dict(answer, {"isOutdated": False}):
                self.assertEqual(plan({})["action"], "restore-import-label")
            followup = {"followup": {"actionableComment": {"kind": "review", "head": pr["head"],
                       "commentId": fresh["id"], "url": fresh["url"], "nonblockingReviewUpdatedAt": fresh["updatedAt"]}}}
            with mock.patch.dict(fresh, {"body": "Please add a separate follow-up; it does not block import."}):
                self.assertEqual(plan(followup)["action"], "restore-import-label")
                del followup["followup"]["actionableComment"]["nonblockingReviewUpdatedAt"]
                self.assertEqual(plan(followup)["reason"], "registered-current-author-action")
            for item, changes in [(finding, {"author": {"login": "other"}}),
                                  (finding, {"updatedAt": "2026-10-27T21:55:00Z"}),
                                  (answer, {"body": ""}), (pr["feedback"], {"complete": False}),
                                  (pr["threads"], {"unresolved": 2})]:
                with self.subTest(changes=changes), mock.patch.dict(item, changes):
                    self.assertEqual(plan({})["reason"], "unresolved-or-incomplete-author-threads")
        with mock.patch.dict(fresh, {"authorAssociation": "CONTRIBUTOR"}):
            self.assertEqual(plan({})["action"], "restore-import-label")
            nonmember = updater.reminder_plan(pr, {}, now, "tamird", frozenset())
            self.assertNotEqual(nonmember.get("action"), "restore-import-label")
        with mock.patch.dict(pr, {"githubReviewDecision": "REVIEW_REQUIRED"}):
            self.assertEqual(plan({})["action"], "restore-import-label")
        with mock.patch.dict(pr, {"githubReviewDecision": "CHANGES_REQUESTED"}):
            self.assertNotEqual(plan({})["status"], "due")
        for change in ({"importsComplete": False}, {"labelsComplete": False}, {"labels": ["ready to pull"]},
                       {"labelHistory": {"complete": False, "items": []}}):
            with mock.patch.dict(pr, change):
                self.assertNotEqual(plan({})["status"], "due")
        with mock.patch.dict(pr["labelHistory"]["items"][-1], {"createdAt": "2026-10-28T16:00:00Z"}):
            self.assertNotEqual(plan({})["status"], "due")  # Removal came after approval.
        earlier = pr["imports"][0]
        for status in ("open", "draft", "merged"):
            successor = {**earlier, "number": 99999, "sourceHead": pr["head"], "matchesSourceHead": True, "status": status}
            with mock.patch.dict(pr, {"imports": [earlier, successor]}):
                self.assertNotEqual(plan({})["status"], "due")
        with mock.patch.dict(pr, {"imports": [{**earlier, "status": "merged"}, {**successor, "status": "closed"}]}):
            self.assertEqual(plan(node)["publicImportDisposition"]["action"], "maintainer-import-landed")
            self.assertNotEqual(plan(node)["status"], "due")

    def test_label_recovery_respects_current_approval_author_work_and_cross_action_cooldown(self) -> None:
        row = json.loads((Path(__file__).parent / "import-trigger-fixtures.json").read_text())["rows"][0]
        pr, node = row["pr"], row["node"]
        now = datetime(2026, 10, 27, 19, 50, tzinfo=timezone.utc)
        maintainers = frozenset({"etienneperot"})
        approval = {**next(item for item in pr["feedback"]["items"] if item["id"] == node["approvedPatch"]["reviewId"]),
                    "id": "new-approval", "submittedAt": "2026-10-27T19:49:00Z", "updatedAt": "2026-10-27T19:49:00Z",
                    "commit": {"oid": pr["head"]}, "body": ""}
        pr["feedback"]["items"].append(approval)
        pr["githubReviewDecision"] = "APPROVED"
        # Model an exact-head closed export so subsequent author work does not
        # invalidate an older-patch association before reaching the guard.
        pr["imports"][0].update(sourceHead=pr["head"], matchesSourceHead=True)
        self.assertEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["action"], "restore-import-label")
        for field, value, reason in [
                ("followup", {"actionableComment": {"head": pr["head"], "commentId": "author-task", "url": pr["url"] + "#issuecomment-1"}}, "registered-current-author-action"),
                ("releaseWait", {"head": pr["head"]}, "registered-current-release-wait")]:
            pr["feedback"]["items"].append({"kind": "comment", "id": "author-task", "url": pr["url"] + "#issuecomment-1",
                "body": "Please fix the source", "author": {"login": "maintainer"}, "createdAt": OLD, "updatedAt": OLD})
            with mock.patch.dict(node, {field: value}):
                self.assertEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["reason"], reason)
            pr["feedback"]["items"].pop()
        with mock.patch.dict(pr["threads"], {"unresolved": 1}):
            self.assertEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["reason"], "unresolved-or-incomplete-author-threads")
        rebase = next(item for item in pr["feedback"]["items"] if item.get("body") == "[🤖] Needs rebase.")
        with mock.patch.dict(rebase, {"updatedAt": now.isoformat()}):
            self.assertEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["reason"],
                             "rebase-request-not-yet-followed-by-source-update")
        pr["feedback"]["items"].append({"kind": "comment", "body": "<!-- codex-reapproval-reminder:v1 head=older -->",
            "author": {"login": "tamird"}, "createdAt": (now - timedelta(hours=2, minutes=59)).isoformat()})
        self.assertEqual(updater.reminder_plan(pr, node, now, "tamird", maintainers)["reason"], "reminded-within-three-hours")

    def test_amendment_probe_cannot_post_new_label_recovery_with_stale_exports(self) -> None:
        self.raw["reviewDecision"] = "APPROVED"
        self.raw["reviews"]["nodes"] = [{**self.review, "commit": {"oid": f"{8:040x}"}, "submittedAt": LATER}]
        self.raw["labelHistory"]["nodes"] = [
            {"__typename": kind, "id": kind, "createdAt": stamp, "actor": {"login": "maintainer"},
             "label": {"name": "ready to pull"}}
            for kind, stamp in [("LabeledEvent", OLD), ("UnlabeledEvent", LATER)]]
        source = retained(self.raw, [linked(imported(108, 8, "CLOSED"), 8)])
        source["labels"] = ["ready to pull"]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "github-status.json").write_text(json.dumps({"checkedAt": self.now.isoformat(), "prs": [source]}))
            registry = {"meta": {"repo": "google/gvisor", "owner": "tamird"}, "nodes": [self.node]}
            with mock.patch.multiple(updater, ROOT=root, REGISTRY=registry), \
                    mock.patch.object(updater, "fetch_maintainers", return_value=(self.maintainers, self.maintainers, {})), \
                    mock.patch.object(updater, "fetch_numbers", return_value={7: self.raw}) as fetch, \
                    mock.patch.object(updater.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "tamird\n", "")) as calls, \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                updater.reapproval_reminders(post=True)
            self.assertEqual(json.loads(output.getvalue().splitlines()[-1])["reason"],
                             "import-trigger-changed-needs-fresh-lineage")
            fetch.assert_called_once_with([7], timeline=False, repo="google/gvisor", team_details=False)
            self.assertEqual(calls.call_args.args[0], ["gh", "api", "user", "--jq", ".login"])
            self.assertEqual(calls.call_count, 1)

    def test_native_merge_reminders_preserve_history_without_new_exports(self) -> None:
        source = retained(self.raw, [linked(imported(107, 7, "CLOSED"), 7)])
        registry = {"meta": {"repo": "google/gvisor", "repositories": {"google/gvisor": "none"}}, "nodes": []}
        with mock.patch.object(updater, "REGISTRY", registry), mock.patch.object(updater, "fetch_numbers") as fetch:
            self.assertEqual(updater.refresh_reminder_imports(self.raw, source), source["imports"])
        fetch.assert_not_called()

    def test_reminder_export_refresh_discovers_exact_successor(self) -> None:
        old = linked(imported(107, 7, "CLOSED"), 7)
        source = retained(self.raw, [old])
        successor = imported(108, 8)
        successor["body"] = successor["body"].replace("/pull/8 from tamird:topic-8", "/pull/7 from tamird:topic-7")
        self.raw["timelineItems"]["nodes"] = [{"source": successor}]
        registry = {"meta": {"repo": "google/gvisor", "repositories": {"google/gvisor": "copybara"}}, "nodes": []}
        with mock.patch.object(updater, "REGISTRY", registry), \
                mock.patch.object(updater, "fetch_numbers", return_value={107: imported(107, 7, "CLOSED"), 108: successor}) as fetch:
            result = updater.refresh_reminder_imports(self.raw, source)
        self.assertEqual([(item["number"], item["matchesSourceHead"]) for item in result], [(107, False), (108, True)])
        fetch.assert_called_once_with([107, 108], timeline=False, repo="google/gvisor", team_details=False)

    def test_any_active_current_approver_can_restore_the_label(self) -> None:
        fixture = json.loads((Path(__file__).parent / "import-trigger-fixtures.json").read_text())
        pr = next(row["pr"] for row in fixture["rows"] if row["pr"]["number"] == 16234)
        original = next(row for row in pr["feedback"]["items"] if row.get("state") == "APPROVED" and row["commit"]["oid"] == pr["head"])
        original["author"] = {"login": "manninglucas", "__typename": "User"}
        original["submittedAt"] = original["updatedAt"] = "2026-11-07T21:00:00Z"
        later = {**original, "id": "later-approval", "author": {"login": "away", "__typename": "User"},
                 "submittedAt": "2026-11-07T23:00:00Z", "updatedAt": "2026-11-07T23:00:00Z"}
        pr["feedback"]["items"].append(later)
        now = datetime(2026, 11, 10, 19, tzinfo=timezone.utc)
        roster = frozenset({"manninglucas", "away"})
        plan = updater.reminder_plan(pr, {}, now, "tamird", roster, active_reviewers=frozenset({"manninglucas"}))
        self.assertEqual((plan.get("action"), plan.get("approvers")), ("restore-import-label", ["manninglucas"]))
        self.assertEqual(updater.reminder_plan(pr, {}, now, "tamird", roster, active_reviewers=frozenset())["reason"], "approver-on-hiatus")

    def test_governance_separates_approval_from_new_requests(self) -> None:
        pr = retained(self.raw)
        self.assertEqual(updater.reminder_plan(pr, self.node, self.now, "tamird", self.maintainers,
                                              active_reviewers=frozenset({"another-maintainer"}))["reason"], "approver-on-hiatus")
        for association in ("NONE", "CONTRIBUTOR", "COLLABORATOR", "MEMBER", "OWNER"):
            with self.subTest(association=association):
                self.review.update(commit={"oid": f"{8:040x}"}, submittedAt=LATER, authorAssociation=association)
                self.raw["reviewDecision"] = "APPROVED"
                normalized = updater.normalize(self.raw)
                outside = updater.with_maintainer_reviewers(normalized, frozenset())
                self.assertEqual((outside["githubReviewDecision"], outside["reviewDecision"], outside["approvedHead"]),
                                 ("APPROVED", "REVIEW_REQUIRED", None))
                current = updater.with_maintainer_reviewers(normalized, self.maintainers)
                self.assertEqual((current["reviewDecision"], current["approvedHead"]), ("APPROVED", current["head"]))

    def test_canonical_roster_controls_approval_regardless_of_repository_association(self) -> None:
        for login, association in [("nybidari", "CONTRIBUTOR"), ("aaltinaydev", "NONE")]:
            with self.subTest(login=login):
                self.review["author"] = {"login": login, "__typename": "User"}
                self.review["authorAssociation"] = association
                self.assertEqual(self.plan()["approvers"], [login])
        self.review.update(state="APPROVED", submittedAt=LATER, commit={"oid": f"{8:040x}"})
        self.assertEqual(self.plan()["reason"], "current-head-approved")
        self.review["author"] = {"login": "outside-roster", "__typename": "User"}
        for association in ["CONTRIBUTOR", "NONE", "MEMBER", "OWNER", "COLLABORATOR"]:
            self.review["authorAssociation"] = association
            self.assertEqual(self.plan()["reason"], "no-prior-approval")

    def test_generated_roster_excludes_emeritus_and_rejects_malformed_rows(self) -> None:
        text = ("<!-- Generated from governance/maintainers.yaml by\n"
                "     //governance/tools/maintainers:maintainers_gen; do not edit directly. -->\n\n"
                "Name | GitHub ID | Company/Organization\n"
                "---- | --------- | --------------------\n"
                "Nayana Bidari | [@nybidari](https://github.com/nybidari) | Google\n"
                "Etienne Perot | [@EtiennePerot](https://github.com/etienneperot) | Google\n"
                "\n## Emeritus Maintainers\n"
                "Adin Scannell | [@amscanne](https://github.com/amscanne) | 2023-03-03\n")
        self.assertEqual(updater.maintainer_logins(text), frozenset({"nybidari", "etienneperot"}))
        for malformed in (text.replace("https://github.com/nybidari", "https://github.com/outsider"),
                          text.replace("## Emeritus Maintainers", "## Former maintainers"),
                          text.replace("Nayana Bidari |", "Nayana Bidari ")):
            with self.subTest(text=malformed), self.assertRaises(ValueError):
                updater.maintainer_logins(malformed)
        with mock.patch.object(updater, "graphql", return_value={"repository": {"object": {"oid": "a" * 40, "text": text}}}):
            self.assertEqual(updater.fetch_maintainers(), frozenset({"nybidari", "etienneperot"}))

    def test_business_hours_follow_pacific_dst_and_weekdays(self) -> None:
        for stamp, due in [("2026-10-22T15:59:59+00:00", False), ("2026-10-22T16:00:00+00:00", True),
                           ("2026-10-23T00:00:00+00:00", False), ("2026-10-24T16:00:00+00:00", False),
                           ("2026-11-02T16:59:59+00:00", False), ("2026-11-02T17:00:00+00:00", True)]:
            with self.subTest(stamp=stamp):
                self.assertEqual(self.plan(datetime.fromisoformat(stamp))["status"] == "due", due)
        with self.assertRaisesRegex(ValueError, "timezone"):
            self.plan(datetime(2026, 10, 22, 16, 30))

    def test_exact_amendment_and_maintainer_binding(self) -> None:
        old = "7" * 40
        self.review["commit"]["oid"] = old
        self.node["reapproval"]["approvedHead"] = old
        plan = self.plan()
        self.assertEqual((plan["approvedHead"], plan["head"], plan["approvers"]),
                         (old, f"{8:040x}", ["maintainer"]))
        self.assertIn("🚨 @maintainer", plan["body"])
        self.assert_commit_links(plan, plan["head"], plan["approvedHead"])
        self.assertIn("Posted by Codex on behalf of @tamird.", plan["body"])
        for key, value in [("head", "a" * 40), ("approvedHead", "a" * 40), ("diffSha256", "bad")]:
            with self.subTest(key=key), mock.patch.dict(self.node["reapproval"], {key: value}):
                self.assertNotEqual(self.plan()["status"], "due")
        with mock.patch.dict(self.node, {"reapproval": {}}):
            self.assertEqual(self.plan()["status"], "needs-evidence")
        with mock.patch.dict(self.node, {"approvedPatch": {"head": f"{8:040x}"}}):
            self.assertEqual(self.plan()["status"], "needs-evidence")
        for author, association in [({"login": "tamird", "__typename": "User"}, "OWNER"),
                                    ({"login": "bot", "__typename": "Bot"}, "MEMBER"),
                                    ({"login": "outsider", "__typename": "User"}, "NONE")]:
            with self.subTest(author=author), mock.patch.dict(self.review, {"author": author, "authorAssociation": association}):
                self.assertNotEqual(self.plan()["status"], "due")

    def test_earlier_export_needs_current_source_reapproval_but_landed_patch_does_not(self) -> None:
        old, head = f"{7:040x}", f"{8:040x}"
        patch = {"method": "stable-patch-id", "head": head, "approvedHead": old,
                 "reviewId": self.review["id"], "reviewer": "maintainer", "submittedAt": OLD,
                 "verifiedAt": LATER, "oldPatchId": "a" * 40, "newPatchId": "a" * 40}
        export = linked(imported(107, 7), 7)
        pr = retained(self.raw, [export])
        pr.update(headIntroducedAt=LATER, headCommittedAt=LATER)
        self.node["approvedPatch"] = patch
        plan = updater.reminder_plan(pr, self.node, self.now, "tamird", self.maintainers)
        self.assertEqual((plan["status"], plan["action"]), ("due", "reapprove-amendment"))
        self.assertIn(export["url"], plan["body"])
        export["mergeable"] = "CONFLICTING"
        plan = updater.reminder_plan(pr, self.node, self.now, "tamird", self.maintainers)
        self.assertEqual(plan["status"], "due")
        self.assertEqual(plan["publicImportDisposition"]["action"], "maintainer-reapproval")
        export["status"] = "closed"
        plan = updater.reminder_plan(pr, self.node, self.now, "tamird", self.maintainers)
        self.assertEqual(plan["reason"], "reviewed-patch-preserving-rebase")
        self.assertEqual(plan["publicImportDisposition"]["action"], "maintainer-reimport")
        replacement = linked(imported(108, 8), 8)
        pr["imports"].append(replacement)
        disposition = updater.reminder_plan(pr, self.node, self.now, "tamird", self.maintainers)["publicImportDisposition"]
        self.assertEqual((disposition["scope"], disposition["state"], disposition["action"]), ("exact", "open", None))
        self.assertEqual([item["number"] for item in disposition["binding"]["imports"]], [108])
        pr["imports"].pop()
        export["status"] = "open"
        export["sourceHead"] = "f" * 40
        self.assertEqual(updater.reminder_plan(pr, self.node, self.now, "tamird", self.maintainers)["reason"],
                         "reviewed-patch-preserving-rebase")
        landing = {"method": "merge-tree-identical", "head": head, "upstreamHead": "d" * 40,
                   "upstreamTree": "e" * 40, "replayedTree": "e" * 40, "verifiedAt": LATER,
                   "evidence": [export["url"]]}
        self.node["landedPatch"] = landing
        self.assertEqual(self.plan()["reason"], "patch-already-on-master")
        landing["head"] = old
        self.assertEqual(self.plan()["reason"], "reviewed-patch-preserving-rebase")

    def test_current_approval_changes_requested_draft_and_closed_stop_reminders(self) -> None:
        for state, reason in [("APPROVED", "current-head-approved"),
                              ("CHANGES_REQUESTED", "current-head-needs-source-work")]:
            current = {**self.review, "id": "new-review", "state": state, "submittedAt": LATER,
                       "author": {"login": "another-maintainer", "__typename": "User"},
                       "commit": {"oid": f"{8:040x}"}}
            with mock.patch.dict(self.raw["reviews"], {"nodes": [self.review, current]}):
                self.assertEqual(self.plan()["reason"], reason)
                current["author"] = {"login": "outsider", "__typename": "User"}
                current["authorAssociation"] = "NONE"
                self.assertEqual(self.plan()["status"], "due")
        for change in [{"isDraft": True}, {"state": "CLOSED"}, {"author": {"login": "other"}},
                       {"repository": {"nameWithOwner": "tamird/gvisor"}}]:
            with self.subTest(change=change), mock.patch.dict(self.raw, change):
                self.assertNotEqual(self.plan()["status"], "due")

    def test_reminder_only_rebase_proof_preserves_dismissed_review(self) -> None:
        self.review["state"] = "DISMISSED"
        self.raw["reviewDismissals"]["nodes"] = [
            {"id": "dismissal", "createdAt": LATER, "previousReviewState": "APPROVED", "review": {"id": "approval-7"}}]
        self.node["reapproval"]["kind"] = "patch-preserving-rebase"
        self.assertEqual(self.plan()["reason"], "reviewed-patch-preserving-rebase")
        self.assertEqual(self.review["state"], "DISMISSED")
        self.assertNotIn("approvedPatch", self.node)
        for key, value in [("head", "a" * 40), ("approvedHead", "bad"),
                           ("diffSha256", "bad"), ("kind", "unreviewed-rebase")]:
            with self.subTest(key=key), mock.patch.dict(self.node["reapproval"], {key: value}):
                self.assertEqual(self.plan()["status"], "needs-evidence")

    def test_outside_hours_retains_amendment_and_unknown_evidence_classification(self) -> None:
        early = datetime(2026, 10, 22, 15, 30, tzinfo=timezone.utc)
        planned = self.plan(early)
        self.assertEqual(planned["status"], "deferred")
        self.assertIn("Copybara may still import", planned["body"])
        with mock.patch.dict(self.node, {"reapproval": {}}):
            self.assertEqual(self.plan(early)["status"], "needs-evidence")

    def test_conflicts_and_unknown_mergeability_defer_reminders(self) -> None:
        for value, reason in [("CONFLICTING", "source-conflicted"), ("UNKNOWN", "mergeability-unknown"),
                              (None, "mergeability-unknown")]:
            with self.subTest(mergeable=value), mock.patch.dict(self.raw, {"mergeable": value}):
                self.assertEqual((self.plan()["status"], self.plan()["reason"]), ("deferred", reason))
        self.raw["headRef"] = {"name": self.raw["headRefName"], "target": {"oid": "b" * 40}}
        self.assertEqual(self.plan()["reason"], "source-branch-differs-from-pr")
        self.raw["headRef"]["target"]["oid"] = self.raw["headRefOid"]
        self.assertEqual(self.plan()["status"], "due")

    def test_one_exact_current_approval_clears_alarm_despite_review_requests(self) -> None:
        # This alarm concerns stale approved bytes, not aggregate merge readiness.
        self.raw["reviews"]["nodes"] = [{**self.review, "submittedAt": LATER, "commit": {"oid": f"{8:040x}"}}]
        self.raw["reviewDecision"] = "REVIEW_REQUIRED"
        self.raw["reviewRequests"]["nodes"] = [{"requestedReviewer": {"__typename": "User", "login": "maintainer"}}]
        self.assertEqual(self.plan()["reason"], "current-head-approved")
        self.raw["headHistory"]["nodes"] = [
            {"createdAt": "2000-01-03T00:00:00Z", "afterCommit": {"oid": f"{8:040x}"}}]
        self.assertNotEqual(self.plan().get("reason"), "current-head-approved")

    def test_dismissed_approval_requires_original_state_evidence(self) -> None:
        self.review["state"] = "DISMISSED"
        self.assertNotEqual(self.plan()["status"], "due")
        self.raw["reviewDismissals"]["nodes"] = [
            {"id": "dismissal", "createdAt": LATER, "previousReviewState": "APPROVED", "review": {"id": "approval-7"}}]
        self.assertEqual(self.plan()["status"], "due")
        self.raw["reviewDismissals"]["nodes"][0]["previousReviewState"] = "CHANGES_REQUESTED"
        self.assertNotEqual(self.plan()["status"], "due")
        self.raw["reviewDismissals"]["pageInfo"]["hasPreviousPage"] = True
        self.assertEqual(self.plan()["reason"], "incomplete-review-or-comment-history")

    def test_comment_history_deduplicates_three_hours_including_head_changes(self) -> None:
        self.now = datetime(2026, 10, 22, 20, 30, tzinfo=timezone.utc)
        comment = {"kind": "comment", "author": {"login": "tamird", "__typename": "User"},
                   "createdAt": "2026-10-22T17:31:00Z", "body": self.plan()["body"]}
        self.raw["comments"]["nodes"] = [comment]
        for stamp in ("2026-10-22T17:31:00Z", "2026-10-22T17:30:01Z"):
            with self.subTest(stamp=stamp):
                comment["createdAt"] = stamp
                self.assertEqual(self.plan()["reason"], "reminded-within-three-hours")
        comment["body"] = comment["body"].replace(f"head={8:040x}", "head=" + "e" * 40)
        self.assertEqual(self.plan()["reason"], "reminded-within-three-hours")
        comment["createdAt"] = "2026-10-22T17:30:00Z"
        self.assertEqual(self.plan()["status"], "due")
        self.raw["comments"]["pageInfo"]["hasPreviousPage"] = True
        self.assertEqual(self.plan()["status"], "due")  # History covers the full three-hour window.
        comment["createdAt"] = "2026-10-22T17:31:00Z"
        self.assertEqual(self.plan()["reason"], "incomplete-reminder-window")

    def test_reminder_query_omits_only_scope_restricted_team_details(self) -> None:
        with mock.patch.object(updater, "graphql", return_value={"repository": {"p7": self.raw}}) as query:
            updater.fetch_numbers([7], timeline=False)
            full = query.call_args.args[0]
            updater.fetch_numbers([7], timeline=False, team_details=False)
            public = query.call_args.args[0]
        self.assertIn("... on Team { name slug }", full)
        self.assertNotIn("... on Team", public)
        self.assertEqual(public, full.replace(" ... on Team { name slug }", ""))

    def test_post_uses_fresh_state_and_never_retries_an_ambiguous_write(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "github-status.json").write_text(json.dumps({"checkedAt": self.now.isoformat(), "prs": [retained(self.raw)]}))
            registry = {"meta": {"repo": "google/gvisor", "owner": "tamird"}, "nodes": [self.node]}
            comments = []

            def run(args: list[str], **kwargs) -> subprocess.CompletedProcess:
                if args == ["gh", "api", "user", "--jq", ".login"]:
                    return subprocess.CompletedProcess(args, 0, "tamird\n", "")
                self.assertEqual(args[:4], ["gh", "api", "--method", "POST"])
                body = json.loads(kwargs["input"])["body"]
                comments.append(body)
                return subprocess.CompletedProcess(args, 0, json.dumps({"body": body, "user": {"login": "tamird"},
                        "html_url": "https://github.com/google/gvisor/pull/7#issuecomment-1", "created_at": self.now.isoformat()}), "")

            registry_file = root / "registry.json"
            registry_file.write_text(json.dumps(registry))
            registry, oid = updater.load_registry(registry_file)
            with mock.patch.multiple(updater, ROOT=root, REGISTRY=registry, REGISTRY_OID=oid), \
                    mock.patch.object(updater, "registry_is_published", return_value=False) as published, \
                    mock.patch.object(updater, "fetch_maintainers", return_value=(self.maintainers, self.maintainers, {})), \
                    mock.patch.object(updater, "datetime") as clock, \
                    mock.patch.object(updater, "fetch_numbers", return_value={7: self.raw}) as fetch, \
                    mock.patch.object(updater.subprocess, "run", side_effect=run) as transport:
                clock.now.return_value = self.now
                updater.reapproval_reminders(post=True)
                published.assert_called_once_with(oid)
                self.assertEqual(comments, [])
                fetch.reset_mock()
                published.return_value = True
                updater.reapproval_reminders(post=True)
                self.assertEqual(fetch.call_args_list, [
                    mock.call([7], timeline=False, repo="google/gvisor", team_details=False),
                    mock.call([7], timeline=False, repo="google/gvisor", team_details=False)])
                self.assertEqual(len(comments), 1)
                self.raw["reviews"]["nodes"] = [{**self.review, "commit": {"oid": f"{8:040x}"}}]
                updater.reapproval_reminders(post=True)
                self.assertEqual(len(comments), 1)
                self.raw["reviews"]["nodes"] = [self.review]
                self.raw["headRefOid"] = "a" * 40
                self.raw["commits"]["nodes"][0]["commit"]["oid"] = "a" * 40
                updater.reapproval_reminders(post=True)
                self.assertEqual(len(comments), 1)
                self.raw["headRefOid"] = f"{8:040x}"
                self.raw["commits"]["nodes"][0]["commit"]["oid"] = f"{8:040x}"
                self.raw["mergeable"] = "CONFLICTING"
                updater.reapproval_reminders(post=True)
                self.assertEqual(len(comments), 1)
                self.raw["mergeable"] = "UNKNOWN"
                unresolved = {key: self.raw[key] for key in
                              ("number", "headRefOid", "baseRef", "state", "mergeable")}
                with mock.patch.object(updater, "requests", 0), \
                        mock.patch.object(updater, "graphql", return_value={"repository": {"p7": unresolved}}) as query:
                    updater.reapproval_reminders(post=True)
                    query.assert_called_once()
                    self.assertEqual(len(comments), 1)
                    unresolved["headRefOid"] = "a" * 40
                    with self.assertRaisesRegex(RuntimeError, "changed during mergeability recheck"):
                        updater.reapproval_reminders(post=True)
                    self.assertEqual(len(comments), 1)
                    unresolved.update(headRefOid=f"{8:040x}", mergeable="MERGEABLE")
                    updater.reapproval_reminders(post=True)
                    self.assertEqual(len(comments), 2)
                transport.side_effect = [subprocess.CompletedProcess([], 0, "tamird\n", ""),
                                         subprocess.TimeoutExpired("gh", 60)]
                calls = transport.call_count
                with self.assertRaises(subprocess.TimeoutExpired):
                    updater.reapproval_reminders(post=True)
                self.assertEqual(transport.call_count - calls, 2)
                transport.side_effect = [subprocess.CompletedProcess([], 0, "tamird\n", ""),
                                         subprocess.CalledProcessError(1, "gh", stderr="permission denied (HTTP 403)")]
                calls = transport.call_count
                with self.assertRaisesRegex(RuntimeError, r"permission denied \(HTTP 403\); not retried"):
                    updater.reapproval_reminders(post=True)
                self.assertEqual(transport.call_count - calls, 2)

    def test_lightweight_reminder_probe_keeps_only_same_head_import_inventory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = retained(self.raw, [linked(imported(108, 8), 8)])
            snapshot = {"checkedAt": self.now.isoformat(), "prs": [source]}
            (root / "github-status.json").write_text(json.dumps(snapshot))
            registry = {"meta": {"repo": "google/gvisor", "owner": "tamird"}, "nodes": [self.node]}
            with mock.patch.multiple(updater, ROOT=root, REGISTRY=registry), \
                    mock.patch.object(updater, "fetch_maintainers", return_value=(self.maintainers, self.maintainers, {})), \
                    mock.patch.object(updater, "fetch_numbers", return_value={7: self.raw}), \
                    mock.patch.object(updater, "reminder_plan", wraps=updater.reminder_plan) as planner, \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as output:
                updater.reapproval_reminders()
                current = planner.call_args.args[0]
                self.assertEqual(current["imports"], source["imports"])
                self.assertEqual(current["importsComplete"], source["importsComplete"])
                result = json.loads(output.getvalue().splitlines()[-1])
                self.assertEqual(result["importSnapshotAt"], snapshot["checkedAt"])
                self.raw["headRefOid"] = "a" * 40
                self.raw["commits"]["nodes"][0]["commit"]["oid"] = "a" * 40
                updater.reapproval_reminders()
                self.assertFalse(planner.call_args.args[0].get("importsComplete"))
                result = json.loads(output.getvalue().splitlines()[-1])
                self.assertIsNone(result["importSnapshotAt"])


class ReviewFileInputsTest(unittest.TestCase):
    def test_file_changes_keep_head_and_pagination_separate_from_paths(self) -> None:
        raw = raw_pr(17641)
        raw["files"] = {"pageInfo": {"hasNextPage": False}, "nodes": [
            {"path": "tools/backport.patch", "additions": 0, "deletions": 170, "changeType": "DELETED"}]}
        result = updater.normalize(raw)
        self.assertEqual(result["files"], ["tools/backport.patch"])
        self.assertEqual(result["fileChanges"], {"head": raw["headRefOid"], "complete": True,
                                                 "items": raw["files"]["nodes"]})
        raw["files"]["pageInfo"]["hasNextPage"] = True
        self.assertFalse(updater.normalize(raw)["fileChanges"]["complete"])
        raw["files"]["nodes"] = [{"path": "old-format.go"}]
        self.assertNotIn("fileChanges", updater.normalize(raw))


if __name__ == "__main__":
    unittest.main()
