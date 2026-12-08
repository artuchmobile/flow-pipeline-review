from __future__ import annotations

import ast
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import wave
from array import array
from pathlib import Path
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")
FUNCTIONS = {
    node.name: node for node in MODULE.body
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
}


class _Log:
    def info(self, *args, **kwargs):
        return None

    def warning(self, *args, **kwargs):
        return None

    def error(self, *args, **kwargs):
        return None

    def exception(self, *args, **kwargs):
        return None


def _namespace(*names: str, **globals_: Any) -> dict[str, Any]:
    nodes = []
    missing = []
    for name in names:
        node = FUNCTIONS.get(name)
        if node is None:
            missing.append(name)
        else:
            nodes.append(node)
    assert not missing, f"Missing V88.2 helper functions: {missing}"
    ns = {
        "Any": Any,
        "Path": Path,
        "re": re,
        "json": json,
        "hashlib": hashlib,
        "math": math,
        "os": os,
        "subprocess": subprocess,
        "wave": wave,
        "array": array,
        "log": _Log(),
    }
    nested_globals = globals_.pop("globals_", {})
    if isinstance(nested_globals, dict):
        ns.update(nested_globals)
    ns.update(globals_)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v88_2_helpers.py", "exec"), ns)
    return ns


def _function_source(name: str) -> str:
    node = FUNCTIONS[name]
    return ast.get_source_segment(SOURCE, node) or ""


def _simple_scene_cast(texts: tuple[str, ...]) -> str | None:
    for text in texts:
        match = re.search(r"\bCAST\s*=\s*(NONE|PROTAGONIST|SUPPORTING|BOTH)\b", str(text), re.I)
        if match:
            return match.group(1).upper()
    return None


def _alias_visible(entry: dict[str, Any], scene: str) -> bool:
    values = [str(entry.get("name", ""))]
    aliases = entry.get("aliases", [])
    values.extend(aliases if isinstance(aliases, list) else [])
    return any(value and value.casefold() in scene.casefold() for value in values)


def _ffprobe_duration(path: Path) -> float:
    return float(subprocess.check_output([
        shutil.which("ffprobe") or "ffprobe", "-v", "error",
        "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(path),
    ], text=True).strip())


def _valid_audio(path: Path) -> bool:
    return path.is_file() and path.stat().st_size > 44 and _ffprobe_duration(path) > 0.05


def _rms_db(samples: array) -> float:
    if not samples:
        return -120.0
    rms = math.sqrt(sum(float(v) * float(v) for v in samples) / len(samples))
    return 20.0 * math.log10(max(rms / 32768.0, 1e-9))


def test_cast_none_environment_guard_does_not_invent_people():
    ns = _namespace(
        "_is_descriptive_environment_scene",
        globals_={
            "_scene_subject_text": lambda value: str(value or ""),
            "_text_mentions_character": lambda text, entry: (
                str(entry.get("name", "")).casefold() in str(text).casefold()
            ),
        },
    )
    guard = ns["_is_descriptive_environment_scene"]
    bible = {"characters": [{"name": "Mateo", "aliases": ["Mateo"]}]}

    for scene in (
        "The lighthouse stands alone on a cliff above the empty coast.",
        "A clay hut interior with rough adobe walls, a low table and warm lamplight.",
        "Rain and fog cover the mountain valley; no person is present.",
        "На скале стоит старый маяк, ветер гонит туман вдоль берега.",
        "Пустая глиняная хижина, деревянная дверь, стены из высушенной глины.",
    ):
        assert guard(scene, bible), scene

    assert not guard("Mateo walks into the lighthouse and opens the wooden door.", bible)
    assert not guard("Mateo looks toward the storm and says he will return.", bible)
    assert not guard("The lighthouse keeper stands alone in the lantern room.", bible)

    scene_plan = _function_source("generate_scene_plan")
    assert "mode == \"NONE\"" in scene_plan
    assert "not _is_descriptive_environment_scene(current, character_bible)" in scene_plan
    assert "mode = corrected_mode" in scene_plan


def test_secondary_character_reference_wins_over_protagonist_fallback():
    refs = _namespace(
        "references_for_scene",
        "location_reference_for_scene",
        "_location_alias_values",
        globals_={
            "MAX_PRIMARY_CHARACTER_REFERENCES": 4,
            "LOCATION_REFERENCE_MAX_COUNT": 2,
            "LOCATION_REFERENCE_MIN_SCENES": 4,
            "_alias_count": lambda text, alias: 1 if str(alias).casefold() in str(text).casefold() else 0,
            "_scene_cast_mode": lambda *texts: _simple_scene_cast(texts),
            "_scene_reference_subject_text": lambda *texts: " ".join(
                re.sub(r"\bCAST\s*=\s*(?:NONE|PROTAGONIST|SUPPORTING|BOTH)\b", " ", str(t), flags=re.I)
                for t in texts
            ),
            "_is_detail_only_scene": lambda text: False,
            "_normalize_character_match_text": lambda text: str(text or "").casefold(),
            "_character_transliteration_aliases": lambda value: [],
            "_scene_character_is_explicitly_visible": lambda entry, scene, all_entries=None: _alias_visible(entry, scene),
            "_scene_reference_aliases": lambda entry, all_entries=None: [
                str(entry.get("name", "")), *entry.get("aliases", [])
            ],
            "is_valid_image": lambda path: Path(path).is_file() and Path(path).stat().st_size > 0,
            "log": _Log(),
        },
    )
    with tempfile.TemporaryDirectory(prefix="v882-character-refs-") as directory:
        root = Path(directory)
        mateo = root / "MATEO.jpg"
        nube = root / "NUBE.jpg"
        mateo.write_bytes(b"mateo reference")
        nube.write_bytes(b"nube reference")
        location_ref = root / "LIGHTHOUSE.jpg"
        location_ref.write_bytes(b"location reference")
        bible = {"characters": [
            {
                "id": "mateo", "name": "Mateo", "aliases": ["Mateo"],
                "narrative_role": "protagonist", "visual_reference_priority": "primary",
                "kind": "human", "reference_image_path": str(mateo),
            },
            {
                "id": "nube", "name": "Nube", "aliases": ["Nube"],
                "narrative_role": "animal companion", "visual_reference_priority": "supporting",
                "kind": "animal", "reference_image_path": str(nube),
            },
        ]}
        choose = refs["references_for_scene"]

        solo = choose(bible, "CAST=PROTAGONIST", "Nube trots alone along the dusty road.")
        assert solo == [nube], [path.name for path in solo]

        together = choose(bible, "CAST=BOTH", "Mateo walks beside Nube.")
        assert together == [mateo, nube], [path.name for path in together]

        supporting = choose(bible, "CAST=SUPPORTING", "Nube stands beside the fence.")
        assert supporting == [nube], [path.name for path in supporting]

        location_bible = {"locations": [{
            "name": "Cliff Lighthouse", "aliases": ["the lighthouse"],
            "scene_occurrences": 4, "reference_image_path": str(location_ref),
        }]}
        empty_scene = choose(
            bible, "CAST=NONE", "An empty view of the Cliff Lighthouse at dawn.",
            location_bible=location_bible,
        )
        assert empty_scene == [location_ref], [path.name for path in empty_scene]


def test_metaphor_and_pitch_black_face_sanitizer_is_explicit_and_idempotent():
    ns = _namespace("enforce_story_literal_visual_rules",
                    globals_={"STORY_LITERAL_VISUAL_RULE_MARKER": "V88.2 LITERAL VISUAL SEMANTICS:"})
    sanitize = ns["enforce_story_literal_visual_rules"]
    result = sanitize("A dramatic close-up of a traveller.", "His silhouette was thin as a thread; like a bird on a bone.")
    lowered = result.casefold()
    assert "literal visual semantics" in lowered
    assert "thin as a thread" in lowered
    assert "stone monolith" in lowered
    assert "flat pitch-black fill" in lowered
    assert "#000000" in result
    assert "readable contours" in lowered or "forehead" in lowered
    assert sanitize(result, "ignored") == result
    assert "ANTI-METAPHOR / REAL SUBJECT LOCK" in _function_source("generate_video_prompt")
    assert "ANTI-METAPHOR / REAL SUBJECT LOCK" in _function_source("generate_image_prompt")
    assert "FACE-SHADOW FAILURE PREVENTION" in _function_source("generate_video_prompt")
    assert "FACE-SHADOW FAILURE PREVENTION" in _function_source("generate_image_prompt")


def test_location_bible_limit_lock_and_sha8_reference_names():
    response = {
        "locations": [
            {"id": "cliff-lighthouse", "name": "Cliff Lighthouse", "aliases": ["the lighthouse"],
             "architecture": "round stone tower", "materials": "weathered granite",
             "lighting": "cold sea light", "palette": "slate grey and muted ochre",
             "location_lock": "Round granite tower, narrow lantern room, iron balcony and slate path."},
            {"id": "clay-hut", "name": "Clay Hut", "aliases": ["the hut"],
             "architecture": "single-room adobe dwelling", "materials": "sun-dried clay and timber",
             "lighting": "warm low window light", "palette": "earth ochre and dark walnut",
             "location_lock": "Low adobe walls, timber rafters and one small west-facing window."},
            {"id": "third-location", "name": "Third Place", "aliases": ["third place"]},
        ]
    }
    ns = _namespace(
        "analyze_location_bible",
        "_location_alias_values",
        "location_reference_filename",
        "location_lock_for_scene",
        "apply_location_prompt_lock",
        globals_={
            "LOCATION_BIBLE_VERSION": 1,
            "LOCATION_REFERENCE_MAX_COUNT": 2,
            "LOCATION_REFERENCE_MIN_SCENES": 4,
            "LOCATION_PROMPT_LOCK_MARKER": "V88.2 LOCATION LOCK:",
            "ACTIVE_VISUAL_STYLE_ID": "realistic",
            "normalize_visual_style": lambda value: "realistic",
            "safe_name": lambda value, fallback="x", max_length=80: re.sub(r"[^A-Za-z0-9_-]+", "_", value)[:max_length] or fallback,
            "call_text_api": lambda prompt: json.dumps(response, ensure_ascii=False),
            "_scene_subject_text": lambda value: str(value or ""),
            "_alias_count": lambda text, alias: (
                1 if str(alias).casefold() in str(text).casefold() else 0
            ),
            "log": _Log(),
        },
    )
    bible = ns["analyze_location_bible"](
        "The Cliff Lighthouse is visited repeatedly. The Clay Hut is the family home.",
        {"country": "Mexico"},
    )
    assert len(bible["locations"]) == 2, bible
    lighthouse, hut = bible["locations"]
    first = ns["location_reference_filename"](lighthouse)
    second = ns["location_reference_filename"](hut)
    assert re.fullmatch(r".+_[0-9a-f]{8}\.jpg", first), first
    assert re.fullmatch(r".+_[0-9a-f]{8}\.jpg", second), second
    assert first != second

    lock = ns["location_lock_for_scene"](
        {"locations": [lighthouse, hut]},
        "A wide shot of the Cliff Lighthouse above the crashing ocean.",
    )
    assert "Cliff Lighthouse" in lock and "weathered granite" in lock
    prompt = ns["apply_location_prompt_lock"](
        "An empty establishing view.",
        {"locations": [lighthouse]},
        "The Cliff Lighthouse emerges from sea fog.",
    )
    assert "V88.2 LOCATION LOCK:" in prompt
    assert "iron balcony" in prompt
    assert ns["LOCATION_REFERENCE_MIN_SCENES"] == 4 if "LOCATION_REFERENCE_MIN_SCENES" in ns else (
        "LOCATION_REFERENCE_MIN_SCENES = 4" in SOURCE
    )
    assert "occurrence_count < LOCATION_REFERENCE_MIN_SCENES" in SOURCE
    assert "reference_image_path" in _function_source("ensure_location_reference_images")


def test_setting_text_language_is_independent_of_narration_language():
    ns = _namespace("resolve_setting_text_language", "apply_setting_text_language_rule",
                    globals_={"SETTING_TEXT_LANGUAGE_MARKER": "SETTING-BASED VISIBLE TEXT LANGUAGE:"})
    resolve = ns["resolve_setting_text_language"]
    apply = ns["apply_setting_text_language_rule"]
    assert resolve({"country": "Mexico"}, "Narration is in Russian") == "es"
    assert resolve({"country": "United States"}, "Narration is in Russian") == "en"
    assert resolve({"country": "Poland"}, "Narration is in Russian") == "pl"

    mexico_prompt = apply(
        "A street market; VISIBLE SCENE TEXT LANGUAGE: Russian",
        {"country": "Mexico"},
        "Русская озвучка. Улица в Мехико.",
    )
    assert "Spanish" in mexico_prompt
    assert "Cyrillic/Russian" in mexico_prompt
    assert "Russian\n" not in mexico_prompt
    unknown = apply("An old street sign.", {"country": "Unknown"}, "Narration in Russian")
    assert "UNRESOLVED" in unknown and "NO READABLE WRITING" in unknown


def test_tts_chunks_are_levelled_and_joined_without_trimming():
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    assert ffmpeg and ffprobe, "FFmpeg/FFprobe are required for V88.2 audio regression"

    ns = _namespace(
        "level_and_join_tts_chunks",
        globals_={
            "FFMPEG_BIN": ffmpeg,
            "is_valid_audio": _valid_audio,
            "get_duration": _ffprobe_duration,
        },
    )
    with tempfile.TemporaryDirectory(prefix="v882-tts-level-") as directory:
        root = Path(directory)
        quiet = root / "quiet.wav"
        loud = root / "loud.wav"
        output = root / "levelled.wav"
        for frequency, gain, destination in ((440, 0.12, quiet), (660, 0.80, loud)):
            subprocess.run([
                ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-i", f"sine=frequency={frequency}:duration=2",
                "-af", f"volume={gain}", "-ar", "44100", "-ac", "1",
                "-c:a", "pcm_s16le", str(destination),
            ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

        source_duration = _ffprobe_duration(quiet) + _ffprobe_duration(loud)
        assert ns["level_and_join_tts_chunks"]([quiet, loud], output, 0.30)
        duration = _ffprobe_duration(output)
        assert duration >= source_duration + 0.30 - 0.025, (duration, source_duration)
        assert duration <= source_duration + 0.30 + 0.06, duration

        with wave.open(str(output), "rb") as stream:
            assert stream.getframerate() == 44100 and stream.getnchannels() == 1
            frames = stream.readframes(stream.getnframes())
        samples = array("h")
        samples.frombytes(frames)
        quiet_slice = samples[int(0.45 * 44100):int(1.55 * 44100)]
        loud_slice = samples[int(2.75 * 44100):int(3.85 * 44100)]
        assert abs(_rms_db(quiet_slice) - _rms_db(loud_slice)) < 3.0, (
            _rms_db(quiet_slice), _rms_db(loud_slice)
        )
        assert "VOICE DELIVERY ANCHOR V88.2" in SOURCE
        tts_source = _function_source("text_to_speech_gemini")
        assert '"speechMetadata": {' in tts_source
        assert '"speech_metadata": {' not in tts_source
        assert "level_and_join_tts_chunks(valid_chunks, raw_audio" in SOURCE


def test_whisper_chapters_threshold_timecodes_and_description_block():
    ns = _namespace(
        "build_youtube_chapters",
        "append_youtube_chapters_block",
        "_youtube_chapter_title",
        globals_={
            "_chapter_title_for_language": lambda index, language: [
                "Начало истории", "Новый этап", "Смена обстоятельств",
                "Дальнейший путь", "Важные события", "Последствия", "Итог",
            ][min(index, 6)],
        },
    )
    segments = [
        {"start": float(second), "end": float(second + 8),
         "text": f"The lighthouse keeper returns to the cliff as the storm changes at minute {second // 60}."}
        for second in range(0, 480, 10)
    ]
    chapters = ns["build_youtube_chapters"](segments, 480.0, "ru")
    assert 4 <= len(chapters) <= 7, chapters
    assert chapters[0]["timecode"] == "00:00"
    assert all(chapter["segment_index"] is None or chapter["time"] >= 8 for chapter in chapters)
    assert ns["build_youtube_chapters"](segments, 479.99, "ru") == []

    description = ns["append_youtube_chapters_block"]("A spoiler-free story description.", chapters)
    assert "Chapters:\n00:00 " in description
    assert description.count("Chapters:") == 1
    description2 = ns["append_youtube_chapters_block"](description, chapters)
    assert description2.count("Chapters:") == 1
    assert len(re.findall(r"(?m)^\d{2}:\d{2} ", description2)) == len(chapters)


def test_ctr_thumbnail_concepts_manifest_and_preview_reference_compatibility():
    ns = _namespace(
        "get_thumbnail_hero_emotion_prompt",
        "get_thumbnail_dramatic_scene_prompt",
        "get_project_protagonist_reference",
        "get_thumbnail_secondary_reference_paths",
        "build_thumbnail_ab_test_manifest",
        "prepare_thumbnail_flow_reference_paths",
        globals_={
            "visual_style_description": lambda kind: "cinematic documentary realism",
            "append_selected_visual_style": lambda prompt, kind: prompt,
            "apply_youtube_content_safety_rules": lambda prompt, kind: prompt,
            "apply_visible_text_language_rule": lambda prompt, lang: prompt,
            "call_text_api": lambda prompt: "A story-grounded cinematic thumbnail concept.",
            "get_project_hero_etalon": lambda analysis: (None, None),
            "is_valid_image": lambda path: Path(path).is_file() and Path(path).stat().st_size > 0,
            "_character_mention_count": lambda story, entry, all_entries: (
                7 if entry.get("name") == "Nube" and "Nube" in story else 0
            ),
            "make_unique_flow_preview_reference_copy": lambda path, work_dir: (
                Path(work_dir) / ("PREVIEW_REF_" + hashlib.sha256(Path(path).read_bytes()).hexdigest()[:8] + ".jpg")
            ),
        },
    )
    hero_prompt = ns["get_thumbnail_hero_emotion_prompt"](
        "Mateo discovers the missing key beside his donkey Nube.", "The Lost Key", "ru"
    )
    dramatic_prompt = ns["get_thumbnail_dramatic_scene_prompt"](
        "Mateo confronts the storm at the lighthouse as Nube waits by the gate.", "The Lost Key", "ru"
    )
    assert "HERO EMOTION LOCK" in hero_prompt
    assert "three-quarter" in hero_prompt and "never show the hero only from behind" in hero_prompt
    assert "DRAMATIC SCENE LOCK" in dramatic_prompt and "no text" in dramatic_prompt.casefold()

    with tempfile.TemporaryDirectory(prefix="v882-thumbnail-manifest-") as directory:
        root = Path(directory)
        hero, nube, source = root / "MATEO.jpg", root / "NUBE.jpg", root / "scene_0007.jpg"
        for path in (hero, nube, source):
            path.write_bytes(path.name.encode("utf-8"))
        analysis = {"character_bible": {"characters": [
            {"name": "Mateo", "narrative_role": "protagonist", "visual_reference_priority": "primary",
             "kind": "human", "reference_image_path": str(hero)},
            {"name": "Nube", "narrative_role": "animal companion", "visual_reference_priority": "supporting",
             "kind": "animal", "reference_image_path": str(nube)},
        ]}}
        selected_hero, selected_hero_entry = ns["get_project_protagonist_reference"](analysis)
        secondary_refs = ns["get_thumbnail_secondary_reference_paths"](
            analysis, "Mateo finds the key while Nube waits beside him.", selected_hero, limit=1,
        )
        assert selected_hero == hero and selected_hero_entry["name"] == "Mateo"
        assert secondary_refs == [nube]
        manifest = ns["build_thumbnail_ab_test_manifest"](
            root,
            hero_prompt, dramatic_prompt, "Preserve the selected original preview composition.",
            [selected_hero, *secondary_refs], [selected_hero, *secondary_refs],
            [source, selected_hero, *secondary_refs],
        )
        names = {Path(item["path"]).name for item in manifest}
        assert names == {
            "Thumbnail_A_Hero_Emotion.jpg",
            "Thumbnail_B_Dramatic_Scene.jpg",
            "Preview_Similar_To_Original.jpg",
        }
        assert Path(manifest[0]["reference_images"][0]) == hero
        assert nube in [Path(item) for item in manifest[0]["reference_images"]]
        assert Path(manifest[2]["reference_images"][0]) == source

        hash_ns = ns["prepare_thumbnail_flow_reference_paths"]
        # The primary selected scene frame is converted to the content-hash upload name.
        upload, temporary = hash_ns([source, hero], root / "work")
        expected_hash = hashlib.sha256(source.read_bytes()).hexdigest()[:8]
        assert upload[0].name == f"PREVIEW_REF_{expected_hash}.jpg"
        assert upload[1] == hero
        assert temporary == [upload[0]]

    assert "len(expected_thumbnail_paths) != 3" in SOURCE
    assert "preview_image_has_delivery_size(item)" in SOURCE
    assert "THUMBNAIL_A_HERO_EMOTION.JPG" in SOURCE.upper()


def test_v84_to_v88_1_mechanism_and_workflow_regression_coverage_is_retained():
    required_markers = (
        "FLOW_PARALLEL_WORKERS = 2",
        "FLOW_FILE_DIALOG_LOCK",
        "PREVIEW_REF_",
        "setting_era_lock",
        "atomic_write_json",
        "proofread_whisper_segments",
        "SLIDE_MAX_DUR = 9.5",
        "PARALLAX_FALLBACK_RENDER_VERSION",
        "Unified Look Pass",
        "MAX_ALIGNMENT_PAD_SECONDS",
        "freezedetect=",
        "h264_nvenc",
        "profile_lease_owners",
    )
    missing = [marker for marker in required_markers if marker not in SOURCE]
    assert not missing, f"V84-V88.1 mechanisms removed: {missing}"
    assert 'PIPELINE_VERSION = "2026-12-08-V88.2-' in SOURCE
    assert "V88.2" in SOURCE
    assert "telegram_notification" not in SOURCE.casefold()
    process_project = _function_source("process_project")
    assert "await ensure_location_reference_images" in process_project
    assert "build_youtube_chapters" in process_project
    assert "build_thumbnail_ab_test_manifest" in process_project
    workflow = (ROOT / ".github" / "workflows" / "v87-6-regression.yml").read_text(encoding="utf-8")
    for retained in (
        "tests/test_v87_2_regressions.py",
        "tests/test_v875_regressions.py",
        "tests/test_v876_regressions.py",
        "tests/test_v881_parallel_regressions.py",
        "tests/test_v882_story_and_ctr_regressions.py",
    ):
        assert retained in workflow, retained


def main():
    test_cast_none_environment_guard_does_not_invent_people()
    test_secondary_character_reference_wins_over_protagonist_fallback()
    test_metaphor_and_pitch_black_face_sanitizer_is_explicit_and_idempotent()
    test_location_bible_limit_lock_and_sha8_reference_names()
    test_setting_text_language_is_independent_of_narration_language()
    test_tts_chunks_are_levelled_and_joined_without_trimming()
    test_whisper_chapters_threshold_timecodes_and_description_block()
    test_ctr_thumbnail_concepts_manifest_and_preview_reference_compatibility()
    test_v84_to_v88_1_mechanism_and_workflow_regression_coverage_is_retained()
    print("V88.2 story continuity, TTS, chapters, setting text and CTR thumbnail regressions: PASS")


if __name__ == "__main__":
    main()
