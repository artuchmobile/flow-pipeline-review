from __future__ import annotations

import ast
import asyncio
import os
import pathlib
import re
import unicodedata
from typing import Any
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE_PATH = ROOT / "flow_pipeline.py"
SOURCE = SOURCE_PATH.read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _class(name: str):
    return next(node for node in MODULE.body if isinstance(node, ast.ClassDef) and node.name == name)


def _helpers_namespace(*names: str):
    namespace = {"Path": Path, "FLOW_WINDOW_WIDTH": 1020, "Any": Any}
    nodes = [_function(name) for name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v881_helpers.py", "exec"), namespace)
    return namespace



def test_clean_subprocess_import_with_local_gemini_keys_and_proxies():
    """Exercise import-time INFO logging with real temporary secret files."""
    with tempfile.TemporaryDirectory(prefix="v881-import-") as temp_dir:
        app_dir = Path(temp_dir)
        shutil.copy2(SOURCE_PATH, app_dir / "flow_pipeline.py")
        gemini_keys = app_dir / "gemini_keys.txt"
        gemini_keys.write_text("test_gemini_key_for_import_probe\n", encoding="utf-8")
        (app_dir / "gemini_proxies.txt").write_text(
            "127.0.0.1:8080\n", encoding="utf-8"
        )

        # Stub browser-only adapters so this test exercises the real pipeline
        # module import without launching a browser or requiring a local Chrome.
        import_script = r"""
import sys
import types

playwright_package = types.ModuleType("playwright")
playwright_package.__path__ = []
playwright_async_api = types.ModuleType("playwright.async_api")

class StubPlaywrightTimeoutError(Exception):
    pass

playwright_async_api.async_playwright = lambda: None
playwright_async_api.TimeoutError = StubPlaywrightTimeoutError
playwright_package.async_api = playwright_async_api
sys.modules["playwright"] = playwright_package
sys.modules["playwright.async_api"] = playwright_async_api

adguard_module = types.ModuleType("adguard_rotator")
adguard_module.rotate_adguard_windows_vpn = lambda *args, **kwargs: None
sys.modules["adguard_rotator"] = adguard_module

import flow_pipeline as pipeline

assert pipeline.GEMINI_API_KEYS == ["test_gemini_key_for_import_probe"], pipeline.GEMINI_API_KEYS
assert pipeline.GEMINI_PROXIES_LIST == ["http://127.0.0.1:8080"], pipeline.GEMINI_PROXIES_LIST

# The filter must also be harmless if worker context is temporarily unavailable.
del pipeline.FLOW_WORKER_CONTEXT
pipeline.log.info("[Import Regression] log filter survived missing worker context")
print("V88.1 clean subprocess import with Gemini key/proxy files: PASS")
"""
        env = os.environ.copy()
        prior_pythonpath = env.get("PYTHONPATH", "")
        env["PYTHONPATH"] = str(app_dir) + (os.pathsep + prior_pythonpath if prior_pythonpath else "")
        result = subprocess.run(
            [sys.executable, "-c", import_script],
            cwd=app_dir,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        output = (result.stdout or "") + "\n" + (result.stderr or "")
        assert result.returncode == 0, (
            "Clean flow_pipeline import failed with temporary key/proxy files.\n" + output
        )
        assert "test_gemini_key_for_import_probe" not in output, "secret value leaked to import logs"
        assert "[Proxy Engine] ✅ Загружено прокси: 1" in output, output
        assert "[Import Regression] log filter survived missing worker context" in output, output
        assert "V88.1 clean subprocess import with Gemini key/proxy files: PASS" in output, output


def test_profile_and_cdp_port_leases_are_exclusive_and_owner_released():
    ns = _helpers_namespace("_try_acquire_profile_lease", "_release_profile_lease")
    ns["_FLOW_PROFILE_LEASE_LOCK"] = threading.RLock()
    busy_profiles: set[str] = set()
    busy_ports: set[int] = set()
    profile_owners: dict[str, str] = {}
    port_owners: dict[int, str] = {}
    acquire = ns["_try_acquire_profile_lease"]
    release = ns["_release_profile_lease"]

    assert acquire("pro_01", 9222, "W1", busy_profiles, busy_ports, profile_owners, port_owners)
    assert not acquire("pro_01", 9222, "W2", busy_profiles, busy_ports, profile_owners, port_owners)
    assert not acquire("pro_02", 9222, "W2", busy_profiles, busy_ports, profile_owners, port_owners)
    assert not release("pro_01", 9222, "W2", busy_profiles, busy_ports, profile_owners, port_owners)
    assert busy_profiles == {"pro_01"} and busy_ports == {9222}
    assert release("pro_01", 9222, "W1", busy_profiles, busy_ports, profile_owners, port_owners)
    assert not busy_profiles and not busy_ports and not profile_owners and not port_owners
    assert acquire("pro_02", 9222, "W2", busy_profiles, busy_ports, profile_owners, port_owners)


def test_work_stealing_prefers_video_for_w1_and_images_after_video_runs_out():
    choose = _helpers_namespace("choose_parallel_queue_kind")["choose_parallel_queue_kind"]
    pending = {"video", "image"}
    assert choose("video", pending, {"video", "image"}) == "video"
    assert choose("image", pending, {"video", "image"}) == "image"
    # W1 has no free video-capable profile, so it steals the remaining image queue.
    assert choose("video", pending, {"image"}) == "image"
    # Conversely, W2 can steal video when its image queue is unavailable/empty.
    assert choose("image", pending, {"video"}) == "video"


def test_worker_waits_for_future_streamed_media_after_video_quota_runs_out():
    wait = _helpers_namespace("should_wait_for_parallel_profile")["should_wait_for_parallel_profile"]
    # Video queue still has work, but every video-capable profile has reached 10/10.
    # The producer is still preparing image jobs, so workers must not retire.
    assert wait({"video"}, set(), False, stream_open=True)
    # If the producer has closed and no eligible profile is merely leased, fallback is safe.
    assert not wait({"video"}, set(), False, stream_open=False)
    # An eligible profile leased by another worker still requires the existing retry wait.
    assert wait({"video"}, set(), True, stream_open=False)
    # Any currently selectable queue should be consumed rather than waited on.
    assert not wait({"image"}, {"image"}, False, stream_open=True)


def test_happ_rotation_server_selector_is_random_and_excludes_current():
    ns = _helpers_namespace("choose_happ_rotation_server")

    class FirstChoice:
        @staticmethod
        def choice(values):
            return values[0]

    ns["random"] = FirstChoice
    choose = ns["choose_happ_rotation_server"]
    assert choose(["Current", "Backup A", "Backup B", "backup a"], "current") == "Backup A"
    assert choose(["Current"], "CURRENT") is None
    assert choose([], "Current") is None



def test_happ_route_verification_uses_exit_ip_country_when_registry_name_is_stale():
    ns = _helpers_namespace(
        "_normalize_happ_country_name",
        "_happ_expected_exit_country",
        "_normalize_happ_exit_country",
        "_happ_rotation_route_matches_target",
    )
    ns.update({"re": re, "unicodedata": unicodedata})
    expected = ns["_happ_expected_exit_country"]
    normalize_country = ns["_normalize_happ_exit_country"]
    matches = ns["_happ_rotation_route_matches_target"]

    assert expected("США") == "united states"
    assert expected("Finland") == "finland"
    assert expected("Austria") == "austria"
    assert normalize_country("United States") == "united states"

    # HAPP's server label may temporarily remain on Finland, but a connected
    # external exit-IP lookup identifying the requested USA route is decisive.
    assert matches(
        "США",
        {"connected": True, "server": "Финляндия", "country": "United States", "ip": "203.0.113.10"},
    )
    assert not matches(
        "США",
        {"connected": True, "server": "США", "country": "Austria", "ip": "198.51.100.10"},
    )
    assert not matches(
        "США",
        {"connected": False, "server": "США", "country": "United States"},
    )


def test_happ_route_wait_accepts_delayed_target_exit_country():
    ns = _helpers_namespace(
        "_normalize_happ_country_name",
        "_happ_expected_exit_country",
        "_normalize_happ_exit_country",
        "_happ_rotation_route_matches_target",
        "wait_for_happ_rotation_route",
    )
    ns.update({"re": re, "unicodedata": unicodedata})

    class FakeClock:
        def __init__(self):
            self.now = 0.0

        def monotonic(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

    clock = FakeClock()
    ns["time"] = clock

    class FakeHapp:
        def __init__(self):
            self.samples = [
                {"connected": True, "server": "Финляндия", "country": "Finland", "ip": "192.0.2.2"},
                {"connected": True, "server": "США", "country": "United States", "ip": "203.0.113.8"},
            ]
            self.calls = 0

        def status(self, check_ip=True):
            assert check_ip is True
            sample = self.samples[min(self.calls, len(self.samples) - 1)]
            self.calls += 1
            return sample

    happ = FakeHapp()
    verified, status, error = ns["wait_for_happ_rotation_route"](
        happ, "США", timeout_seconds=5.0, poll_seconds=1.0,
    )
    assert verified is True
    assert happ.calls == 2
    assert status["country"] == "United States"
    assert error == ""



def test_happ_live_exit_route_overrides_stale_registry_and_excludes_stale_label():
    ns = _helpers_namespace(
        "_normalize_happ_country_name",
        "_happ_expected_exit_country",
        "_normalize_happ_exit_country",
        "resolve_happ_live_current_server",
        "choose_happ_rotation_server",
    )
    ns.update({"re": re, "unicodedata": unicodedata})
    resolve = ns["resolve_happ_live_current_server"]

    state = resolve(
        ["Австрия", "Финляндия", "США"],
        "Финляндия",
        {"connected": True, "server": "Финляндия", "country": "Austria", "ip": "45.89.105.116"},
    )
    assert state["registry_mismatch"] is True
    assert state["registry_server"] == "Финляндия"
    assert state["effective_server"] == "Австрия"
    assert state["matching_servers"] == ["Австрия"]
    assert state["exit_country"] == "austria"

    class FirstChoice:
        @staticmethod
        def choice(values):
            return values[0]

    ns["random"] = FirstChoice
    selected = ns["choose_happ_rotation_server"](
        ["Австрия", "Финляндия", "США"],
        state["effective_server"],
        excluded_servers=state["matching_servers"] + [state["registry_server"]],
    )
    # A stale Finland registry label must not make Finland the target or cause
    # a duplicate switch to Austria; the only remaining known alternative is USA.
    assert selected == "США"


def test_happ_registry_label_sync_requires_matching_guid_and_changes_only_name():
    import types

    ns = _helpers_namespace(
        "_normalize_happ_country_name",
        "sync_happ_registry_server_label_to_verified_route",
    )
    ns.update({"re": re, "unicodedata": unicodedata})

    class FakeKey:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fake_winreg = types.ModuleType("winreg")
    fake_winreg.HKEY_CURRENT_USER = object()
    fake_winreg.KEY_SET_VALUE = 2
    fake_winreg.OpenKey = lambda *args: FakeKey()

    def set_value(_key, name, _reserved, kind, value):
        fake_happ.current_fields[name] = (value, kind)

    fake_winreg.SetValueEx = set_value
    prior_winreg = sys.modules.get("winreg")
    sys.modules["winreg"] = fake_winreg
    try:
        class FakeHapp:
            REG_PATH = r"Software\Happ\OrganizationDefaults\Preferences"

            def __init__(self, guid="target-guid"):
                self.current_fields = {
                    "lastServerName": ("Финляндия", 1),
                    "lastServerGuid": (guid, 1),
                    "lastServerHost": ("at.example", 1),
                    "lastServerPort": (443, 4),
                }
                self.saved = {
                    "Австрия": {
                        "lastServerName": ["Австрия", 1],
                        "lastServerGuid": ["target-guid", 1],
                        "lastServerHost": ["at.example", 1],
                        "lastServerPort": [443, 4],
                    }
                }

            def current_server(self):
                return self.current_fields["lastServerName"][0]

            def _read_server(self):
                return dict(self.current_fields)

            def _load_servers(self):
                return self.saved

        fake_happ = FakeHapp()
        sync = ns["sync_happ_registry_server_label_to_verified_route"]
        result = sync(fake_happ, "Австрия")
        assert result["synced"] is True and result["changed"] is True
        assert fake_happ.current_server() == "Австрия"
        assert fake_happ.current_fields["lastServerGuid"] == ("target-guid", 1)
        assert fake_happ.current_fields["lastServerHost"] == ("at.example", 1)
        assert fake_happ.current_fields["lastServerPort"] == (443, 4)

        wrong_endpoint = FakeHapp(guid="finland-guid")
        before = dict(wrong_endpoint.current_fields)
        rejected = sync(wrong_endpoint, "Австрия")
        assert rejected["synced"] is False
        assert wrong_endpoint.current_fields == before
    finally:
        if prior_winreg is None:
            sys.modules.pop("winreg", None)
        else:
            sys.modules["winreg"] = prior_winreg


def test_happ_rotation_is_enabled_only_when_happ_is_the_selected_provider():
    assignment = next(
        node for node in MODULE.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name)
                and target.id == "ENABLE_HAPP_LAST_RESORT_VPN_ROTATION"
                for target in node.targets)
    )
    assert isinstance(assignment.value, ast.Constant)
    assert assignment.value.value is True
    assert 'provider == "happ"' in SOURCE
    assert 'provider == "adguard"' in SOURCE


def test_vpn_provider_normalization_and_adguard_error_detection():
    ns = _helpers_namespace("normalize_flow_vpn_provider", "is_adguard_vpn_recovery_error")
    normalize = ns["normalize_flow_vpn_provider"]
    is_recoverable = ns["is_adguard_vpn_recovery_error"]
    assert normalize("HAPP") == "happ"
    assert normalize("AdGuard VPN") == "adguard"
    assert normalize("unknown") == "happ"
    assert is_recoverable("net::ERR_CONNECTION_RESET")
    assert is_recoverable("Flow rate limit recovery exhausted")
    assert not is_recoverable("Flow policy refusal: unsafe content")


def test_adguard_hourly_rotation_waits_until_parallel_generations_drain():
    nodes = [
        next(node for node in MODULE.body if isinstance(node, ast.FunctionDef)
             and node.name == "normalize_flow_vpn_provider"),
        next(node for node in MODULE.body if isinstance(node, ast.ClassDef)
             and node.name == "FlowVpnRotationCoordinator"),
    ]
    class NullLog:
        def warning(self, *args, **kwargs): pass
        def error(self, *args, **kwargs): pass
    namespace = {
        "Any": Any, "asyncio": asyncio, "time": time, "log": NullLog(),
        "FLOW_ADGUARD_ROTATION_INTERVAL_SECONDS": 3600.0,
        "FLOW_ADGUARD_ROTATION_RETRY_COOLDOWN_SECONDS": 300.0,
        "FLOW_ADGUARD_ROTATION_TIMEOUT_SECONDS": 150.0,
        "FLOW_ADGUARD_DRAIN_TIMEOUT_SECONDS": 180.0,
        "FLOW_ADGUARD_DRAIN_LOG_INTERVAL_SECONDS": 15.0,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "vpn_coordinator_test.py", "exec"), namespace)
    coordinator_type = namespace["FlowVpnRotationCoordinator"]
    async def exercise():
        rotations = []
        coordinator = coordinator_type(
            "adguard", rotation_interval_seconds=3600.0,
            rotation_callable=lambda reason: rotations.append(reason) or "Sweden",
        )
        await coordinator.enter_generation()
        assert coordinator.active_generations == 1
        # Make the hourly deadline expire while the first Flow task is still active.
        coordinator.last_rotation_at = time.monotonic() - 3601.0
        second_entered = asyncio.Event()
        async def second_generation():
            await coordinator.enter_generation()
            second_entered.set()
            await coordinator.leave_generation()
        pending = asyncio.create_task(second_generation())
        await asyncio.sleep(0.05)
        assert rotations == [], "VPN must not change while the first generation remains in flight"
        await coordinator.leave_generation()
        await asyncio.wait_for(pending, timeout=2.0)
        assert second_entered.is_set()
        assert rotations == ["scheduled hourly rotation"]
        assert coordinator.active_generations == 0
    asyncio.run(exercise())


def test_concurrent_adguard_emergency_rotations_do_not_deadlock():
    nodes = [
        next(node for node in MODULE.body if isinstance(node, ast.FunctionDef)
             and node.name == "normalize_flow_vpn_provider"),
        next(node for node in MODULE.body if isinstance(node, ast.ClassDef)
             and node.name == "FlowVpnRotationCoordinator"),
    ]
    class NullLog:
        def warning(self, *args, **kwargs): pass
        def error(self, *args, **kwargs): pass
    namespace = {
        "Any": Any, "asyncio": asyncio, "time": time, "log": NullLog(),
        "FLOW_ADGUARD_ROTATION_INTERVAL_SECONDS": 3600.0,
        "FLOW_ADGUARD_ROTATION_RETRY_COOLDOWN_SECONDS": 300.0,
        "FLOW_ADGUARD_ROTATION_TIMEOUT_SECONDS": 150.0,
        "FLOW_ADGUARD_DRAIN_TIMEOUT_SECONDS": 180.0,
        "FLOW_ADGUARD_DRAIN_LOG_INTERVAL_SECONDS": 15.0,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "vpn_concurrent_test.py", "exec"), namespace)
    coordinator_type = namespace["FlowVpnRotationCoordinator"]

    async def exercise():
        started = threading.Event()
        release = threading.Event()
        calls = []
        def rotate(reason):
            calls.append(reason)
            started.set()
            release.wait(2.0)
            return "Sweden"

        coordinator = coordinator_type("adguard", rotation_callable=rotate)
        await coordinator.enter_generation()
        await coordinator.enter_generation()
        first = asyncio.create_task(coordinator.rotate_from_active_generation("worker one failed"))
        deadline = time.monotonic() + 1.0
        while not coordinator.rotation_in_progress and time.monotonic() < deadline:
            await asyncio.sleep(0.005)
        assert coordinator.rotation_in_progress
        second = asyncio.create_task(coordinator.rotate_from_active_generation("worker two failed"))
        # Both failed tasks park; the first rotation can now run exactly once.
        assert await asyncio.to_thread(started.wait, 1.5)
        release.set()
        first_result, second_result = await asyncio.wait_for(
            asyncio.gather(first, second), timeout=2.0,
        )
        assert first_result["ok"] and second_result["ok"]
        assert calls == ["worker one failed"]
        assert coordinator.active_generations == 2
        await coordinator.leave_generation()
        await coordinator.leave_generation()
        assert coordinator.active_generations == 0

    asyncio.run(exercise())


def test_adguard_rotator_requires_strict_ping_and_stable_exit_ip():
    rotator = (ROOT / "adguard_rotator.py").read_text(encoding="utf-8")
    assert "MAX_PING_MS = 150" in rotator
    assert "ALLOW_FALLBACK_ABOVE_MAX_PING = False" in rotator
    assert "STABLE_IP_CONFIRMATIONS = 2" in rotator
    assert "label_matches" in rotator and "stable_count >= STABLE_IP_CONFIRMATIONS" in rotator
    assert "ipaddress.ip_address(value)" in rotator

def test_happ_rotation_is_only_a_last_resort_after_flow_recovery():
    failover = ast.get_source_segment(SOURCE, _function("generate_flow_with_failover")) or ""
    rewrite_pos = failover.index("rewrite_flow_prompt_after_technical_failure")
    rotation_pos = failover.index("rotate_happ_vpn_server_last_resort")
    terminal_pos = failover.index("raise FlowTechnicalError(message) from last_error")
    assert rewrite_pos < rotation_pos < terminal_pos
    assert "int(_happ_vpn_rotation_round) < 1" in failover
    assert "_happ_vpn_rotation_round=1" in failover
    assert "_happ_vpn_rotation_eligible=happ_vpn_rotation_eligible" in failover
    for excluded in (
        "FlowGenerationRejectedError", "FlowPolicyBlockError", "FlowQuotaError",
        "FlowAudioGenerationError", "FlowWrongMediaKindError", "FlowRateLimitRecoveryExhausted",
    ):
        assert excluded in failover, excluded

    controller = _class("FlowController")
    recovery = next(node for node in controller.body
                    if isinstance(node, ast.AsyncFunctionDef)
                    and node.name == "_recover_from_generic_flow_error")
    recovery_text = ast.get_source_segment(SOURCE, recovery) or ""
    assert recovery_text.index("should_use_flow_quic_toggle_recovery(marker)") < recovery_text.index(
        "self._flow_happ_vpn_rotation_eligible = True"
    ) < recovery_text.index("quic_attempt_limit")
    assert "_HAPP_VPN_ROTATION_LOCK.acquire(timeout=120.0)" in SOURCE
    assert "HAPP_VPN_ROTATION_COOLDOWN_SECONDS" in SOURCE
    assert "from happ_vpn import Happ" in SOURCE
    rotation = ast.get_source_segment(SOURCE, _function("rotate_happ_vpn_server_last_resort")) or ""
    assert "wait_for_happ_rotation_route" in rotation
    assert "happ.switch(selected, connect=True)" in rotation
    assert "No automatic registry rollback was performed" in rotation
    assert '["reg", "import", str(backup_path)]' not in rotation
    assert 'f"{_attempt_key_suffix}|happ-vpn-rotation-1"' in failover


def test_happ_rotation_only_resets_generic_flow_profile_pauses():
    ns = _helpers_namespace("reset_generic_flow_profile_failures_after_happ_rotation")
    ns["should_use_flow_quic_toggle_recovery"] = lambda error: "something went wrong" in str(error).casefold()

    class NullLog:
        def info(self, *args, **kwargs): pass

    class State:
        def __init__(self, status, last_error):
            self.status = status
            self.last_error = last_error
            self.failures = 3
            self.paused_until = 999.0

    generic = State("PAUSED", "Something went wrong after Flow retries")
    quota = State("QUOTA_LIMIT", "quota reached")
    challenge = State("CHALLENGE", "Something went wrong but profile requires review")
    manager = type("Manager", (), {})()
    manager.states = {"generic": generic, "quota": quota, "challenge": challenge}
    manager.parallel_state_lock = threading.RLock()
    ns["log"] = NullLog()

    assert ns["reset_generic_flow_profile_failures_after_happ_rotation"](manager) == 1
    assert (generic.status, generic.failures, generic.paused_until, generic.last_error) == ("READY", 0, 0.0, "")
    assert (quota.status, quota.failures, quota.paused_until) == ("QUOTA_LIMIT", 3, 999.0)
    assert (challenge.status, challenge.failures, challenge.paused_until) == ("CHALLENGE", 3, 999.0)


def test_worker_download_directories_are_zero_based_and_separate():
    download_ns = _helpers_namespace("flow_worker_index", "get_flow_worker_download_dir")
    download_ns["FLOW_MAX_PARALLEL_WORKERS"] = 4
    make_dir = download_ns["get_flow_worker_download_dir"]
    with tempfile.TemporaryDirectory(prefix="v881-downloads-") as temp_dir:
        root = Path(temp_dir)
        w1 = make_dir("W1", root)
        w2 = make_dir("W2", root)
        assert w1 == root / "_dl_w0"
        assert w2 == root / "_dl_w1"
        assert w1.is_dir() and w2.is_dir()
        assert w1 != w2



class _FakePlaywrightDownload:
    def __init__(self, save_payload: bytes, fallback_path: Path | None = None):
        self.save_payload = save_payload
        self.fallback_path = fallback_path
        self.saved_path: Path | None = None
        self.saved_size: int | None = None

    async def save_as(self, destination: str):
        self.saved_path = Path(destination)
        self.saved_path.write_bytes(self.save_payload)
        self.saved_size = self.saved_path.stat().st_size

    async def path(self):
        return str(self.fallback_path) if self.fallback_path is not None else None


def _download_helper_namespace(worker_root: Path):
    namespace = _helpers_namespace(
        "flow_worker_index", "get_flow_worker_download_dir", "_save_playwright_download",
    )
    namespace["FLOW_MAX_PARALLEL_WORKERS"] = 4
    base_get_dir = namespace["get_flow_worker_download_dir"]
    namespace["get_flow_worker_download_dir"] = lambda worker_id: base_get_dir(worker_id, worker_root)

    class TestFlowTechnicalError(Exception):
        pass

    namespace.update({
        "shutil": shutil,
        "uuid": uuid,
        "FlowTechnicalError": TestFlowTechnicalError,
    })
    return namespace, TestFlowTechnicalError


def test_playwright_download_staging_isolated_per_worker():
    with tempfile.TemporaryDirectory(prefix="v881-worker-staging-") as temp_dir:
        root = Path(temp_dir)
        worker_root = root / "_flow_work"
        namespace, _ = _download_helper_namespace(worker_root)
        save_download = namespace["_save_playwright_download"]

        final_video_0 = root / "_flow_media" / "video_w0.mp4"
        final_video_1 = root / "_flow_media" / "video_w1.mp4"
        download_0 = _FakePlaywrightDownload(b"worker-zero-video")
        download_1 = _FakePlaywrightDownload(b"worker-one-video")
        validator = lambda path: path.stat().st_size > 0 and path.read_bytes().endswith(b"video")

        asyncio.run(save_download(download_0, final_video_0, validator, "video", worker_id="W1"))
        asyncio.run(save_download(download_1, final_video_1, validator, "video", worker_id="W2"))

        assert download_0.saved_path is not None
        assert download_1.saved_path is not None
        assert download_0.saved_path.parent == worker_root / "_dl_w0"
        assert download_1.saved_path.parent == worker_root / "_dl_w1"
        assert download_0.saved_path != download_1.saved_path
        assert final_video_0.read_bytes() == b"worker-zero-video"
        assert final_video_1.read_bytes() == b"worker-one-video"
        assert not list((worker_root / "_dl_w0").glob("*.part.*"))
        assert not list((worker_root / "_dl_w1").glob("*.part.*"))


def test_playwright_download_zero_byte_fallback_and_broken_part_cleanup():
    with tempfile.TemporaryDirectory(prefix="v881-zero-byte-download-") as temp_dir:
        root = Path(temp_dir)
        worker_root = root / "_flow_work"
        namespace, download_error = _download_helper_namespace(worker_root)
        save_download = namespace["_save_playwright_download"]

        chrome_download = root / "chrome-original-download.mp4"
        chrome_download.write_bytes(b"recovered-from-playwright-path")
        recovered = _FakePlaywrightDownload(b"", chrome_download)
        final_path = root / "_flow_media" / "recovered.mp4"
        asyncio.run(save_download(
            recovered, final_path,
            lambda path: path.stat().st_size > 0 and path.read_bytes() == chrome_download.read_bytes(),
            "video", worker_id="W1",
        ))
        assert final_path.read_bytes() == b"recovered-from-playwright-path"
        assert recovered.saved_path is not None and recovered.saved_size == 0
        assert not list((worker_root / "_dl_w0").glob("*.part.*"))

        empty_fallback = root / "empty-chrome-download.mp4"
        empty_fallback.write_bytes(b"")
        broken = _FakePlaywrightDownload(b"", empty_fallback)
        broken_final = root / "_flow_media" / "broken.mp4"
        try:
            asyncio.run(save_download(
                broken, broken_final, lambda path: path.stat().st_size > 0,
                "video", worker_id="W1",
            ))
        except download_error as exc:
            assert "0 байт" in str(exc)
        else:
            raise AssertionError("A zero-byte Playwright download was accepted")

        invalid = _FakePlaywrightDownload(b"not-a-valid-image")
        invalid_final = root / "_flow_media" / "invalid.jpg"
        try:
            asyncio.run(save_download(
                invalid, invalid_final, lambda path: False,
                "image", worker_id="W2",
            ))
        except download_error:
            pass
        else:
            raise AssertionError("An invalid staged part was accepted")

        assert not broken_final.exists()
        assert not invalid_final.exists()
        assert not list((worker_root / "_dl_w0").glob("*.part.*"))
        assert not list((worker_root / "_dl_w1").glob("*.part.*"))
        assert not list((root / "_flow_media").glob("*.part.*"))



def test_windows_worker_geometry_is_visible_and_non_overlapping():
    geometry_ns = _helpers_namespace(
        "normalize_parallel_workers", "flow_worker_index",
        "get_parallel_flow_window_geometry",
    )
    geometry_ns["FLOW_MAX_PARALLEL_WORKERS"] = 4
    geometry_ns["FLOW_PARALLEL_WORKERS"] = 4
    geometry = geometry_ns["get_parallel_flow_window_geometry"]
    work_area = (40, 30, 1900, 1050)
    w1 = geometry("W1", work_area, window_width=1020, gap=8)
    w2 = geometry("W2", work_area, window_width=1020, gap=8)
    x1, y1, width1, height1, mode1 = w1
    x2, y2, width2, height2, mode2 = w2
    # Four configured workers use the adaptive 2x2 layout on this 1860px
    # work area: W1/W2 occupy the top row side-by-side rather than the old
    # two-worker right-column stack.
    assert mode1 == "top_left" and mode2 == "top_right"
    assert x1 == 40 and x2 == x1 + width1 + 8
    assert width1 == width2 == 926
    assert y1 == y2 == 30 and height1 == height2 == 486
    assert x1 + width1 <= x2, (w1, w2)
    assert x2 + width2 <= work_area[2]
    assert y1 + height1 <= work_area[3] and y2 + height2 <= work_area[3]
    assert geometry(0, work_area, window_width=1020)[4] == "top_left"
    assert geometry(1, work_area, window_width=1020)[4] == "top_right"


def test_submit_stagger_enforces_four_second_minimum_gap():
    remaining = _helpers_namespace("flow_submit_stagger_remaining")["flow_submit_stagger_remaining"]
    assert remaining(100.0, 103.0, 4.0) == 1.0
    assert remaining(100.0, 104.0, 4.0) == 0.0
    assert remaining(100.0, 110.0, 4.0) == 0.0


def test_parallel_mode_is_gated_and_reuses_one_sequential_process_project():
    constant = next(
        node for node in MODULE.body if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "FLOW_PARALLEL_WORKERS" for target in node.targets)
    )
    assert isinstance(constant.value, ast.Constant) and constant.value.value == 4
    assert "parallel_workers: int | None = None" in SOURCE
    assert '"parallel_workers": parallel_workers' in SOURCE
    assert "parallel_workers, callouts_enabled" in SOURCE
    pool = _class("ParallelFlowWorkerPool")
    pool_text = ast.get_source_segment(SOURCE, pool) or ""
    assert "process_project" not in pool_text
    assert "run_worker(worker_id, preference)" in pool_text
    assert "assign_parallel_worker_preferences(" in pool_text
    assert "await generate_flow_with_failover(" in pool_text
    assert "queues = {\"video\": asyncio.Queue(), \"image\": asyncio.Queue()}" in pool_text
    assert "stream_queue: asyncio.Queue | None = None" in pool_text
    assert "stream_finished_event.is_set()" in pool_text
    assert "queue_changed_event.wait()" in pool_text
    assert "stream_open = stream_queue is not None and not stream_finished_event.is_set()" in pool_text
    assert "stream_open=stream_open" in pool_text
    assert "pending_after_clear" in pool_text
    assert "available_after_clear" in pool_text
    assert "busy_after_clear" in pool_text
    assert "for queued_job in submitted_jobs" in pool_text

    build_intro = ast.get_source_segment(SOURCE, _function("build_intro")) or ""
    process_project = ast.get_source_segment(SOURCE, _function("process_project")) or ""
    assert "await parallel_pool.generate(intro_jobs)" in build_intro
    assert "parallel_pool.generate(" in process_project
    assert "stream_queue=parallel_stream_queue" in process_project
    assert "expected_job_count=len(parallel_jobs) + len(candidate_image_indices)" in process_project
    assert "async def _produce_parallel_image_jobs()" in process_project
    assert "image_warmup_jobs_remaining = (" in process_project
    assert "image_warmup_jobs_remaining -= 1" in process_project
    assert "grid_window_size = 4" in process_project
    assert 'await _flush_grid_window("bounded_window")' in process_project
    assert 'await _flush_grid_window("producer_complete")' in process_project
    assert "отправляю первую волну 1x1" in process_project
    assert "parallel_stream_queue.put(image_job)" in process_project
    assert "parallel_prefetched_images" in process_project
    assert "with FLOW_IMAGE_GRID_MANIFEST_LOCK" in process_project
    assert "image_quality_issues(image_path, project_style)" in process_project
    assert "ThreadPoolExecutor(\n                max_workers=1, thread_name_prefix=\"MiDaS-Parallax\"" in process_project
    assert "manager.parallel_worker_pool = ParallelFlowWorkerPool(manager, playwright)" in SOURCE


def test_controller_lease_cleanup_file_dialog_lock_and_worker_download_setup():
    controller = _class("FlowController")
    methods = {
        node.name: node for node in controller.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    disconnect_text = ast.get_source_segment(SOURCE, methods["disconnect"]) or ""
    chooser_text = ast.get_source_segment(SOURCE, methods["_flow_upload_file_via_button"]) or ""
    click_upload_text = ast.get_source_segment(SOURCE, methods["_click_upload_action"]) or ""
    connect_text = ast.get_source_segment(SOURCE, methods["connect"]) or ""
    submit_text = ast.get_source_segment(SOURCE, methods["generate_start"]) or ""
    move_window = _function("move_profile_window_to_target")
    move_window_text = ast.get_source_segment(SOURCE, move_window) or ""
    assert "finally:" in disconnect_text and "release_profile_lease(profile)" in disconnect_text
    assert "async with FLOW_FILE_DIALOG_LOCK" in chooser_text
    click_upload_lock_node = next(
        node for node in ast.walk(methods["_click_upload_action"])
        if isinstance(node, ast.AsyncWith)
        and "FLOW_FILE_DIALOG_LOCK" in (ast.get_source_segment(SOURCE, node.items[0].context_expr) or "")
    )
    click_upload_lock_text = ast.get_source_segment(SOURCE, click_upload_lock_node) or ""
    assert "_close_native_file_dialog_if_open" in click_upload_lock_text
    chooser_lock_node = next(
        node for node in ast.walk(methods["_flow_upload_file_via_button"])
        if isinstance(node, ast.AsyncWith)
        and "FLOW_FILE_DIALOG_LOCK" in (ast.get_source_segment(SOURCE, node.items[0].context_expr) or "")
    )
    chooser_lock_text = ast.get_source_segment(SOURCE, chooser_lock_node) or ""
    assert "expect_file_chooser" in chooser_lock_text and "_close_native_file_dialog_if_open" in chooser_lock_text
    assert "set_files(" not in chooser_lock_text and "set_input_files(" not in chooser_lock_text
    assert "user32.ShowWindow(hwnd, 9)" in move_window_text
    assert "user32.MoveWindow(" in move_window_text
    assert "Browser.setDownloadBehavior" not in connect_text
    assert "new_browser_cdp_session" not in connect_text
    assert "download_cdp_session" not in SOURCE
    download_helper = _function("_save_playwright_download")
    download_helper_text = ast.get_source_segment(SOURCE, download_helper) or ""
    assert "get_flow_worker_download_dir(worker_id)" in download_helper_text
    assert "await dl.save_as(" in download_helper_text
    assert "await dl.path()" in download_helper_text
    assert "staging_path.stat().st_size" in download_helper_text
    assert "finally:" in download_helper_text and "staging_path.unlink" in download_helper_text
    assert "FLOW_PARALLEL_SUBMIT_LOCK" in submit_text
    assert "FLOW_PARALLEL_SUBMIT_STAGGER_SEC" in submit_text
    assert "FLOW_WORKER_CONTEXT" in SOURCE and "_FlowWorkerLogFilter" in SOURCE


def main():
    test_clean_subprocess_import_with_local_gemini_keys_and_proxies()
    test_profile_and_cdp_port_leases_are_exclusive_and_owner_released()
    test_work_stealing_prefers_video_for_w1_and_images_after_video_runs_out()
    test_worker_waits_for_future_streamed_media_after_video_quota_runs_out()
    test_happ_rotation_server_selector_is_random_and_excludes_current()
    test_happ_route_verification_uses_exit_ip_country_when_registry_name_is_stale()
    test_happ_route_wait_accepts_delayed_target_exit_country()
    test_happ_live_exit_route_overrides_stale_registry_and_excludes_stale_label()
    test_happ_registry_label_sync_requires_matching_guid_and_changes_only_name()
    test_happ_rotation_is_enabled_only_when_happ_is_the_selected_provider()
    test_vpn_provider_normalization_and_adguard_error_detection()
    test_adguard_hourly_rotation_waits_until_parallel_generations_drain()
    test_concurrent_adguard_emergency_rotations_do_not_deadlock()
    test_adguard_rotator_requires_strict_ping_and_stable_exit_ip()
    test_happ_rotation_is_only_a_last_resort_after_flow_recovery()
    test_happ_rotation_only_resets_generic_flow_profile_pauses()
    test_worker_download_directories_are_zero_based_and_separate()
    test_playwright_download_staging_isolated_per_worker()
    test_playwright_download_zero_byte_fallback_and_broken_part_cleanup()
    test_windows_worker_geometry_is_visible_and_non_overlapping()
    test_submit_stagger_enforces_four_second_minimum_gap()
    test_parallel_mode_is_gated_and_reuses_one_sequential_process_project()
    test_controller_lease_cleanup_file_dialog_lock_and_worker_download_setup()
    print("V88.1 parallel workers, profile leases, HAPP last-resort rotation and isolation regressions: PASS")


if __name__ == "__main__":
    main()
