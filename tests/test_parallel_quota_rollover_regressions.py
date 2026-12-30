from __future__ import annotations

import ast
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")
MANAGER = next(
    node for node in MODULE.body
    if isinstance(node, ast.ClassDef) and node.name == "FlowAccountManager"
)
METHOD = next(
    node for node in MANAGER.body
    if isinstance(node, ast.FunctionDef) and node.name == "worker_has_selectable_profile"
)
NAMESPACE = {"Any": Any, "time": time}
exec(compile(ast.Module(body=[METHOD], type_ignores=[]), "parallel_quota_test.py", "exec"), NAMESPACE)


class FakeManager:
    worker_has_selectable_profile = NAMESPACE["worker_has_selectable_profile"]

    def __init__(self, rows):
        self.profiles = []
        self.states = {}
        self.quotas = {}
        self.lease_owners = {}
        self.worker_id = "W1"
        self.parallel_state_lock = threading.RLock()
        for name, status, images, paused_until, lease_owner in rows:
            profile = {"name": name}
            self.profiles.append(profile)
            self.states[name] = SimpleNamespace(status=status, paused_until=paused_until)
            self.quotas[name] = images
            if lease_owner:
                self.lease_owners[name] = lease_owner

    def can_do(self, profile, kind):
        return kind == "image"

    def nano_banana3_blocked_profiles(self, kind):
        # These legacy rollover fixtures do not model Nano Banana 3 cooldowns.
        return []

    def model_quota_blocked(self, profile, kind, now=None):
        return False

    def media_quota_reached(self, profile_name, kind):
        assert kind == "image"
        return self.quotas[profile_name] >= 20

    def _profile_lease_available(self, profile):
        return self.lease_owners.get(profile["name"]) in {None, self.worker_id}


def test_all_ready_profiles_at_image_quota_keep_pool_alive_for_rollover():
    manager = FakeManager([
        ("pro_01", "READY", 20, 0.0, None),
        ("pro_02", "READY", 20, 0.0, None),
        ("pro_03", "WORKING", 20, 0.0, None),
    ])
    assert manager.worker_has_selectable_profile("image") is True


def test_remaining_quota_owned_by_another_worker_is_reported_as_temporarily_busy():
    manager = FakeManager([
        ("pro_01", "READY", 20, 0.0, None),
        ("pro_02", "WORKING", 19, 0.0, "W2"),
    ])
    assert manager.worker_has_selectable_profile("image") is False
    assert manager.worker_has_selectable_profile("image", include_other_worker_leases=True) is True


def test_rollover_is_not_triggered_while_any_ready_profile_has_quota_left():
    manager = FakeManager([
        ("pro_01", "READY", 20, 0.0, None),
        ("pro_02", "READY", 19, 0.0, None),
    ])
    assert manager.worker_has_selectable_profile("image") is True


def test_quota_limit_profiles_are_never_used_as_round_rollover_candidates():
    manager = FakeManager([
        ("pro_01_test", "QUOTA_LIMIT", 17, 0.0, None),
        ("pro_01_clean", "QUOTA_LIMIT", 3, 0.0, None),
    ])
    assert manager.worker_has_selectable_profile("image") is False


def test_profiles_on_cooldown_do_not_trigger_round_rollover():
    manager = FakeManager([
        ("pro_01", "READY", 20, time.time() + 3600, None),
        ("pro_02", "READY", 20, time.time() + 3600, None),
    ])
    assert manager.worker_has_selectable_profile("image") is False


def main():
    test_all_ready_profiles_at_image_quota_keep_pool_alive_for_rollover()
    test_remaining_quota_owned_by_another_worker_is_reported_as_temporarily_busy()
    test_rollover_is_not_triggered_while_any_ready_profile_has_quota_left()
    test_quota_limit_profiles_are_never_used_as_round_rollover_candidates()
    test_profiles_on_cooldown_do_not_trigger_round_rollover()
    print("V88.10.11 parallel media-quota rollover regressions: PASS")


if __name__ == "__main__":
    main()
