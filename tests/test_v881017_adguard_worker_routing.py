from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def test_version_marker():
    assert 'PIPELINE_VERSION = "2026-12-31-V88.10.18-CONDITIONAL-COMPACT-VIDEO-PROMPTS"' in SOURCE


def test_adguard_fallback_paths_use_the_existing_isolated_worker():
    assert "rotate_adguard_windows_vpn" not in SOURCE

    worker = _function("_run_adguard_rotation_worker")
    assert isinstance(worker, ast.AsyncFunctionDef)
    worker_source = ast.get_source_segment(SOURCE, worker) or ""
    assert "asyncio.create_subprocess_exec" in worker_source
    assert "FLOW_ADGUARD_ROTATION_TIMEOUT_SECONDS" in worker_source
    assert "process.kill()" in worker_source
    assert "FLOW_ADGUARD_RESULT=" in worker_source

    calls = [
        node for node in ast.walk(MODULE)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_run_adguard_rotation_worker"
    ]
    # One coordinator path plus the two fallback call sites fixed in V88.10.17.
    assert len(calls) == 3, f"Expected 3 worker call sites, found {len(calls)}"


def test_no_direct_adguard_rotator_thread_calls_remain():
    assert "asyncio.to_thread(rotate_adguard_windows_vpn" not in SOURCE
    assert "from adguard_rotator import rotate_adguard_windows_vpn" not in SOURCE


def main():
    test_version_marker()
    test_adguard_fallback_paths_use_the_existing_isolated_worker()
    test_no_direct_adguard_rotator_thread_calls_remain()
    print("V88.10.17 AdGuard worker routing regressions: PASS")


if __name__ == "__main__":
    main()
