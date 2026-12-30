from __future__ import annotations

import ast
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _class(name: str):
    return next(node for node in MODULE.body if isinstance(node, ast.ClassDef) and node.name == name)


class _NullLog:
    def info(self, *args, **kwargs):
        pass

    def warning(self, *args, **kwargs):
        pass

    def error(self, *args, **kwargs):
        pass

    def exception(self, *args, **kwargs):
        pass


def _namespace(*nodes, **extra):
    namespace = {
        "Any": Any,
        "Path": Path,
        "asyncio": asyncio,
        "json": json,
        "os": os,
        "subprocess": subprocess,
        "sys": sys,
        "time": time,
        "log": _NullLog(),
        "FLOW_ADGUARD_ROTATION_INTERVAL_SECONDS": 3600.0,
        "FLOW_ADGUARD_ROTATION_RETRY_COOLDOWN_SECONDS": 300.0,
        "FLOW_ADGUARD_ROTATION_TIMEOUT_SECONDS": 0.2,
        "FLOW_ADGUARD_DRAIN_TIMEOUT_SECONDS": 180.0,
        "FLOW_ADGUARD_DRAIN_LOG_INTERVAL_SECONDS": 0.05,
    }
    namespace.update(extra)
    exec(compile(ast.Module(body=list(nodes), type_ignores=[]), "vpn_rotation_regression.py", "exec"), namespace)
    return namespace


def test_adguard_worker_success_result_is_decoded():
    with tempfile.TemporaryDirectory(prefix="v88109-adguard-success-") as temp_dir:
        root = Path(temp_dir)
        (root / "flow_pipeline.py").write_text("# test anchor\n", encoding="utf-8")
        payload = json.dumps({
            "ok": True, "rotated": True, "provider": "adguard",
            "server": "Sweden, Stockholm", "message": "verified",
        })
        (root / "adguard_rotation_worker.py").write_text(
            "print('FLOW_ADGUARD_RESULT=' + " + repr(payload) + ")\n",
            encoding="utf-8",
        )
        namespace = _namespace(
            _function("_run_adguard_rotation_worker"),
            __file__=str(root / "flow_pipeline.py"),
            FLOW_ADGUARD_ROTATION_TIMEOUT_SECONDS=3.0,
        )
        result = asyncio.run(namespace["_run_adguard_rotation_worker"]("test"))
        assert result["ok"] is True
        assert result["server"] == "Sweden, Stockholm"


def test_adguard_worker_timeout_kills_child_and_returns_failure():
    with tempfile.TemporaryDirectory(prefix="v88109-adguard-timeout-") as temp_dir:
        root = Path(temp_dir)
        (root / "flow_pipeline.py").write_text("# test anchor\n", encoding="utf-8")
        (root / "adguard_rotation_worker.py").write_text(
            "import time\ntime.sleep(30)\n",
            encoding="utf-8",
        )
        namespace = _namespace(
            _function("_run_adguard_rotation_worker"),
            __file__=str(root / "flow_pipeline.py"),
            FLOW_ADGUARD_ROTATION_TIMEOUT_SECONDS=0.2,
        )
        started = time.monotonic()
        result = asyncio.run(namespace["_run_adguard_rotation_worker"]("test timeout"))
        elapsed = time.monotonic() - started
        assert result["ok"] is False
        assert result["timed_out"] is True
        assert "terminated" in result["message"]
        assert elapsed < 5.0, elapsed


def _coordinator_type():
    namespace = _namespace(
        next(node for node in MODULE.body if isinstance(node, ast.FunctionDef)
             and node.name == "normalize_flow_vpn_provider"),
        _class("FlowVpnRotationCoordinator"),
    )
    return namespace["FlowVpnRotationCoordinator"]


def test_drain_timeout_skips_rotation_and_grants_generation_lease():
    async def exercise():
        calls = []
        coordinator = _coordinator_type()(
            "adguard",
            rotation_interval_seconds=3600.0,
            rotation_callable=lambda reason: calls.append(reason) or "Sweden",
            drain_timeout_seconds=0.05,
            drain_log_interval_seconds=0.02,
        )
        await coordinator.enter_generation()
        coordinator.last_rotation_at = time.monotonic() - 3601.0

        pending = asyncio.create_task(coordinator.enter_generation())
        await asyncio.wait_for(pending, timeout=1.0)

        assert calls == [], "VPN must not change while another Flow generation is active"
        assert coordinator.rotation_in_progress is False
        assert coordinator.active_generations == 2
        assert coordinator.last_result["skipped"] is True
        assert coordinator.next_rotation_retry_at > time.monotonic()

        await coordinator.leave_generation()
        await coordinator.leave_generation()
        assert coordinator.active_generations == 0

    asyncio.run(exercise())


def test_cancelled_hourly_rotation_releases_gate():
    async def exercise():
        started = threading.Event()
        release = threading.Event()

        def slow_rotation(_reason):
            started.set()
            release.wait(3.0)
            return "Sweden"

        coordinator = _coordinator_type()(
            "adguard",
            rotation_callable=slow_rotation,
        )
        coordinator.last_rotation_at = time.monotonic() - 3601.0
        task = asyncio.create_task(coordinator.enter_generation())

        assert await asyncio.to_thread(started.wait, 1.5)
        assert coordinator.rotation_in_progress is True
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        else:
            raise AssertionError("Cancelled rotation task should propagate CancelledError")

        assert coordinator.rotation_in_progress is False
        assert coordinator.active_generations == 0
        release.set()

    asyncio.run(exercise())


def test_emergency_rotation_drain_timeout_releases_gate():
    async def exercise():
        coordinator = _coordinator_type()(
            "adguard",
            rotation_callable=lambda _reason: "Sweden",
            drain_timeout_seconds=0.05,
            drain_log_interval_seconds=0.02,
        )
        await coordinator.enter_generation()
        await coordinator.enter_generation()

        result_task = asyncio.create_task(
            coordinator.rotate_from_active_generation("worker failed")
        )
        result = await asyncio.wait_for(result_task, timeout=1.0)
        assert result["ok"] is False
        assert result["skipped"] is True
        assert coordinator.rotation_in_progress is False
        assert coordinator.active_generations == 2

        await coordinator.leave_generation()
        await coordinator.leave_generation()
        assert coordinator.active_generations == 0

    asyncio.run(exercise())



def test_main_pipeline_delegates_adguard_ui_to_the_isolated_worker():
    worker = (ROOT / "adguard_rotation_worker.py").read_text(encoding="utf-8")
    assert "from adguard_rotator import rotate_adguard_windows_vpn" not in SOURCE
    assert "from adguard_rotator import rotate_adguard_windows_vpn" in worker
    assert "await _run_adguard_rotation_worker(reason)" in SOURCE
    assert "2026-12-31-V88.10.18-CONDITIONAL-COMPACT-VIDEO-PROMPTS" in SOURCE



def test_no_vpn_mode_normalizes_without_falling_back_to_a_provider():
    namespace = _namespace(_function("normalize_flow_vpn_provider"))
    normalize = namespace["normalize_flow_vpn_provider"]

    for value in ("none", "no vpn", "off", "disabled", "без vpn", "direct"):
        assert normalize(value) == "none", value

    assert normalize("unknown", default="none") == "none"
    assert normalize("unknown") == "happ"
    assert normalize("AdGuard VPN") == "adguard"


def test_no_vpn_mode_never_calls_any_rotation_callable():
    async def exercise():
        calls = []
        coordinator = _coordinator_type()(
            "none",
            rotation_interval_seconds=0.0,
            rotation_callable=lambda reason: calls.append(reason) or "must-not-run",
        )
        coordinator.last_rotation_at = time.monotonic() - 7200.0

        await coordinator.enter_generation()
        assert coordinator.active_generations == 1
        assert coordinator.rotation_in_progress is False

        scheduled = await coordinator._call_rotator("test scheduled")
        emergency = await coordinator.rotate_from_active_generation("test emergency")

        assert scheduled["skipped"] is True
        assert emergency["skipped"] is True
        assert scheduled["provider"] == "none"
        assert emergency["provider"] == "none"
        assert calls == [], "No-VPN mode must never call HAPP/AdGuard rotation."

        await coordinator.leave_generation()
        assert coordinator.active_generations == 0

    asyncio.run(exercise())


def test_gui_exposes_no_vpn_and_run_pipeline_disables_coordinator():
    assert '"Без VPN": "none"' in SOURCE
    assert "используется текущий сетевой маршрут" in SOURCE
    run_pipeline = _function("run_pipeline")
    source = ast.get_source_segment(SOURCE, run_pipeline)
    assert '_ACTIVE_FLOW_VPN_PROVIDER == "none"' in source
    assert "_FLOW_VPN_COORDINATOR = (" in source
    assert "else FlowVpnRotationCoordinator(_ACTIVE_FLOW_VPN_PROVIDER)" in source

def main():
    test_adguard_worker_success_result_is_decoded()
    test_adguard_worker_timeout_kills_child_and_returns_failure()
    test_drain_timeout_skips_rotation_and_grants_generation_lease()
    test_cancelled_hourly_rotation_releases_gate()
    test_emergency_rotation_drain_timeout_releases_gate()
    test_main_pipeline_delegates_adguard_ui_to_the_isolated_worker()
    test_no_vpn_mode_normalizes_without_falling_back_to_a_provider()
    test_no_vpn_mode_never_calls_any_rotation_callable()
    test_gui_exposes_no_vpn_and_run_pipeline_disables_coordinator()
    print("V88.10.14 VPN provider selection and bounded rotation regressions: PASS")


if __name__ == "__main__":
    main()
