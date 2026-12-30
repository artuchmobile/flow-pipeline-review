from __future__ import annotations

import ast
import asyncio
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _thread_targets(node: ast.AST) -> set[str]:
    targets: set[str] = set()
    for item in ast.walk(node):
        if not isinstance(item, ast.Await):
            continue
        call = item.value
        if not (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and isinstance(call.func.value, ast.Name)
            and call.func.value.id == "asyncio"
            and call.func.attr == "to_thread"
            and call.args
        ):
            continue
        targets.add(ast.unparse(call.args[0]))
    return targets


def test_pipeline_version_and_finalization_scheduler_handoff():
    assert 'PIPELINE_VERSION = "2026-12-31-V88.10.18-CONDITIONAL-COMPACT-VIDEO-PROMPTS"' in SOURCE

    process = _function("process_project")
    process_text = ast.get_source_segment(SOURCE, process) or ""
    event_marker = "finalization_started_event.set()"
    assert event_marker in process_text
    event_pos = process_text.index(event_marker)
    yield_pos = process_text.find("await asyncio.sleep(0)", event_pos)
    assert yield_pos > event_pos, "The orchestrator must get a scheduling turn after finalization is announced."


def test_heavy_finalization_operations_are_offloaded():
    process = _function("process_project")
    targets = _thread_targets(process)

    required = {
        "concatenate_videos",
        "prepare_background_music",
        "add_audio_to_video",
        "generate_story_title_seed",
        "translate_and_paraphrase_title",
        "review_youtube_monetization_text",
        "call_text_api",
        "add_subtitles_to_video",
        "ensure_final_full_hd",
        "audit_mp4_container",
        "subprocess.run",
        "review_video_for_youtube",
        "review_image_with_cache",
        "normalize_preview_image_1280x720",
        "finalize_project_folder",
    }
    missing = sorted(required - targets)
    assert not missing, f"Blocking finalization calls still run on the asyncio event loop: {missing}"

    direct_blocking_calls = []
    direct_names = {name for name in required if "." not in name}
    for item in ast.walk(process):
        if not isinstance(item, ast.Call):
            continue
        if isinstance(item.func, ast.Name) and item.func.id in direct_names:
            direct_blocking_calls.append(item.func.id)
        elif (
            isinstance(item.func, ast.Attribute)
            and isinstance(item.func.value, ast.Name)
            and f"{item.func.value.id}.{item.func.attr}" in required
        ):
            direct_blocking_calls.append(f"{item.func.value.id}.{item.func.attr}")
    assert not direct_blocking_calls, (
        "Found synchronous heavy calls still executed directly inside process_project: "
        f"{direct_blocking_calls}"
    )


def test_thread_offload_keeps_async_workers_responsive():
    def blocking_finalizer():
        time.sleep(0.15)

    async def scenario():
        blocking_task = asyncio.create_task(asyncio.to_thread(blocking_finalizer))
        started = time.perf_counter()
        await asyncio.sleep(0.01)
        elapsed = time.perf_counter() - started
        await blocking_task
        assert elapsed < 0.10, (
            "The event loop was blocked while a simulated finalizer was running "
            f"({elapsed:.3f}s for a 0.01s event-loop sleep)."
        )

    asyncio.run(scenario())


def main():
    test_pipeline_version_and_finalization_scheduler_handoff()
    test_heavy_finalization_operations_are_offloaded()
    test_thread_offload_keeps_async_workers_responsive()
    print("V88.10.16 non-blocking project finalization regressions: PASS")


if __name__ == "__main__":
    main()
