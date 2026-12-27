from __future__ import annotations

import ast
import asyncio
import copy
import difflib
import hashlib
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import unicodedata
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


def _constant_value(name: str) -> Any:
    for node in MODULE.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in node.targets
        ):
            return ast.literal_eval(node.value)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == name:
            return ast.literal_eval(node.value)
    raise AssertionError(f"Missing literal constant in flow_pipeline.py: {name}")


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
    # Production prompt builders gained small shared guards; include those dependencies
    # when legacy isolated fixtures extract the builders by name.
    dependencies = set()
    if any(name in {"generate_image_prompt", "generate_video_prompt"} for name in names):
        dependencies.add("apply_cast_none_no_people_guard")
    if "apply_cast_none_no_people_guard" in names:
        dependencies.update({
            "scene_crowd_bg", "_scene_plan_parts", "_scene_plan_marker_value",
            "_strip_scene_plan_metadata", "_scene_has_crowd_markers",
            "normalize_location_scope", "infer_location_scope",
            "normalize_shot_framing", "_scene_cast_mode",
        })
    if any(name in {
        "references_for_scene", "location_reference_for_scene",
        "resolve_location_for_scene", "apply_location_prompt_lock",
    } for name in names):
        dependencies.update({
            "_animal_reference_species_family", "_should_attach_animal_reference",
            "should_apply_location_lock", "scene_location_scope",
            "normalize_location_scope", "infer_location_scope",
            "_scene_plan_marker_value",
        })
    if "add_reference_usage_instruction" in names:
        dependencies.update({
            "scene_shot_framing", "normalize_shot_framing", "_scene_plan_marker_value",
        })
    if any(name in {"get_thumbnail_hero_emotion_prompt", "get_thumbnail_dramatic_scene_prompt", "get_thumbnail_prompt_2"} for name in names):
        dependencies.add("_call_thumbnail_prompt_with_retries")
    for dependency in sorted(dependencies):
        if dependency not in names:
            node = FUNCTIONS.get(dependency)
            if node is not None:
                nodes.append(node)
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
        "unicodedata": unicodedata,
        "copy": copy,
        "difflib": difflib,
    }
    ns.update({
        "LOCATION_SCOPE_VALUES": _constant_value("LOCATION_SCOPE_VALUES"),
        "SHOT_FRAMING_VALUES": _constant_value("SHOT_FRAMING_VALUES"),
        "SHOT_FRAMING_INSTRUCTIONS": _constant_value("SHOT_FRAMING_INSTRUCTIONS"),
        "CHANNEL_THUMBNAIL_STYLE_PROFILES": _constant_value("CHANNEL_THUMBNAIL_STYLE_PROFILES"),
    })
    nested_globals = globals_.pop("globals_", {})
    if isinstance(nested_globals, dict):
        ns.update(nested_globals)
    ns.update(globals_)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v88_2_helpers.py", "exec"), ns)
    return ns


def _function_source(name: str) -> str:
    node = FUNCTIONS[name]
    return ast.get_source_segment(SOURCE, node) or ""


def _simple_scene_cast(*texts: str) -> str | None:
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
    assert '_scene_requires_populated_humans(current, description, character_bible)' in scene_plan
    assert 'mode = "SUPPORTING"' in scene_plan


def test_secondary_character_reference_wins_over_protagonist_fallback():
    refs = _namespace(
        "references_for_scene",
        "location_reference_for_scene",
        "_location_alias_values",
        "resolve_location_for_scene", "_location_tokens",
        globals_={
            "MAX_PRIMARY_CHARACTER_REFERENCES": 4,
            "LOCATION_REFERENCE_MAX_COUNT": 2,
            "LOCATION_REFERENCE_MIN_SCENES": 4,
            "LOCATION_REFERENCE_DETAIL_MARKERS": ("close-up", "close up", "extreme close-up", "extreme close up", "detail shot", "macro", "roof", "ceiling", "hearth", "stove", "table", "basket", "hands", "object", "texture", "doorway close", "крыша", "потолок", "очаг", "печь", "стол", "корзина", "руки", "предмет", "текстура", "крупный план", "макро", "детальный кадр"),
            "LOCATION_REFERENCE_WIDE_MARKERS": ("establishing", "wide shot", "wide view", "long shot", "общий план", "дальний план", "установочный кадр", "панорамный план"),
            "_LOCATION_STOPWORDS": {"the", "and", "of", "a", "an", "to", "in", "on", "at", "и", "в", "на", "у"},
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
                    globals_={"STORY_LITERAL_VISUAL_RULE_MARKER": "V88.2 LITERAL VISUAL SEMANTICS:",
                              "ANIMAL_SIMILE_VISUAL_LOCK": "ANIMAL-SIMILE NON-MATERIALIZATION: comparisons are light and shadow only."})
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
        "_location_alias_values", "_location_tokens", "resolve_location_for_scene",
        "location_reference_filename",
        "location_lock_for_scene",
        "apply_location_prompt_lock",
        globals_={
            "LOCATION_BIBLE_VERSION": 2,
            "LOCATION_REFERENCE_MAX_COUNT": 2,
            "LOCATION_REFERENCE_MIN_SCENES": 4,
            "_LOCATION_STOPWORDS": {"the", "and", "of", "a", "an", "to", "in", "on", "at", "и", "в", "на", "у"},
            "LOCATION_PROMPT_LOCK_MARKER": "V88.2.1 LOCATION LOCK:",
            "ACTIVE_VISUAL_STYLE_ID": "realistic",
            "normalize_visual_style": lambda value: "realistic",
            "_current_visual_style_id": lambda: "realistic",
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
    assert "V88.2.1 LOCATION LOCK:" in prompt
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
        "_is_minor_character", "apply_minor_full_clothing_guard",
        "get_thumbnail_hero_emotion_prompt",
        "get_thumbnail_dramatic_scene_prompt",
        "get_project_protagonist_reference",
        "get_thumbnail_secondary_reference_paths",
        "build_thumbnail_ab_test_manifest",
        "prepare_thumbnail_flow_reference_paths",
        globals_={
            "visual_style_description": lambda kind: "cinematic documentary realism",
            "MINOR_FULL_CLOTHING_RULE": "MINOR FULL-CLOTHING REQUIREMENT: every minor wears a complete shirt or tunic AND knee-length or full-length trousers/pants or a skirt with secure full coverage. Never show a minor bare-legged below a long shirt/tunic.",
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
        "FLOW_PARALLEL_WORKERS = 4",
        "FLOW_FILE_DIALOG_LOCK",
        "PREVIEW_REF_",
        "setting_era_lock",
        "atomic_write_json",
        "proofread_whisper_segments",
        "resolve_location_for_scene",
        "_sync_whisper_word_timings",
        "MINOR FULL-CLOTHING REQUIREMENT",
        "ANIMAL-SIMILE NON-MATERIALIZATION",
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
    assert (
        'PIPELINE_VERSION = "2026-12-27-V88.10.6-HAPP-LAST-RESORT-FLOW-ROTATION"' in SOURCE
        or any(
            f'PIPELINE_VERSION = "2026-12-24-{version}-' in SOURCE
            for version in ("V88.10.2", "V88.10.3", "V88.10.4", "V88.10.5")
        )
    )
    assert "V88.2.1" in SOURCE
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



def test_v8821_location_alias_resolver_counts_locks_and_cast_none_reference():
    ns = _namespace(
        "_location_alias_values", "_location_tokens", "resolve_location_for_scene", "location_marker_for_scene",
        "count_location_scene_occurrences", "location_lock_for_scene", "apply_location_prompt_lock",
        "location_reference_for_scene", "references_for_scene",
        globals_={
            "LOCATION_REFERENCE_MAX_COUNT": 2, "LOCATION_REFERENCE_MIN_SCENES": 4,
            "ENABLE_LOCATION_IMAGE_REFERENCES": True,
            "LOCATION_REFERENCE_DETAIL_MARKERS": ("close-up", "close up", "extreme close-up", "extreme close up", "detail shot", "macro", "roof", "ceiling", "hearth", "stove", "table", "basket", "hands", "object", "texture", "doorway close", "крыша", "потолок", "очаг", "печь", "стол", "корзина", "руки", "предмет", "текстура", "крупный план", "макро", "детальный кадр"),
            "LOCATION_REFERENCE_WIDE_MARKERS": ("establishing", "wide shot", "wide view", "long shot", "общий план", "дальний план", "установочный кадр", "панорамный план"),
            "LOCATION_PROMPT_LOCK_MARKER": "V88.2.1 LOCATION LOCK:",
            "_LOCATION_STOPWORDS": {"the", "and", "of", "a", "an", "to", "in", "on", "at", "и", "в", "на", "у"},
            "_scene_subject_text": lambda value: str(value or ""),
            "_scene_reference_subject_text": lambda *values: " ".join(str(v or "") for v in values),
            "_scene_cast_mode": _simple_scene_cast,
            "is_valid_image": lambda path: Path(path).is_file() and Path(path).stat().st_size > 0,
            "log": _Log(),
            "unicodedata": unicodedata,
        },
    )
    with tempfile.TemporaryDirectory(prefix="v8821-location-") as directory:
        ref = Path(directory) / "MATEO_FAMILY_HUT.jpg"
        ref.write_bytes(b"location ref")
        bible = {"locations": [{
            "id": "LOC_2", "name": "Mateo's Family Hut",
            "aliases": ["adobe hut", "hut interior", "clay hut", "dilapidated hut", "хижина"],
            "architecture": "low adobe walls and timber rafters",
            "materials": "sun-dried clay and rough wood",
            "location_lock": "Low adobe walls, timber rafters, a single narrow doorway.",
            "scene_occurrences": 0, "reference_image_path": str(ref),
        }]}
        scenes = [
            "CAST=NONE | LOCATION=NONE | A dilapidated hut interior with low rafters.",
            "CAST=NONE | LOCATION=NONE | An empty adobe hut with a clay floor.",
            "CAST=NONE | LOCATION=LOC_2 | Warm light falls across the hut interior.",
            "CAST=NONE | LOCATION=LOC_2 | A view of Mateo's Family Hut at dusk.",
        ]
        counts = ns["count_location_scene_occurrences"](bible, scenes)
        assert counts["LOC_2"] == 4 and bible["locations"][0]["scene_occurrences"] == 4
        assert ns["resolve_location_for_scene"](bible, "dilapidated hut interior")["id"] == "LOC_2"
        assert ns["resolve_location_for_scene"](bible, "weathered adobe dwelling")["id"] == "LOC_2"
        assert ns["resolve_location_for_scene"](bible, "LOCATION=LOC_2", "generic empty landscape")["id"] == "LOC_2"
        assert ns["location_marker_for_scene"](bible, "adobe hut") == "LOCATION=LOC_2"
        lock = ns["location_lock_for_scene"](bible, "CAST=NONE | LOCATION=LOC_2 | dilapidated hut interior")
        assert "Mateo's Family Hut" in lock and "adobe walls" in lock
        prompt = ns["apply_location_prompt_lock"]("An empty room.", bible, "LOCATION=NONE", "dilapidated hut interior")
        assert "V88.2.1 LOCATION LOCK:" in prompt
        path = ns["location_reference_for_scene"](bible, "CAST=NONE", "LOCATION=LOC_2", "generic hut scene")
        assert path == ref
        attached = ns["references_for_scene"](
            {"characters": []}, "CAST=NONE", "LOCATION=LOC_2", "empty hut", location_bible=bible
        )
        assert attached == [ref]


def test_v8821_whisper_word_split_merge_case_and_ass_object_sync():
    ns = _namespace(
        "_sync_whisper_word_timings", "_sync_whisper_result_word_objects",
        globals_={"SimpleNamespace": __import__("types").SimpleNamespace, "copy": copy},
    )
    sync = ns["_sync_whisper_word_timings"]
    split = sync([{"start": 2.0, "end": 3.0, "word": " настоящего"}], " на стоящего")
    assert [item["word"].strip() for item in split] == ["на", "стоящего"], split
    assert split[0]["start"] == 2.0 and split[-1]["end"] == 3.0
    assert abs(split[0]["end"] - split[1]["start"]) < 1e-9
    assert split[0]["start"] <= split[0]["end"] <= split[1]["start"] <= split[1]["end"]
    assert "".join(item["word"] for item in split) == " на стоящего"
    merged = sync([
        {"start": 4.0, "end": 4.4, "word": " на"},
        {"start": 4.4, "end": 5.0, "word": " стоящего"},
    ], " настоящего")
    assert len(merged) == 1 and merged[0]["word"].strip() == "настоящего"
    assert merged[0]["start"] == 4.0 and merged[0]["end"] == 5.0
    case_fixed = sync([{"start": 6.0, "end": 6.5, "word": " Марева"}], " марева")
    assert len(case_fixed) == 1 and case_fixed[0]["word"].strip() == "марева"
    assert case_fixed[0]["start"] == 6.0 and case_fixed[0]["end"] == 6.5
    segment = __import__("types").SimpleNamespace(words=[])
    ns["_sync_whisper_result_word_objects"]([segment], [{"words": split}])
    assert [word.word.strip() for word in segment.words] == ["на", "стоящего"]
    assert segment.words[0].start == 2.0 and segment.words[1].end == 3.0
    ass_text = "[Events]\n" + "\n".join(
        f"Dialogue: 0,{word.start:.3f},{word.end:.3f},Default,,0,0,0,,{word.word.strip()}"
        for word in segment.words
    ) + "\n"
    assert "настоящего" not in ass_text
    assert ",на\n" in ass_text and ",стоящего" in ass_text
    transcribe_source = _function_source("transcribe_audio")
    assert "_sync_whisper_result_word_objects(result.segments, segment_data)" in transcribe_source
    assert "result.to_ass(" in transcribe_source


def test_v8821_minor_full_clothing_guard_applies_only_to_minors():
    ns = _namespace(
        "_is_minor_character", "apply_minor_full_clothing_guard", "character_reference_prompt",
        globals_={
            "visual_style_description": lambda kind: "cinematic realism",
            "visual_style_rules": lambda kind: "consistent selected style",
            "MINOR_FULL_CLOTHING_RULE": "MINOR FULL-CLOTHING REQUIREMENT: every minor wears a complete shirt or tunic AND knee-length or full-length trousers/pants or a skirt with secure full coverage. Never show a minor bare-legged below a long shirt/tunic.",
        },
    )
    guard = ns["apply_minor_full_clothing_guard"]
    child = {"name": "Mateo", "kind": "human", "age_or_stage": "12-year-old boy",
             "wardrobe_or_equipment": "worn linen shirt"}
    adult = {"name": "Rafael", "kind": "human", "age_or_stage": "34-year-old man",
             "wardrobe_or_equipment": "linen shirt and trousers"}
    assert ns["_is_minor_character"](child)
    assert not ns["_is_minor_character"](adult)
    child_prompt = guard("A boy wearing a torn linen shirt.", {"Mateo": "12-year-old boy"})
    assert "MINOR FULL-CLOTHING REQUIREMENT:" in child_prompt
    assert "full-length trousers/pants" in child_prompt
    assert "never show a minor bare-legged below a long shirt" in child_prompt.casefold()
    adult_prompt = guard("A 34-year-old man in a linen shirt.", {"Rafael": "34-year-old man"})
    assert "MINOR FULL-CLOTHING REQUIREMENT:" not in adult_prompt
    reference_prompt = ns["character_reference_prompt"](child, {"time_period": "early 1900s"})
    assert "MINOR FULL-CLOTHING REQUIREMENT:" in reference_prompt
    assert "return apply_minor_full_clothing_guard(prompt, entry)" in _function_source("character_reference_prompt")
    assert "saved_characters = analysis.get(\"character_bible\", {}).get(\"characters\", [])" in SOURCE
    assert "apply_minor_full_clothing_guard(final_prompt, main_characters)" in _function_source("generate_video_prompt")
    assert "apply_minor_full_clothing_guard(final_prompt, main_characters)" in _function_source("generate_image_prompt")


def test_v8821_thumbnail_a_b_minors_and_animal_simile_sanitizer():
    ns = _namespace(
        "_is_minor_character", "apply_minor_full_clothing_guard",
        "get_thumbnail_hero_emotion_prompt", "get_thumbnail_dramatic_scene_prompt",
        "sanitize_animal_simile_artifacts",
        globals_={
            "visual_style_description": lambda kind: "cinematic realism",
            "visual_style_rules": lambda kind: "selected thumbnail style",
            "MINOR_FULL_CLOTHING_RULE": "MINOR FULL-CLOTHING REQUIREMENT: every minor wears a complete shirt or tunic AND knee-length or full-length trousers/pants or a skirt with secure full coverage. Never show a minor bare-legged below a long shirt/tunic.",
            "ANIMAL_SIMILE_VISUAL_LOCK": "ANIMAL-SIMILE NON-MATERIALIZATION: comparisons are light and shadow only.",
            "call_text_api": lambda prompt: "A story-accurate close-up.",
            "append_selected_visual_style": lambda prompt, kind: prompt,
            "apply_youtube_content_safety_rules": lambda prompt, kind: prompt,
            "apply_visible_text_language_rule": lambda prompt, lang: prompt,
        },
    )
    bible = {"characters": [{
        "name": "Mateo", "kind": "human", "narrative_role": "protagonist",
        "age_or_stage": "12-year-old boy",
    }]}
    a = ns["get_thumbnail_hero_emotion_prompt"]("A 12-year-old boy discovers a key.", "The Lost Key", "en", bible)
    b = ns["get_thumbnail_dramatic_scene_prompt"]("A boy stands by the family hut.", "The Lost Key", "en", bible)
    assert "MINOR FULL-CLOTHING REQUIREMENT:" in a and "full-length trousers/pants" in a
    assert "MINOR FULL-CLOTHING REQUIREMENT:" in b and "full-length trousers/pants" in b
    simile = "His gaze was like a bird of prey."
    generated = "A red silhouette of a bird painted on the hut wall; warm light crosses the room."
    sanitized = ns["sanitize_animal_simile_artifacts"](generated, simile)
    visual = sanitized.split("ANIMAL-SIMILE NON-MATERIALIZATION:", 1)[0].casefold()
    assert "bird" not in visual and "silhouette" not in visual, sanitized
    assert "ANIMAL-SIMILE NON-MATERIALIZATION" in sanitized
    assert "bird of prey" in _function_source("generate_scene_plan")
    assert "bird of prey" in _function_source("generate_image_prompt")
    assert "bird of prey" in _function_source("generate_video_prompt")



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
    test_v8821_location_alias_resolver_counts_locks_and_cast_none_reference()
    test_v8821_whisper_word_split_merge_case_and_ass_object_sync()
    test_v8821_minor_full_clothing_guard_applies_only_to_minors()
    test_v8821_thumbnail_a_b_minors_and_animal_simile_sanitizer()
    test_location_only_reference_uses_location_suffix_not_character_identity()
    test_location_reference_throttle_skips_details_and_keeps_text_lock()
    test_cast_none_visible_animal_companion_reference_precedes_location()
    test_v8823_location_bible_retries_short_and_empty_long_story()
    test_v8823_flow_video_guard_rejects_early_stale_cards_only()
    test_v8823_thumbnail_retry_and_exact_character_reference_selection()
    test_v8823_cast_none_guard_excludes_people_with_animal_companion()
    print("V88.2.3 location, video guard, thumbnail and CAST=NONE regressions: PASS")


def test_location_only_reference_uses_location_suffix_not_character_identity():
    location_prompt = _namespace(
        "enforce_flow_video_reference_identity_prompt",
        "location_reference_usage_instruction",
        "_is_location_reference_path",
        "add_reference_usage_instruction",
        globals_={
            "FLOW_VIDEO_REFERENCE_IDENTITY_ONLY_MARKER": "VIDEO CHARACTER REFERENCE IS IDENTITY-ONLY —",
            "LOCATION_REFERENCE_PROMPT_MARKER": "LOCATION REFERENCE ONLY —",
            "LOCATION_REFERENCE_DIR_NAME": "location_references",
            "strip_character_identity_lock_sections": lambda value: str(value or ""),
        },
    )
    with tempfile.TemporaryDirectory(prefix="v8822-location-prompt-") as directory:
        location_dir = Path(directory) / "location_references"
        location_dir.mkdir()
        location = location_dir / "Clay_Hut_12345678.jpg"
        location.write_bytes(b"location")
        video = location_prompt["enforce_flow_video_reference_identity_prompt"](
            "A quiet interior, CAST=NONE.", [location]
        )
        image = location_prompt["add_reference_usage_instruction"](
            "A quiet interior, CAST=NONE.", {}, [location]
        )
    for prompt in (video, image):
        lowered = prompt.casefold()
        assert "preserve face identity and exact wardrobe" not in lowered
        assert "location reference only" in lowered
        assert "different camera angle, shot size and composition" in lowered
        assert "never reproduce, trace, match or copy" in lowered
        assert "absolutely no people" in lowered

    character = location_prompt["enforce_flow_video_reference_identity_prompt"](
        "A character walks forward.", [Path("MATEO.jpg")]
    )
    assert "Preserve face identity and exact wardrobe" in character


def test_location_reference_throttle_skips_details_and_keeps_text_lock():
    ns = _namespace(
        "references_for_scene", "location_reference_for_scene",
        "resolve_location_for_scene",
        "location_lock_for_scene",
        globals_={
            "LOCATION_REFERENCE_MIN_SCENES": 4,
            "ENABLE_LOCATION_IMAGE_REFERENCES": True,
            "_LOCATION_STOPWORDS": {"the", "and", "of", "a", "an", "to", "in", "on", "at"},
            "_scene_cast_mode": lambda *texts: _simple_scene_cast(texts),
            "_scene_reference_subject_text": lambda *texts: " ".join(
                re.sub(r"\\bCAST\\s*=\\s*(?:NONE|PROTAGONIST|SUPPORTING|BOTH)\\b", " ", str(t), flags=re.I)
                for t in texts
            ),
            "_scene_character_is_explicitly_visible": lambda entry, scene, all_entries=None: _alias_visible(entry, scene),
            "_scene_reference_aliases": lambda entry, all_entries=None: [
                str(entry.get("name", "")), *entry.get("aliases", [])
            ],
            "_alias_count": lambda text, alias: 1 if str(alias).casefold() in str(text).casefold() else 0,
            "_normalize_character_match_text": lambda value: str(value or "").casefold(),
            "_character_transliteration_aliases": lambda value: [],
            "is_valid_image": lambda path: Path(path).is_file() and Path(path).stat().st_size > 0,
            "log": _Log(),
            "LOCATION_PROMPT_LOCK_MARKER": "V88.2.1 LOCATION LOCK:",
            "LOCATION_REFERENCE_MAX_COUNT": 2,
            "LOCATION_REFERENCE_DETAIL_MARKERS": ("close-up", "close up", "extreme close-up", "extreme close up", "detail shot", "macro", "roof", "ceiling", "hearth", "stove", "table", "basket", "hands", "object", "texture", "doorway close", "крыша", "потолок", "очаг", "печь", "стол", "корзина", "руки", "предмет", "текстура", "крупный план", "макро", "детальный кадр"),
            "LOCATION_REFERENCE_WIDE_MARKERS": ("establishing", "wide shot", "wide view", "long shot", "общий план", "дальний план", "установочный кадр", "панорамный план"),
            "_scene_subject_text": lambda value: str(value or ""),
            "_location_alias_values": lambda entry: [entry.get("name", ""), *entry.get("aliases", [])],
            "_location_tokens": lambda value: set(str(value).casefold().split()),
            "_alias_count": lambda text, alias: 1 if str(alias).casefold() in str(text).casefold() else 0,
        },
    )
    with tempfile.TemporaryDirectory(prefix="v8822-location-throttle-") as directory:
        root = Path(directory)
        location_dir = root / "location_references"
        location_dir.mkdir()
        location_path = location_dir / "Clay_Hut_12345678.jpg"
        location_path.write_bytes(b"location")
        location_entry = {
            "name": "Clay Hut", "aliases": ["the hut"], "scene_occurrences": 6,
            "reference_image_path": str(location_path),
            "location_lock": "Sun-dried clay walls, timber rafters and warm ochre palette.",
            "architecture": "adobe room", "materials": "clay and timber", "palette": "warm ochre",
        }
        location_bible = {"locations": [location_entry]}
        choose = ns["references_for_scene"]
        scenes = [
            (0, "CAST=NONE", "Wide establishing shot of the empty Clay Hut interior."),
            (1, "CAST=NONE", "Extreme close-up detail shot of the leaking roof and ceiling texture."),
            (2, "CAST=NONE", "Macro detail of the hearth and stove surface."),
            (3, "CAST=NONE", "Wide shot of the empty room, showing the clay walls."),
            (4, "CAST=NONE", "Close-up of a basket on the table; hands and object detail."),
            (5, "CAST=NONE", "Detail shot of the doorway texture."),
        ]
        attached = []
        for index, cast, description in scenes:
            selected = choose(
                {"characters": []}, cast, description,
                location_bible=location_bible, scene_index=index,
            )
            attached.append(bool(selected and selected[0] == location_path))
            # The text continuity lock remains available independently on every shot.
            lock = ns["location_lock_for_scene"](location_bible, description)
            assert "Sun-dried clay walls" in lock, (index, lock)
        assert attached == [True, False, False, True, False, False], attached
        assert not any(attached[i] and attached[i + 1] for i in range(len(attached) - 1))


def test_cast_none_visible_animal_companion_reference_precedes_location():
    ns = _namespace(
        "references_for_scene", "location_reference_for_scene",
        "resolve_location_for_scene",
        globals_={
            "LOCATION_REFERENCE_MIN_SCENES": 4,
            "ENABLE_LOCATION_IMAGE_REFERENCES": False,
            "_LOCATION_STOPWORDS": {"the", "and", "of", "a", "an", "to", "in", "on", "at"},
            "_scene_cast_mode": lambda *texts: _simple_scene_cast(texts),
            "_scene_reference_subject_text": lambda *texts: " ".join(
                re.sub(r"\\bCAST\\s*=\\s*(?:NONE|PROTAGONIST|SUPPORTING|BOTH)\\b", " ", str(t), flags=re.I)
                for t in texts
            ),
            "_scene_character_is_explicitly_visible": lambda entry, scene, all_entries=None: _alias_visible(entry, scene),
            "_scene_reference_aliases": lambda entry, all_entries=None: [
                str(entry.get("name", "")), *entry.get("aliases", [])
            ],
            "_alias_count": lambda text, alias: 1 if str(alias).casefold() in str(text).casefold() else 0,
            "_normalize_character_match_text": lambda value: str(value or "").casefold(),
            "_character_transliteration_aliases": lambda value: [],
            "is_valid_image": lambda path: Path(path).is_file() and Path(path).stat().st_size > 0,
            "log": _Log(),
        },
    )
    with tempfile.TemporaryDirectory(prefix="v8822-animal-priority-") as directory:
        root = Path(directory)
        nube = root / "NUBE.jpg"
        location_dir = root / "location_references"
        location_dir.mkdir()
        location = location_dir / "Clay_Hut_12345678.jpg"
        nube.write_bytes(b"animal")
        location.write_bytes(b"location")
        bible = {"characters": [{
            "id": "nube", "name": "Nube", "aliases": ["Nube"],
            "kind": "animal", "type": "donkey", "narrative_role": "animal companion",
            "reference_image_path": str(nube),
        }]}
        location_bible = {"locations": [{
            "name": "Clay Hut", "aliases": ["the hut"], "scene_occurrences": 6,
            "reference_image_path": str(location),
        }]}
        selected = ns["references_for_scene"](
            bible, "CAST=NONE",
            "A lone donkey named Nube stands inside the empty hut.",
            location_bible=location_bible, scene_index=0,
        )
        assert selected == [nube], [path.name for path in selected]
        # With image etalons disabled, no LOC image may be attached when there is
        # no visible animal; the text-only location lock is handled separately.
        no_animal = ns["references_for_scene"](
            {"characters": []}, "CAST=NONE", "LOCATION=LOC_2",
            "An empty Clay Hut interior.", location_bible=location_bible, scene_index=1,
        )
        assert no_animal == [], [path.name for path in no_animal]




def test_v8823_location_bible_retries_short_and_empty_long_story():
    calls = []
    valid = {"locations": [{"name": "Recurring stone bridge", "aliases": ["stone bridge", "old bridge"],
                           "architecture": "rough stone arches"}]}
    def fake_api(prompt):
        calls.append(prompt)
        return "x" * 16 if len(calls) == 1 else json.dumps(valid)
    ns = _namespace("analyze_location_bible", globals_={
        "LOCATION_BIBLE_VERSION": "test", "LOCATION_REFERENCE_MAX_COUNT": 2,
        "call_text_api": fake_api, "log": _Log(),
    })
    result = ns["analyze_location_bible"]("A long story " + ("The old stone bridge appears repeatedly. " * 40))
    assert len(calls) == 2 and "LOC_1" in calls[1] and "aliases" in calls[1]
    assert result["locations"][0]["name"] == "Recurring stone bridge"

    empty_calls = []
    def empty_then_valid(prompt):
        empty_calls.append(prompt)
        return json.dumps({"locations": [], "reason": "No recurring places were found in the supplied long story."}) if len(empty_calls) == 1 else json.dumps(valid)
    ns["call_text_api"] = empty_then_valid
    second_result = ns["analyze_location_bible"]("A long story " + ("The old stone bridge appears repeatedly. " * 40))
    assert len(empty_calls) == 2 and second_result["locations"][0]["name"] == "Recurring stone bridge"


def test_v8823_flow_video_guard_rejects_early_stale_cards_only():
    ns = _namespace("_flow_should_ignore_early_video_card", "_flow_video_generation_confirmation_seen")
    guard = ns["_flow_should_ignore_early_video_card"]
    assert guard(13.2, None, "old video card", "user prompt")
    assert not guard(21.0, None, "old video card", "user prompt")
    assert not guard(13.2, None, "Veo video generation has started", "user prompt")
    assert not guard(13.2, "asset-123", "old video card", "user prompt")


def test_v8823_thumbnail_retry_and_exact_character_reference_selection():
    responses = iter(["x" * 80, "A complete and detailed prompt of more than one hundred and twenty characters describing Mateo confronting the mysterious senior beside the old horse."])
    calls = []
    def fake_api(prompt):
        calls.append(prompt)
        return next(responses)
    ns = _namespace("_call_thumbnail_prompt_with_retries", "_thumbnail_character_reference_paths",
                    globals_={
        "call_text_api": fake_api, "log": _Log(), "Path": Path, "re": re,
        "is_valid_image": lambda p: Path(p).is_file(),
        "_character_mention_count": lambda text, entry, all_entries=None: sum(
            1 for alias in [entry.get("name", ""), *entry.get("aliases", [])]
            if alias and str(alias).casefold() in str(text).casefold()
        ),
    })
    prompt = ns["_call_thumbnail_prompt_with_retries"]("write prompt", "A sufficiently long safe fallback prompt " * 5, "test")
    assert len(calls) == 2 and len(prompt) >= 120
    assert "_call_thumbnail_prompt_with_retries" in _function_source("get_thumbnail_hero_emotion_prompt")
    assert "_call_thumbnail_prompt_with_retries" in _function_source("get_thumbnail_dramatic_scene_prompt")
    assert "_call_thumbnail_prompt_with_retries" in _function_source("get_thumbnail_prompt_2")
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        mateo, nube, senior = root / "MATEO.jpg", root / "NUBE.jpg", root / "THE_MYSTERIOUS_SENIOR.jpg"
        for p in (mateo, nube, senior):
            p.write_bytes(b"ref")
        bible = {"characters": [
            {"name": "MATEO", "aliases": ["Mateo"], "narrative_role": "protagonist", "reference_image_path": str(mateo)},
            {"name": "NUBE", "aliases": ["Nube"], "kind": "animal", "reference_image_path": str(nube)},
            {"name": "THE_MYSTERIOUS_SENIOR", "aliases": ["mysterious senior"], "reference_image_path": str(senior)},
        ]}
        pick = ns["_thumbnail_character_reference_paths"]
        preview = pick(bible, "Mateo rides the giant horse.", "Mateo rides the giant horse.", 2, True)
        dramatic = pick(bible, "Mateo confronts the mysterious senior.", "Mateo and the mysterious senior face each other.", 2, False)
        assert preview == [mateo.resolve()], preview
        assert dramatic == [mateo.resolve(), senior.resolve()], dramatic


def test_v8823_cast_none_guard_excludes_people_with_animal_companion():
    ns = _namespace("apply_cast_none_no_people_guard", "_scene_cast_mode")
    prompt = ns["apply_cast_none_no_people_guard"](
        "A donkey stands alone in a dusty courtyard.", "CAST=NONE", "A donkey stands alone in a dusty courtyard."
    )
    assert "No human figures, bystanders, or people anywhere in the frame." in prompt
    assert "No human figures" not in ns["apply_cast_none_no_people_guard"](
        "A man stands nearby.", "CAST=NONE", "A man stands nearby."
    )


if __name__ == "__main__":
    main()


def test_v8824_callouts_gui_opt_in_and_location_images_text_only_defaults():
    assert 'CALLOUTS_GUI_ENABLED = False' in SOURCE
    assert 'saved_settings.get("callouts", False)' in SOURCE
    assert 'ENABLE_LOCATION_IMAGE_REFERENCES = False' in SOURCE
    assert '"callouts_enabled": bool(CALLOUTS_GUI_ENABLED)' in SOURCE
    assert "if not globals().get(\"CALLOUTS_GUI_ENABLED\", False)" in _function_source("plan_programmatic_callouts")
    assert "if not globals().get(\"ENABLE_LOCATION_IMAGE_REFERENCES\", True)" in _function_source("location_reference_for_scene")
    assert "Image references disabled; using text-only location_lock." in _function_source("ensure_location_reference_images")
    assert "apply_location_prompt_lock" in SOURCE
    assert "companion/animal reference takes priority" in _function_source("references_for_scene")


def test_v8824_callouts_opt_in_skips_llm_and_enabled_path_calls_it():
    assert 'CALLOUTS_GUI_ENABLED = False' in SOURCE
    assert 'saved_settings.get("callouts", False)' in SOURCE
    assert 'text="Инфо-плашки в углу (Callouts)"' in SOURCE
    assert '"callouts": callouts_enabled' in SOURCE

    calls = []
    disabled = _namespace("plan_programmatic_callouts", globals_={
        "CALLOUTS_GUI_ENABLED": False,
        "ENABLE_PROGRAMMATIC_CALLOUTS": True,
        "log": _Log(),
    })
    segments = [{"start": 2.0, "end": 5.0, "text": "In 1914 the bridge was built."}]
    assert disabled["plan_programmatic_callouts"](segments, 30.0, "en") == []
    assert calls == []

    enabled = _namespace("plan_programmatic_callouts", globals_={
        "CALLOUTS_GUI_ENABLED": True,
        "ENABLE_PROGRAMMATIC_CALLOUTS": True,
        "CALLOUT_MAX_PER_MINUTE": 1.2,
        "CALLOUT_MIN_GAP_SEC": 18.0,
        "call_text_api": lambda prompt: calls.append(prompt) or '{"cards":[]}',
        "defaultdict": __import__("collections").defaultdict,
        "log": _Log(),
    })
    assert enabled["plan_programmatic_callouts"](segments, 30.0, "en") == []
    assert len(calls) == 1 and "Whisper transcript" in calls[0]


def test_v8824_location_images_default_off_keeps_text_lock_and_animal_reference():
    assert "ENABLE_LOCATION_IMAGE_REFERENCES = False" in SOURCE
    assert 'LOCATION_PROMPT_LOCK_MARKER = "V88.2.1 LOCATION LOCK:"' in SOURCE
    assert "LOCATION_PROMPT_LOCK_MARKER" in _function_source("apply_location_prompt_lock")

    class State:
        project_folder = Path(".")
        data = {}

    generated = []
    loc = _namespace("ensure_location_reference_images", globals_={
        "ENABLE_LOCATION_IMAGE_REFERENCES": False,
        "log": _Log(),
        "generate_flow_with_failover": lambda *args, **kwargs: generated.append(args),
    })
    result = asyncio.run(loc["ensure_location_reference_images"](
        State(), {"location_bible": {"locations": [{"id": "LOC_1", "name": "Stone bridge"}]}},
        ["LOCATION=LOC_1"], None, None,
    ))
    assert result == [] and generated == []

    resolver = _namespace("location_reference_for_scene", "resolve_location_for_scene",
        globals_={"ENABLE_LOCATION_IMAGE_REFERENCES": False})
    assert resolver["location_reference_for_scene"](
        {"locations": [{"id": "LOC_1", "name": "Stone bridge", "scene_occurrences": 9,
                        "reference_image_path": "LOC_1_12345678.jpg"}]},
        "LOCATION=LOC_1",
    ) is None
