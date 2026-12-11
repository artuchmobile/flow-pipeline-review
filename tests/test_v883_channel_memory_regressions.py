from __future__ import annotations

import ast
import difflib
import hashlib
import json
import os
import pathlib
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")
FUNCTIONS = {
    node.name: node for node in MODULE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}


class CaptureLog:
    def __init__(self):
        self.messages = []

    def info(self, *args, **kwargs):
        self.messages.append(("info", args))

    def warning(self, *args, **kwargs):
        self.messages.append(("warning", args))

    def error(self, *args, **kwargs):
        self.messages.append(("error", args))


def namespace(*names: str, **globals_: Any) -> dict[str, Any]:
    missing = [name for name in names if name not in FUNCTIONS]
    assert not missing, f"Missing V88.3 helpers: {missing}"
    nodes = [FUNCTIONS[name] for name in names]
    logger = globals_.pop("log", CaptureLog())
    values = {
        "Any": Any, "Path": Path, "re": re, "hashlib": hashlib, "json": json,
        "os": os, "threading": threading, "time": time, "uuid": uuid, "difflib": difflib,
        "CHANNEL_HISTORY_MAX_ENTRIES": 30,
        "CHANNEL_HISTORY_OVERLAP_WINDOW": 15,
        "CHANNEL_HISTORY_PROMPT_WINDOW": 10,
        "CHANNEL_HISTORY_AUDIO_COOLDOWN": 4,
        "CHANNEL_THUMBNAIL_CUES": (
            "warm amber left", "cool blue right", "slate shadow left",
            "golden hour right", "overcast steel left", "pine morning right",
        ),
        "_ATOMIC_WRITE_LOCKS": {},
        "_ATOMIC_WRITE_LOCKS_GUARD": threading.Lock(),
        "_CHANNEL_HISTORY_LOCKS": {},
        "_CHANNEL_HISTORY_LOCKS_GUARD": threading.Lock(),
        "now_iso": lambda: "2026-12-11T19:00:00+03:00",
        "log": logger,
    }
    values.update(globals_)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v883_isolated.py", "exec"), values)
    values["_test_log"] = logger
    return values


def test_history_atomic_read_write_dedup_and_30_entry_limit():
    ns = namespace(
        "atomic_write_json", "safe_channel_history_filename", "channel_history_file_path",
        "load_channel_history", "append_channel_history_record",
    )
    with tempfile.TemporaryDirectory(prefix="v883-history-") as directory:
        root = Path(directory)
        for index in range(33):
            ns["append_channel_history_record"]("channel/one", {
                "completed_at": f"2026-12-{index + 1:02d}T12:00:00+00:00",
                "project_name": f"project-{index}", "script_hash": f"sha-{index}",
                "title": f"Episode {index}",
            }, root)
        path = ns["channel_history_file_path"]("channel/one", root)
        assert path.is_file()
        assert re.fullmatch(r"channel_one_[0-9a-f]{12}\.json", path.name), path.name
        payload = json.loads(path.read_text(encoding="utf-8"))
        assert len(payload["entries"]) == 30
        assert payload["entries"][0]["project_name"] == "project-32"

        ns["append_channel_history_record"]("channel/one", {
            "completed_at": "2026-12-11T19:01:00+03:00",
            "project_name": "same-hash-new-project", "script_hash": "sha-32",
            "title": "Replacement",
        }, root)
        loaded = ns["load_channel_history"]("channel/one", root)["entries"]
        assert len(loaded) == 30
        assert sum(row["script_hash"] == "sha-32" for row in loaded) == 1
        assert next(row for row in loaded if row["script_hash"] == "sha-32")["project_name"] == "same-hash-new-project"

        ns["append_channel_history_record"]("channel/one", {
            "completed_at": "2026-12-11T19:02:00+03:00",
            "project_name": "project-31", "script_hash": "new-hash",
            "title": "Project name dedup",
        }, root)
        loaded = ns["load_channel_history"]("channel/one", root)["entries"]
        assert len(loaded) == 30
        assert sum(row["project_name"] == "project-31" for row in loaded) == 1
        assert next(row for row in loaded if row["project_name"] == "project-31")["script_hash"] == "new-hash"
        assert not list(root.glob("*.tmp"))
        assert ns["channel_history_file_path"]("channel/two", root) != path
        parallel_errors = []
        def append_parallel(index):
            try:
                ns["append_channel_history_record"]("parallel-series", {
                    "completed_at": f"2026-12-11T19:{index:02d}:00+00:00",
                    "project_name": f"parallel-{index}", "script_hash": f"parallel-hash-{index}",
                }, root)
            except Exception as exc:
                parallel_errors.append(exc)
        threads = [threading.Thread(target=append_parallel, args=(index,)) for index in range(12)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not parallel_errors, parallel_errors
        parallel_rows = ns["load_channel_history"]("parallel-series", root)["entries"]
        assert len(parallel_rows) == 12, len(parallel_rows)


def test_ambient_and_transition_sfx_rotation_obey_channel_cooldown():
    ns = namespace(
        "atomic_write_json", "safe_channel_history_filename", "channel_history_file_path",
        "load_channel_history", "append_channel_history_record", "channel_history_recent_asset_order",
        "_audio_rotation_candidates", "_ambient_asset_for_category", "select_transition_sfx_assets",
        "get_duration", "_estimate_sfx_peak_offset",
        CHANNEL_HISTORY_AUDIO_COOLDOWN=4,
        get_duration=lambda path: 1.2,
        _estimate_sfx_peak_offset=lambda path: 0.12,
    )
    with tempfile.TemporaryDirectory(prefix="v883-rotation-") as directory:
        root = Path(directory)
        history = root / "history"
        sfx_root = root / "assets" / "sfx_transitions"
        ambient_root = root / "assets" / "ambients" / "forest"
        sfx_root.mkdir(parents=True)
        ambient_root.mkdir(parents=True)
        for prefix in ("sub_hit", "whoosh_low"):
            for index in range(1, 6):
                (sfx_root / f"{prefix}_{index:02d}.mp3").write_bytes(b"mp3")
        for index in range(1, 6):
            (ambient_root / f"forest_{index:02d}.mp3").write_bytes(b"mp3")

        used = [
            "sub_hit_01.mp3", "sub_hit_02.mp3", "whoosh_low_01.mp3", "whoosh_low_02.mp3",
        ]
        for index in range(4):
            ns["append_channel_history_record"]("series-A", {
                "completed_at": f"2026-12-{10-index:02d}T12:00:00+00:00",
                "project_name": f"prior-{index}", "script_hash": f"prior-hash-{index}",
                "used_sfx": used, "used_ambients": ["forest_01.mp3", "forest_02.mp3"],
            }, history)

        recent_sfx = ns["channel_history_recent_asset_order"]("series-A", "used_sfx", 4, history)
        events = [
            {"time": 10.0, "transition": "whip_left"},
            {"time": 20.0, "transition": "whip_right"},
            {"time": 30.0, "transition": "whip_left"},
            {"time": 40.0, "transition": "fadeblack"},
            {"time": 50.0, "transition": "fadeblack"},
            {"time": 60.0, "transition": "fadeblack"},
        ]
        selected = ns["select_transition_sfx_assets"](
            events, root / "assets", project_key="new-project", channel_id="series-A",
            history_dir=history,
        )
        names = [Path(row["asset"]).name for row in selected]
        assert names
        assert not set(names) & set(recent_sfx), names
        assert all(names[index] != names[index - 1] for index in range(1, len(names))
                   if selected[index]["family"] == selected[index - 1]["family"]), names

        recent_ambients = ns["channel_history_recent_asset_order"]("series-A", "used_ambients", 4, history)
        categories = {"forest": sorted(ambient_root.glob("*.mp3"))}
        ambient = ns["_ambient_asset_for_category"](
            categories, "new-project", "forest", "catalog", recently_used=recent_ambients,
        )
        assert ambient.name not in recent_ambients, ambient.name


def test_title_description_and_thumbnail_prompts_get_channel_context_and_rotate_cues():
    history = [
        {"title": "Mateo And The Hidden Valley: A Forgotten Journey",
         "description_opening": "Somewhere beyond the mountains, a remarkable story begins.",
         "thumbnail_cue": "warm amber left"},
        {"title": "The Lost Map That Changed Everything",
         "description_opening": "For generations, people have wondered about this place.",
         "thumbnail_cue": "cool blue right"},
        {"title": "Inside The World's Oldest Harbour",
         "description_opening": "At the edge of the ancient coast, history comes alive.",
         "thumbnail_cue": "slate shadow left"},
    ]
    text_ns = namespace(
        "channel_history_prompt_context", "build_youtube_description_prompt",
        "generate_story_title_seed",
        CHANNEL_HISTORY_PROMPT_WINDOW=10,
        "call_text_api": lambda prompt: prompt_capture.append(prompt) or "The New Story",
        "clean_title_candidate": lambda value, max_chars=100: str(value)[:max_chars],
    )
    prompt_capture = []
    title_ns = text_ns
    title_ns["generate_story_title_seed"](
        "A sailor discovers a sealed archive beneath a lighthouse. The archive reveals a lost route.",
        "en", "Harbour", history,
    )
    title_prompt = prompt_capture[-1]
    description_prompt = title_ns["build_youtube_description_prompt"](
        "English", "A New Harbour Story", "A sailor finds an archive.", history,
    )
    for marker in ("Mateo And The Hidden Valley", "The Lost Map", "Somewhere beyond the mountains"):
        assert marker in title_prompt and marker in description_prompt, marker
    assert "do not repeat the same title syntax" in title_prompt
    assert "Do not begin with the same wording" in description_prompt

    cue_ns = namespace(
        "choose_channel_thumbnail_cue",
        CHANNEL_THUMBNAIL_CUES=(
            "warm amber left", "cool blue right", "slate shadow left",
            "golden hour right", "overcast steel left", "pine morning right",
        ),
    )
    cue = cue_ns["choose_channel_thumbnail_cue"]("series-A", "new-project", "script-sha", history)
    assert cue not in {row["thumbnail_cue"] for row in history[:3]}
    assert cue == cue_ns["choose_channel_thumbnail_cue"]("series-A", "new-project", "script-sha", history)

    requests = []
    thumb_ns = namespace(
        "get_thumbnail_hero_emotion_prompt", "get_thumbnail_dramatic_scene_prompt",
        "_call_thumbnail_prompt_with_retries",
        "visual_style_description", "visual_style_rules",
        "apply_minor_full_clothing_guard", "apply_visible_text_language_rule",
        "apply_youtube_content_safety_rules", "append_selected_visual_style",
        "_call_thumbnail_prompt_with_retries": lambda request, fallback, label: requests.append((label, request)) or "Generated thumbnail prompt",
        "visual_style_description": lambda *_args, **_kwargs: "realistic documentary",
        "visual_style_rules": lambda *_args, **_kwargs: "no lettering",
        "apply_minor_full_clothing_guard": lambda prompt, *_args, **_kwargs: prompt,
        "apply_visible_text_language_rule": lambda prompt, *_args, **_kwargs: prompt,
        "apply_youtube_content_safety_rules": lambda prompt, *_args, **_kwargs: prompt,
        "append_selected_visual_style": lambda prompt, *_args, **_kwargs: prompt,
    )
    bible = {"characters": [{"name": "Mateo", "narrative_role": "protagonist"}]}
    thumb_ns["get_thumbnail_hero_emotion_prompt"]("Mateo finds a sealed archive.", "The Archive", "en", bible, cue)
    thumb_ns["get_thumbnail_dramatic_scene_prompt"]("Mateo opens the archive.", "The Archive", "en", bible, cue)
    assert len(requests) == 2
    assert all(cue in request for _label, request in requests)
    assert cue in thumb_ns["get_thumbnail_hero_emotion_prompt"](
        "Mateo finds an archive.", "The Archive", "en", bible, cue,
    )


def test_variety_profile_is_bounded_deterministic_and_resume_stable():
    ns = namespace("build_channel_variety_profile", "initialize_channel_variety_profile")
    first = ns["build_channel_variety_profile"]("series", "project-one", "hash-one")
    second = ns["build_channel_variety_profile"]("series", "project-two", "hash-two")
    assert first != second
    for profile in (first, second):
        assert 0.28 <= profile["veo_share"] <= 0.38
        assert 0.25 <= profile["tts_chunk_pause_s"] <= 0.36
        assert -16.5 <= profile["ambient_gain_db"] <= -14.5
        look = profile["look_pass"]
        assert 1.01 <= look["contrast"] <= 1.04
        assert 0.96 <= look["saturation"] <= 1.00
        assert 2 <= look["noise_alls"] <= 4

    class State:
        def __init__(self):
            self.data = {}
            self.saves = 0

        def save(self):
            self.saves += 1

    state = State()
    saved = ns["initialize_channel_variety_profile"](state, "series", "project-one", "hash-one")
    saves = state.saves
    resumed = ns["initialize_channel_variety_profile"](state, "series", "project-one", "hash-one")
    assert saved == resumed == first
    assert state.saves == saves == 1



def test_variety_profile_is_scoped_to_each_project_without_shared_mutable_globals():
    functions = FUNCTIONS
    for function_name, argument in (
        ("build_unified_look_filter", "variety_profile"),
        ("add_subtitles_to_video", "variety_profile"),
        ("build_audio_mix_filter", "ambient_gain_db"),
        ("add_audio_to_video", "ambient_gain_db"),
    ):
        node = functions[function_name]
        argument_names = {arg.arg for arg in node.args.args + node.args.kwonlyargs}
        assert argument in argument_names, (function_name, argument)

    process = functions["process_project"]
    calls = [
        node for node in ast.walk(process)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    subtitle_calls = [node for node in calls if node.func.id == "add_subtitles_to_video"]
    audio_calls = [node for node in calls if node.func.id == "add_audio_to_video"]
    assert subtitle_calls and any(
        any(item.arg == "variety_profile" for item in call.keywords) for call in subtitle_calls
    )
    assert audio_calls and any(
        any(item.arg == "ambient_gain_db" for item in call.keywords) for call in audio_calls
    )
    assert "ACTIVE_VARIETY_PROFILE = dict(variety_profile)" not in SOURCE
    assert "CONTEXT_AMBIENT_GAIN_DB = float(variety_profile" not in SOURCE

def test_story_overlap_is_a_warning_and_never_raises_a_blocking_result():
    logger = CaptureLog()
    ns = namespace(
        "_channel_story_keywords", "detect_channel_history_overlap",
        CHANNEL_HISTORY_OVERLAP_WINDOW=15,
        log=logger,
    )
    script = (
        "Mateo discovers the abandoned lighthouse archive during a winter storm. "
        "The sealed archive contains the sailors journal, navigation charts, coastal maps, "
        "merchant letters, weather records, and a missing expedition account. "
        "Mateo follows the forgotten route across the northern harbour and returns the documents."
    )
    words = ns["_channel_story_keywords"](script, limit=60)
    result = ns["detect_channel_history_overlap"](script, [{
        "project_name": "earlier-lighthouse", "title": "The Lighthouse Archive",
        "script_hash": "older-hash", "story_fingerprint": script,
        "story_keywords": words, "completed_at": "2026-12-10T12:00:00+00:00",
    }], "new-script-hash")
    assert result["status"] == "warning", result
    assert result["similar_to"] == "earlier-lighthouse"
    assert result["shared_keywords"]
    warnings = [args for level, args in logger.messages if level == "warning"]
    assert warnings and "[Channel Memory] WARNING:" in warnings[-1][0]
    # The detector returns advice; callers can continue without an exception/stop signal.


def main():
    test_history_atomic_read_write_dedup_and_30_entry_limit()
    test_ambient_and_transition_sfx_rotation_obey_channel_cooldown()
    test_title_description_and_thumbnail_prompts_get_channel_context_and_rotate_cues()
    test_variety_profile_is_bounded_deterministic_and_resume_stable()
    test_variety_profile_is_scoped_to_each_project_without_shared_mutable_globals()
    test_story_overlap_is_a_warning_and_never_raises_a_blocking_result()
    print("V88.3 channel memory, anti-template, thumbnail, audio rotation and variety regressions: PASS")


if __name__ == "__main__":
    main()
