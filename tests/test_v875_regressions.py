from __future__ import annotations

import ast
import json
import pathlib
import re
from typing import Any
from pathlib import Path

SOURCE = pathlib.Path("flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")

FUNCTIONS = {
    "_flow_select_verified_card_index",
    "_flow_profile_quic_toggle_count",
    "_flow_quic_extra_attempt_budget",
    "build_setting_era_lock",
    "apply_setting_era_prompt_lock",
    "_scene_cast_mode",
    "_strip_midas_service_and_negative_clauses",
    "_strip_prompt_boilerplate",
    "_mask_negative_human_phrases",
    "_find_positive_living_match",
    "scene_has_living_subject",
    "generate_image_prompt",
}
ASSIGNMENTS = {
    "FLOW_QUIC_TOGGLE_MAX_ATTEMPTS",
    "FLOW_TASK_VIDEO_ATTEMPT_BUDGET",
    "FLOW_TASK_IMAGE_ATTEMPT_BUDGET",
    "PIPELINE_VERSION",
    "SCENE_PLAN_VERSION",
    "INTRO_STORYBOARD_VERSION",
    "SETTING_ERA_PROMPT_RULES",
    "FULL_BLEED_FRAME_RULES",
    "_LIVING_SUBJECT_PATTERN",
    "_LIVING_NEGATION_PATTERN",
    "_LIVING_HUMAN_NEGATIVE_PHRASE_PATTERN",
}


def load_helpers():
    nodes = []
    for node in MODULE.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in FUNCTIONS:
            nodes.append(node)
        elif isinstance(node, ast.Assign):
            names = {
                target.id for target in node.targets
                if isinstance(target, ast.Name)
            }
            if names & ASSIGNMENTS:
                nodes.append(node)

    extracted = {
        node.name for node in nodes
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert FUNCTIONS <= extracted, f"Missing V87.5 isolated helpers: {sorted(FUNCTIONS - extracted)}"

    def visual_style_description(*_args, **_kwargs):
        return "restrained documentary illustration"

    def visual_style_rules(*_args, **_kwargs):
        return "consistent restrained colour and composition"

    def make_full_color_edge_to_edge_prompt(prompt, *_args, **_kwargs):
        # Mimic the final global prompt lock that used to leak FACE into CAST=NONE detection.
        return (
            str(prompt)
            + "\n\nGLOBAL CAMERA LOCK: preserve detailed FACE anatomy when a person is allowed."
            + "\nABSOLUTE FINAL VISUAL STYLE LOCK: preserve natural facial details and FACE shape."
        )

    ns = {
        "Any": Any,
        "Path": Path,
        "json": json,
        "re": re,
        "FLOW_FINAL_STYLE_LOCK_START": "[[FLOW_STYLE_LOCK_START]]",
        "FLOW_FINAL_STYLE_LOCK_END": "[[FLOW_STYLE_LOCK_END]]",
        "FLOW_QUIC_TOGGLE_MAX_ATTEMPTS": 4,
        "visual_style_description": visual_style_description,
        "visual_style_rules": visual_style_rules,
        "universal_visual_guardrails": lambda *_args, **_kwargs: (
            "CAST and camera guardrails; no unwanted people, retain FACE details only when narratively required."
        ),
        "contextual_visual_integrity_rules": lambda *_args, **_kwargs: (
            "GLOBAL FACE RULES: preserve natural facial details only when a person is actually in the scene."
        ),
        "EMPTY_CHARACTER_BIBLE_NO_HOST_RULE": "NO HOST: do not invent a presenter.",
        "MAX_PRIMARY_CHARACTER_REFERENCES": 10,
        "narration_language_name": lambda _lang: "English",
        "call_text_api": lambda _prompt: "Empty muddy WWI trench floor in winter 1915 Belgium.",
        "_sanitize_empty_bible_generated_prompt": lambda prompt, *_args, **_kwargs: prompt,
        "apply_visible_text_language_rule": lambda prompt, *_args, **_kwargs: prompt,
        "apply_youtube_content_safety_rules": lambda prompt, *_args, **_kwargs: prompt,
        "append_relevant_character_locks": lambda prompt, *_args, **_kwargs: prompt,
        "make_full_color_edge_to_edge_prompt": make_full_color_edge_to_edge_prompt,
        "log": type("Log", (), {"warning": lambda *_a, **_k: None})(),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v875_isolated.py", "exec"), ns)
    # This is the clean-source extractor contract for the actual detector.
    ns["_scene_subject_text"] = lambda value: str(value or "")
    return ns


def find_function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def find_controller_method(name: str):
    controller = next(
        node for node in MODULE.body
        if isinstance(node, ast.ClassDef) and node.name == "FlowController"
    )
    return next(
        node for node in controller.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def called_names(node):
    result = set()
    for item in ast.walk(node):
        if not isinstance(item, ast.Call):
            continue
        if isinstance(item.func, ast.Name):
            result.add(item.func.id)
        elif isinstance(item.func, ast.Attribute):
            result.add(item.func.attr)
    return result


def test_flow_fallback_download_card_anchor(ns):
    baseline = {
        "old_ants_clip",
        "src:old_ants_clip",
        "asset:old_ants_asset",
        "old_ants_asset",
    }
    cards = [
        {"src": "old_ants_clip", "asset_id": "old_ants_asset"},
        {"src": "new_trench_clip", "asset_id": "new_trench_asset"},
    ]
    target = {"src": "new_trench_clip", "asset_id": "new_trench_asset"}

    selected = ns["_flow_select_verified_card_index"](cards, target, baseline)
    assert selected == 1, selected
    assert cards[selected]["src"] == "new_trench_clip"

    # After the new card disappears, only the previous project's ants clip remains.
    lost_target_cards = [cards[0]]
    assert ns["_flow_select_verified_card_index"](lost_target_cards, target, baseline) is None

    # Ambiguous duplicates and changed source URLs must also fail closed.
    duplicate_cards = [cards[1], dict(cards[1])]
    assert ns["_flow_select_verified_card_index"](duplicate_cards, target, baseline) is None
    changed_source = [{"src": "another_clip", "asset_id": "new_trench_asset"}]
    assert ns["_flow_select_verified_card_index"](changed_source, target, baseline) is None

    # A target that was already present before Enter can never be treated as new.
    stale_target = {"src": "old_ants_clip", "asset_id": "old_ants_asset"}
    assert ns["_flow_select_verified_card_index"](cards, stale_target, baseline) is None

    # The real retry/download path must capture the accepted new card, then resolve only it.
    retry = find_controller_method("_generate_ready_tile_with_retry")
    right_click = find_controller_method("_right_click_exact_tile")
    resolver = find_controller_method("_resolve_verified_flow_download_target")
    wait_download = find_controller_method("wait_download_from_click")
    video_download = find_controller_method("generate_video_to_file")
    image_download = find_controller_method("generate_image_to_file")

    assert "_capture_flow_download_target" in called_names(retry)
    assert "_resolve_verified_flow_download_target" in called_names(right_click)
    assert "_flow_scan_download_media_candidates" in called_names(resolver)
    assert "_click_verified_download_item" in called_names(video_download)
    assert "_click_verified_download_item" in called_names(image_download)
    assert "remember_download" in {n.id for n in ast.walk(wait_download) if isinstance(n, ast.Name)}
    assert "click_started_at" in {n.id for n in ast.walk(wait_download) if isinstance(n, ast.Name)}
    assert "Target card anchor lost on fallback; refusing to download unverified/stale media" in SOURCE


def test_per_profile_quic_counter_and_task_budget(ns):
    counters = {"pro_07": 4}
    assert ns["_flow_profile_quic_toggle_count"](counters, "pro_07") == 4
    assert ns["_flow_profile_quic_toggle_count"](counters, "pro_12") == 0

    # pro_07's exhausted recovery must not consume pro_12's independent four-mode reserve.
    assert ns["_flow_quic_extra_attempt_budget"]("video", 66, 2, 0) == 4
    assert ns["_flow_quic_extra_attempt_budget"](
        "video", 66, 2, ns["_flow_profile_quic_toggle_count"](counters, "pro_07")
    ) == 0
    assert ns["FLOW_TASK_VIDEO_ATTEMPT_BUDGET"] == 68
    assert ns["FLOW_TASK_IMAGE_ATTEMPT_BUDGET"] == 12

    source = find_function("generate_flow_with_failover")
    args = {arg.arg for arg in source.args.args}
    assert "setting_era_lock" in args
    source_text = ast.get_source_segment(SOURCE, source)
    assert "profile_quic_toggle_attempts_used: dict[str, int]" in source_text
    assert 'str(profile["name"])' in source_text
    assert not any(
        isinstance(node, ast.Name) and node.id == "quic_toggle_attempts_used"
        for node in ast.walk(source)
    )


def test_era_lock_and_anti_metaphor_prompt_rules(ns):
    context = {
        "time_period": "Winter 1915, First World War",
        "setting": "Belgian Western Front trenches",
        "wardrobe_environment": "muddy European wool trench uniforms, timber revetments, no modern clothing",
    }
    lock = ns["build_setting_era_lock"](context, "A large trench rat sat on the soldier's leg.")
    assert "1915" in lock and "Belgian Western Front" in lock and "wool trench uniforms" in lock

    prompt = ns["apply_setting_era_prompt_lock"](
        "A large filthy brown trench rat sitting on a muddy soldier's boot.",
        lock,
    )
    assert "SETTING ERA LOCK:" in prompt
    assert lock in prompt
    assert "Never replace an identifiable subject with vague placeholders" in prompt
    assert "the animal" in prompt and "the creature" in prompt
    assert "comparison target" in prompt and "A rat compared to a cat remains a rat" in prompt

    # A model-echoed stale era marker is replaced by the current project's canonical anchor.
    corrected = ns["apply_setting_era_prompt_lock"](
        "A muddy trench rat.\nSETTING ERA LOCK: Edo Japan, silk kimono.",
        lock,
    )
    assert lock in corrected and "Edo Japan" not in corrected

    # If analysis returns no setting, use only a year explicitly present in the script.
    year_only = ns["build_setting_era_lock"]({}, "The battle took place in Belgium in 1915.")
    assert "1915" in year_only and "Belgium" not in year_only

    # Run the production generate_image_prompt builder with a deterministic mocked text model.
    captured = {}
    ns["call_text_api"] = lambda api_prompt: captured.setdefault("api_prompt", api_prompt) and (
        "Empty muddy WWI trench floor in winter 1915 Belgium."
    )
    full_prompt = ns["generate_image_prompt"](
        13,
        "Empty muddy trench floor, winter 1915 Belgium.",
        "",
        "",
        "CAST=NONE | empty muddy WWI trench floor in winter 1915 Belgium",
        {},
        context,
        target_lang="en",
        setting_era_lock=lock,
    )
    assert "SETTING ERA LOCK:" in full_prompt
    assert lock in full_prompt
    assert "CONCRETE SUBJECT LOCK" in captured["api_prompt"]
    assert "COMPARISON AND METAPHOR LOCK" in captured["api_prompt"]
    assert "Belgian Western Front trenches" in captured["api_prompt"]

    # All actual prompt-generation entry points carry the shared setting anchor.
    for name in (
        "generate_scene_plan",
        "generate_intro_storyboard_gemini",
        "generate_video_prompt",
        "generate_image_prompt",
        "generate_flow_with_failover",
    ):
        node = find_function(name)
        assert "setting_era_lock" in {arg.arg for arg in node.args.args}, name
    assert "setting_era_lock=setting_era_lock" in SOURCE
    assert "setting_era_lock=intro_setting_era_lock" in SOURCE
    assert "SETTING ERA LOCK:" in SOURCE
    version = next(
        node.value.value for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "PIPELINE_VERSION" for target in node.targets)
    )
    assert "V87.5" in version, version


def test_midas_uses_clean_scene_description_not_global_face_locks(ns):
    context = {
        "time_period": "Winter 1915, First World War",
        "setting": "Belgian Western Front trenches",
        "wardrobe_environment": "muddy European wool trench uniforms",
    }
    lock = ns["build_setting_era_lock"](context)
    ns["call_text_api"] = lambda _api_prompt: "Empty muddy WWI trench floor in winter 1915 Belgium."
    full_flow_prompt = ns["generate_image_prompt"](
        14,
        "Empty muddy trench floor, winter 1915 Belgium.",
        "",
        "",
        "CAST=NONE | empty muddy WWI trench floor in winter 1915 Belgium",
        {},
        context,
        target_lang="en",
        setting_era_lock=lock,
    )

    trench_record = {
        "prompt": full_flow_prompt,
        "visual_prompt": full_flow_prompt,
        "scene_description": "empty muddy WWI trench floor in winter 1915 Belgium",
    }
    # The full prompt would falsely trigger on the global lock; the production
    # detector must ignore it for CAST=NONE and use only scene_description.
    assert ns["_find_positive_living_match"](full_flow_prompt) is not None
    has_subject, reason = ns["scene_has_living_subject"](
        trench_record,
        "CAST=NONE | empty muddy WWI trench floor in winter 1915 Belgium",
        {},
        None,
    )
    assert not has_subject, (has_subject, reason)
    assert "FACE" not in reason.upper(), reason

    portrait_record = {
        "prompt": full_flow_prompt,
        "visual_prompt": full_flow_prompt,
        "scene_description": "close-up of a weathered face",
    }
    has_face, face_reason = ns["scene_has_living_subject"](
        portrait_record,
        "CAST=PROTAGONIST | close-up of a weathered face",
        {},
        None,
    )
    assert has_face, (has_face, face_reason)
    assert "scene description marker" in face_reason, face_reason
    assert "face" in face_reason.casefold(), face_reason


def main():
    ns = load_helpers()
    test_flow_fallback_download_card_anchor(ns)
    test_per_profile_quic_counter_and_task_budget(ns)
    test_era_lock_and_anti_metaphor_prompt_rules(ns)
    test_midas_uses_clean_scene_description_not_global_face_locks(ns)
    print("V87.5 isolated regression suite: PASS")


if __name__ == "__main__":
    main()
