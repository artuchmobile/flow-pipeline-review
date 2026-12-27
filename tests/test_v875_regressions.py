from __future__ import annotations

import ast
import asyncio
import json
import pathlib
import re
import unicodedata
import uuid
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
    "_scene_plan_parts",
    "normalize_location_scope",
    "infer_location_scope",
    "normalize_shot_framing",
    "_scene_plan_marker_value",
    "_strip_scene_plan_metadata",
    "_scene_has_crowd_markers",
    "scene_crowd_bg",
    "_strip_midas_service_and_negative_clauses",
    "_strip_prompt_boilerplate",
    "_mask_negative_human_phrases",
    "_find_positive_living_match",
    "scene_has_living_subject",
    "_is_minor_character",
    "apply_minor_full_clothing_guard",
    "apply_cast_none_no_people_guard",
    "sanitize_animal_simile_artifacts",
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
    "MINOR_FULL_CLOTHING_RULE",
    "ANIMAL_SIMILE_VISUAL_LOCK",
    "SUBJECT_GROUNDING_CONTINUITY_RULES",
    "LOCATION_SCOPE_VALUES",
    "SHOT_FRAMING_VALUES",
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
        "unicodedata": unicodedata,
        "MINOR_FULL_CLOTHING_RULE": "MINOR FULL-CLOTHING REQUIREMENT: complete shirt and full-length trousers/pants.",
        "ANIMAL_SIMILE_VISUAL_LOCK": "ANIMAL-SIMILE NON-MATERIALIZATION: comparisons are light and shadow only.",
        "FLOW_FINAL_STYLE_LOCK_START": "[[FLOW_STYLE_LOCK_START]]",
        "FLOW_FINAL_STYLE_LOCK_END": "[[FLOW_STYLE_LOCK_END]]",
        "FLOW_QUIC_TOGGLE_MAX_ATTEMPTS": 2,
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
        "apply_setting_text_language_rule": lambda prompt, *_args, **_kwargs: prompt,
        "apply_location_prompt_lock": lambda prompt, *_args, **_kwargs: prompt,
        # These unrelated scene-level locks are mocked here; this regression
        # specifically verifies the setting-era and anti-metaphor prompt path.
        "apply_story_world_continuity_anchor": lambda prompt, *_args, **_kwargs: prompt,
        "protagonist_exclusion_instruction_for_scene": lambda *_args, **_kwargs: "",
        "_apply_populated_humans_prompt": lambda prompt, *_args, **_kwargs: prompt,
        "apply_scene_shot_framing_prompt": lambda prompt, *_args, **_kwargs: prompt,
        "enforce_story_literal_visual_rules": lambda prompt, *_args, **_kwargs: prompt,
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

    # Exercise the actual resolver/click guard against a mock Playwright page.
    controller_ast = next(
        node for node in MODULE.body
        if isinstance(node, ast.ClassDef) and node.name == "FlowController"
    )
    required_methods = {
        "_flow_scan_download_media_candidates",
        "_capture_flow_download_target",
        "_resolve_verified_flow_download_target",
        "_click_verified_download_item",
    }
    extracted_methods = [
        node for node in controller_ast.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name in required_methods
    ]
    assert {node.name for node in extracted_methods} == required_methods
    mock_controller_ast = ast.ClassDef(
        name="MockFlowController",
        bases=[],
        keywords=[],
        body=extracted_methods,
        decorator_list=[],
    )
    mock_ns = dict(ns)
    mock_ns.update({
        "uuid": uuid,
        "FlowTechnicalError": RuntimeError,
        "log": type("MockLog", (), {
            "debug": staticmethod(lambda *_a, **_k: None),
            "error": staticmethod(lambda *_a, **_k: None),
            "info": staticmethod(lambda *_a, **_k: None),
        })(),
    })
    mock_controller_module = ast.fix_missing_locations(
        ast.Module(body=[mock_controller_ast], type_ignores=[])
    )
    exec(
        compile(mock_controller_module, "mock_flow_controller.py", "exec"),
        mock_ns,
    )
    MockFlowController = mock_ns["MockFlowController"]

    class MockCard:
        def __init__(self, src, asset_id):
            self.src = src
            self.asset_id = asset_id
            self.token = None
            self.visible = True

    class MockLocator:
        def __init__(self, page, cards):
            self.page = page
            self.cards = list(cards)

        async def count(self):
            return len(self.cards)

        async def is_visible(self):
            return len(self.cards) == 1 and self.cards[0].visible

        def nth(self, index):
            return MockLocator(self.page, [self.cards[index]])

        async def evaluate(self, *_args, **_kwargs):
            raise AssertionError("Unexpected DOM evaluation in isolated resolver test")

    class MockPage:
        MEDIA_SELECTOR = "video[src], img.thumbnail[src], img[src]"

        def __init__(self, cards):
            self.cards = list(cards)

        def locator(self, selector):
            if selector == self.MEDIA_SELECTOR:
                return MockLocator(self, [card for card in self.cards if card.visible])
            match = re.fullmatch(r'\[data-flow-v875-target-anchor="([^"]+)"\]', selector)
            if match:
                token = match.group(1)
                return MockLocator(self, [
                    card for card in self.cards if card.visible and card.token == token
                ])
            raise AssertionError(f"Unexpected selector in isolated resolver test: {selector}")

    class MockMenuItem:
        def __init__(self):
            self.clicked = False

        async def click(self, timeout=None):
            self.clicked = True

    async def exercise_mock_dom():
        old_card = MockCard("old_ants_clip", "old_ants_asset")
        new_card = MockCard("new_trench_clip", "new_trench_asset")
        page = MockPage([old_card, new_card])
        controller = MockFlowController()
        controller.page = page
        controller._flow_download_target = None
        baseline = {"old_ants_clip", "src:old_ants_clip", "asset:old_ants_asset"}

        # Pin the new generation, then simulate Flow rebuilding the DOM and dropping
        # its token. The resolver must locate the same unique new src+asset pair.
        await controller._capture_flow_download_target(
            MockLocator(page, [new_card]), baseline, "video"
        )
        new_card.token = None
        menu_item = MockMenuItem()
        await controller._click_verified_download_item(menu_item)
        assert menu_item.clicked, "720p/original click was not routed through the verified target"
        assert old_card.token is None
        assert new_card.token is not None

        # If the new card disappears and only the old project's baseline card remains,
        # the same click guard must throw before the menu item is clicked.
        page.cards = [old_card]
        stale_menu_item = MockMenuItem()
        try:
            await controller._click_verified_download_item(stale_menu_item)
        except RuntimeError as exc:
            assert "Target card anchor lost on fallback" in str(exc)
        else:
            raise AssertionError("A stale baseline card was accepted after target anchor loss")
        assert stale_menu_item.clicked is False

    async def async_card_identity(self, locator, anchor_token=None):
        card = locator.cards[0]
        if anchor_token:
            card.token = anchor_token
        return {"src": card.src, "asset_id": card.asset_id}

    MockFlowController._flow_card_identity = async_card_identity
    asyncio.run(exercise_mock_dom())


def test_per_profile_quic_counter_and_task_budget(ns):
    counters = {"pro_07": 2}
    assert ns["_flow_profile_quic_toggle_count"](counters, "pro_07") == 2
    assert ns["_flow_profile_quic_toggle_count"](counters, "pro_12") == 0

    # pro_07's exhausted two-round recovery must not consume pro_12's independent reserve.
    assert ns["_flow_quic_extra_attempt_budget"]("video", 66, 2, 0) == 2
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
    assert any(tag in version for tag in ("V87.5", "V87.6", "V88.2", "V88.2.3", "V88.3", "V88.10.2", "V88.10.3", "V88.10.4", "V88.10.5", "V88.10.6", "V88.10.7", "V88.10.8", "V88.10.9")), version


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
