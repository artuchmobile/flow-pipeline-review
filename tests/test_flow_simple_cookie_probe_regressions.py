from __future__ import annotations

import ast
import threading
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _top_function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _method(name: str):
    for owner in MODULE.body:
        if isinstance(owner, ast.ClassDef):
            for node in owner.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name:
                    return node
    raise AssertionError(f"method not found: {name}")


CLAIM_NODE = _top_function("claim_flow_simple_cookie_probe_slot")
NAMESPACE = {
    "Any": Any,
    "FLOW_SIMPLE_COOKIE_PROBE_ENABLED": True,
}
exec(
    compile(ast.Module(body=[CLAIM_NODE], type_ignores=[]), "simple_probe_regression.py", "exec"),
    NAMESPACE,
)


class FakeManager:
    def __init__(self, used: int, limit: int = 20):
        self.used = used
        self.limit = limit
        self.parallel_state_lock = threading.RLock()
        self._flow_simple_cookie_probe_targets: set[str] = set()

    def media_quota_limit(self, kind: str) -> int:
        assert kind == "image"
        return self.limit

    def media_quota_used(self, profile_name: str, kind: str) -> int:
        assert profile_name == "pro_01"
        assert kind == "image"
        return self.used


def test_probe_claims_once_per_target_and_reserves_a_real_image():
    manager = FakeManager(used=18)
    claim = NAMESPACE["claim_flow_simple_cookie_probe_slot"]
    assert claim(manager, "scene-001.jpg", "pro_01") is True
    assert "scene-001.jpg" in manager._flow_simple_cookie_probe_targets
    assert claim(manager, "scene-001.jpg", "pro_01") is False


def test_probe_is_skipped_when_fewer_than_two_image_quota_units_remain():
    manager = FakeManager(used=19)
    claim = NAMESPACE["claim_flow_simple_cookie_probe_slot"]
    assert claim(manager, "scene-002.jpg", "pro_01") is False
    assert "scene-002.jpg" not in manager._flow_simple_cookie_probe_targets
    manager.used = 18
    assert claim(manager, "scene-002.jpg", "pro_01") is True


def test_parallel_workers_can_claim_only_one_probe_for_the_same_target():
    manager = FakeManager(used=10)
    claim = NAMESPACE["claim_flow_simple_cookie_probe_slot"]
    results: list[bool] = []
    result_lock = threading.Lock()

    def worker():
        value = claim(manager, "scene-parallel.jpg", "pro_01")
        with result_lock:
            results.append(value)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert results.count(True) == 1
    assert results.count(False) == 7


def test_probe_words_are_static_and_no_gemini_is_needed():
    prompts_node = next(
        node.value for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "FLOW_SIMPLE_COOKIE_PROBE_PROMPTS"
                for target in node.targets)
    )
    prompts = ast.literal_eval(prompts_node)
    assert isinstance(prompts, tuple)
    assert "cat" in prompts
    assert all(isinstance(word, str) and word.strip() and len(word.split()) == 1 for word in prompts)

    method_source = ast.get_source_segment(SOURCE, _method("_run_simple_cookie_image_probe"))
    assert "random.choice(FLOW_SIMPLE_COOKIE_PROBE_PROMPTS)" in method_source
    assert "call_text_api" not in method_source
    assert "rewrite_flow_prompt" not in method_source


def test_probe_is_observation_only_never_enters_download_or_scene_save_path():
    method_source = ast.get_source_segment(SOURCE, _method("_run_simple_cookie_image_probe"))
    assert "find_new_image_tile" in method_source
    assert "self.account_manager.mark_done(profile_name, \"image\")" in method_source
    assert "НЕ скачивается" in method_source

    tree = ast.parse(method_source)
    called_attributes = {
        node.func.attr for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    forbidden = {
        "_capture_flow_download_target",
        "open_download_menu",
        "wait_output_ready",
        "wait_download_from_click",
        "_right_click_exact_tile",
        "generate_image_to_file",
        "attach_reference_images",
    }
    assert not (called_attributes & forbidden)


def test_probe_failure_does_not_recursively_start_another_quic_recovery():
    rejection_source = ast.get_source_segment(SOURCE, _method("check_for_generation_rejection"))
    assert "_flow_simple_probe_in_progress" in rejection_source
    assert "Flow simple recovery probe itself received a new generic error" in rejection_source

    retry_source = ast.get_source_segment(SOURCE, _method("_generate_ready_tile_with_retry"))
    assert "except FlowGenerationFailedError as e:" in retry_source
    assert "await self._run_simple_cookie_image_probe()" in retry_source
    assert "if kind == \"image\"" in retry_source


def test_probe_target_key_is_scoped_to_real_image_target_and_retry_budget_is_reserved():
    entry_source = ast.get_source_segment(SOURCE, _top_function("generate_flow_with_failover"))
    assert "simple_probe_key=target_key" in entry_source
    assert "+ (1 if FLOW_SIMPLE_COOKIE_PROBE_ENABLED else 0)" in entry_source

    image_entry = ast.get_source_segment(SOURCE, _method("generate_image_to_file"))
    assert "simple_probe_key" in image_entry


def main():
    test_probe_claims_once_per_target_and_reserves_a_real_image()
    test_probe_is_skipped_when_fewer_than_two_image_quota_units_remain()
    test_parallel_workers_can_claim_only_one_probe_for_the_same_target()
    test_probe_words_are_static_and_no_gemini_is_needed()
    test_probe_is_observation_only_never_enters_download_or_scene_save_path()
    test_probe_failure_does_not_recursively_start_another_quic_recovery()
    test_probe_target_key_is_scoped_to_real_image_target_and_retry_budget_is_reserved()
    assert 'PIPELINE_VERSION = "2026-12-31-V88.10.18-CONDITIONAL-COMPACT-VIDEO-PROMPTS"' in SOURCE
    print("V88.10.16 Flow simple-cookie probe regressions: PASS")


if __name__ == "__main__":
    main()
