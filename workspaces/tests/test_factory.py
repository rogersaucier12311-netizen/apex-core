"""Tests for the workspace factory (WF2-05, Batch 2).

Stdlib only. Run from the repo root
(``~/workspace/github-apex-core``)::

    python3 -m unittest discover -s workspaces/tests -v

Every test uses a fresh temporary root, so no test touches the
repo's real state. Time is fixed via the ``now`` argument.
"""

import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
APEX_DIR = os.path.abspath(os.path.join(HERE, "..", ".."))
sys.path.insert(0, APEX_DIR)

from workspaces import factory, registry, workers  # noqa: E402
from workspaces.registry import WorkforceDB  # noqa: E402

NOW = "2026-12-08T19:00:00+00:00"


def _root(test_case):
    tmp = tempfile.TemporaryDirectory()
    test_case.addCleanup(tmp.cleanup)
    return os.path.join(tmp.name, "wsroot")


def _worker_registry(root):
    return os.path.join(root, "registry", "workers.json")


def _register(test_case, root, worker_id, role, status="active"):
    return workers.register_worker(
        _worker_registry(root), worker_id, role,
        created_by="test", status=status, now=NOW)


def _spec(**overrides):
    spec = {
        "name": "batch2-gateway",
        "kind": "lab",
        "lanes": ["gateway"],
        "members": [{"worker_id": "wf2-01", "role": "W-GW-HTTP"}],
    }
    spec.update(overrides)
    return spec


class TestFactoryHappyPath(unittest.TestCase):
    def test_lab_workspace_created(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        manifest = factory.create_workspace(
            root, _spec(), worker_registry_path=_worker_registry(root),
            now=NOW)
        ws = os.path.join(root, "batch2-gateway")
        self.assertEqual(manifest["name"], "batch2-gateway")
        self.assertEqual(manifest["kind"], "lab")
        self.assertEqual(manifest["created_at"], NOW)
        self.assertEqual(manifest["created_by"], "coordinator")
        self.assertEqual(manifest["members"][0]["worker_id"], "wf2-01")
        self.assertEqual(manifest["members"][0]["role"], "W-GW-HTTP")
        self.assertEqual(manifest["members"][0]["status"], "active")
        # Layout: per-team dir, shared, inbox/outbox, membership log.
        self.assertTrue(os.path.isdir(
            os.path.join(ws, "teams", "batch2-gateway-gateway")))
        self.assertTrue(os.path.isdir(os.path.join(ws, "shared")))
        self.assertTrue(os.path.isdir(os.path.join(ws, "inbox")))
        self.assertTrue(os.path.isdir(os.path.join(ws, "outbox")))
        self.assertTrue(os.path.isfile(
            os.path.join(ws, "membership.jsonl")))
        self.assertTrue(os.path.isfile(
            os.path.join(ws, "manifest.json")))
        # Manifest on disk matches the returned manifest.
        with open(os.path.join(ws, "manifest.json")) as fh:
            self.assertEqual(json.load(fh), manifest)
        # Sandbox created with the workspace.
        self.assertTrue(os.path.isdir(os.path.join(ws, "sandbox", "runs")))
        self.assertTrue(os.path.isfile(
            os.path.join(ws, "sandbox", "runs.jsonl")))

    def test_review_workspace_layout(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-SEC")
        manifest = factory.create_workspace(
            root, _spec(name="review-a", kind="review",
                        lanes=["gateway"],
                        members=[{"worker_id": "wf2-01",
                                  "role": "W-GW-SEC"}]),
            worker_registry_path=_worker_registry(root), now=NOW)
        ws = os.path.join(root, "review-a")
        self.assertEqual(manifest["kind"], "review")
        self.assertTrue(os.path.isdir(os.path.join(ws, "cases")))
        self.assertTrue(os.path.isdir(os.path.join(ws, "findings")))
        # Restricted sub-workspace exists for review workspaces.
        self.assertTrue(os.path.isdir(os.path.join(ws, "sub")))

    def test_registry_json_beside_root(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        factory.create_workspace(
            root, _spec(), worker_registry_path=_worker_registry(root),
            now=NOW)
        reg_path = registry.registry_path_for(root)
        self.assertEqual(
            reg_path,
            os.path.join(os.path.dirname(root), "wsroot.registry.json"))
        with open(reg_path) as fh:
            data = json.load(fh)
        self.assertIn("batch2-gateway", data)
        self.assertEqual(data["batch2-gateway"]["kind"], "lab")
        self.assertEqual(data["batch2-gateway"]["created_at"], NOW)
        # Registry helpers agree with the file.
        self.assertEqual(
            registry.get_workspace_record(root, "batch2-gateway")["kind"],
            "lab")
        self.assertEqual(
            [r["name"] for r in registry.list_workspace_records(root)],
            ["batch2-gateway"])

    def test_wf_tables_populated(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        factory.create_workspace(
            root, _spec(), worker_registry_path=_worker_registry(root),
            now=NOW)
        db = WorkforceDB(os.path.join(
            root, "batch2-gateway", "registry", "workforce.db"))
        self.assertEqual(db.schema_version(), "workforce-1")
        teams = db.list_teams()
        self.assertEqual(len(teams), 1)
        self.assertEqual(teams[0]["team_id"], "batch2-gateway-gateway")
        self.assertEqual(teams[0]["lane"], "gateway")
        self.assertEqual(teams[0]["workstream_id"], "WORKFORCE")
        memberships = db.list_memberships()
        self.assertEqual(len(memberships), 1)
        self.assertEqual(memberships[0]["agent_id"], "wf2-01")
        self.assertEqual(memberships[0]["status"], "active")
        clearances = db.list_clearances(agent_id="wf2-01")
        granted = {(c["clearance"], c["scope"]) for c in clearances}
        self.assertIn(("lab.enter", "*"), granted)
        self.assertIn(("lab.team.batch2-gateway-gateway",
                       "batch2-gateway-gateway"), granted)

    def test_explicit_teams_and_subteam(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        _register(self, root, "wf2-02", "W-GW-SEC")
        spec = _spec(teams=[
            {"team_id": "gw-a", "name": "Gateway A", "lane": "gateway",
             "workstream_id": "AGIOS_CORE"},
            {"team_id": "gw-a-sec", "name": "Gateway A Sec",
             "lane": "gateway", "workstream_id": "AGIOS_CORE",
             "parent_team_id": "gw-a"},
        ], members=[
            {"worker_id": "wf2-01", "role": "W-GW-HTTP",
             "team_id": "gw-a"},
            {"worker_id": "wf2-02", "role": "W-GW-SEC",
             "team_id": "gw-a-sec"},
        ])
        factory.create_workspace(
            root, spec, worker_registry_path=_worker_registry(root),
            now=NOW)
        ws = os.path.join(root, "batch2-gateway")
        self.assertTrue(os.path.isdir(os.path.join(ws, "teams", "gw-a")))
        self.assertTrue(os.path.isdir(
            os.path.join(ws, "teams", "gw-a-sec")))
        db = WorkforceDB(os.path.join(ws, "registry", "workforce.db"))
        sub = db.get_team("gw-a-sec")
        self.assertEqual(sub["parent_team_id"], "gw-a")

    def test_member_default_team_is_role_lane_team(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-TRI")
        manifest = factory.create_workspace(
            root, _spec(lanes=["research"],
                        members=[{"worker_id": "wf2-01",
                                  "role": "W-TRI"}]),
            worker_registry_path=_worker_registry(root), now=NOW)
        self.assertEqual(manifest["members"][0]["team_id"],
                         "batch2-gateway-research")


class TestFactoryRefusals(unittest.TestCase):
    def test_duplicate_name_refused_and_nothing_created(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        factory.create_workspace(
            root, _spec(), worker_registry_path=_worker_registry(root),
            now=NOW)
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, _spec(), worker_registry_path=_worker_registry(root),
                now=NOW)
        # Registry still holds exactly one record.
        self.assertEqual(
            len(registry.list_workspace_records(root)), 1)

    def test_existing_directory_without_registry_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        os.makedirs(os.path.join(root, "batch2-gateway"))
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, _spec(), worker_registry_path=_worker_registry(root),
                now=NOW)

    def test_unregistered_member_refused(self):
        root = _root(self)
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, _spec(),
                worker_registry_path=_worker_registry(root), now=NOW)
        self.assertFalse(os.path.exists(os.path.join(root, "batch2-gateway")))
        self.assertEqual(registry.list_workspace_records(root), [])

    def test_standby_member_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP", status="standby")
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, _spec(),
                worker_registry_path=_worker_registry(root), now=NOW)

    def test_role_mismatch_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-SEC")
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, _spec(),
                worker_registry_path=_worker_registry(root), now=NOW)

    def test_unknown_role_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        spec = _spec(members=[{"worker_id": "wf2-01",
                               "role": "W-NOPE"}])
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, spec, worker_registry_path=_worker_registry(root),
                now=NOW)

    def test_clearance_for_unregistered_worker_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        spec = _spec(clearances=[
            {"agent_id": "ghost", "clearance": "review.enter",
             "scope": "*"}])
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, spec, worker_registry_path=_worker_registry(root),
                now=NOW)
        self.assertFalse(os.path.exists(os.path.join(root, "batch2-gateway")))

    def test_unknown_kind_lane_workstream_clearance_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        for bad in ({"kind": "sandbox"},
                    {"lanes": ["nope"]},
                    {"lanes": []},
                    {"teams": [{"team_id": "t", "lane": "gateway",
                                "workstream_id": "NOPE"}]},
                    {"clearances": [{"agent_id": "wf2-01",
                                     "clearance": "root.all",
                                     "scope": "*"}]}):
            with self.assertRaises(ValueError, msg=str(bad)):
                factory.create_workspace(
                    root, _spec(**bad),
                    worker_registry_path=_worker_registry(root), now=NOW)

    def test_member_unknown_team_refused(self):
        root = _root(self)
        _register(self, root, "wf2-01", "W-GW-HTTP")
        spec = _spec(members=[{"worker_id": "wf2-01",
                               "role": "W-GW-HTTP", "team_id": "nope"}])
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, spec, worker_registry_path=_worker_registry(root),
                now=NOW)

    def test_member_role_lane_without_team_refused(self):
        # Role lane "research" but the workspace only has a gateway team.
        root = _root(self)
        _register(self, root, "wf2-01", "W-TRI")
        spec = _spec(lanes=["gateway"], teams=[
            {"team_id": "gw", "lane": "gateway",
             "workstream_id": "AGIOS_CORE"}],
            members=[{"worker_id": "wf2-01", "role": "W-TRI"}])
        with self.assertRaises(ValueError):
            factory.create_workspace(
                root, spec, worker_registry_path=_worker_registry(root),
                now=NOW)


if __name__ == "__main__":
    unittest.main()
