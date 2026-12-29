from __future__ import annotations

import ast
import re
import tempfile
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


def _exec_functions(names: tuple[str, ...], namespace: dict[str, Any]):
    nodes = [_top_function(name) for name in names]
    exec(
        compile(ast.Module(body=nodes, type_ignores=[]), "compact_prompt_regression.py", "exec"),
        namespace,
    )
    return namespace


COMPACT_FRAME = (
    "Landscape 16:9, full-bleed edge-to-edge; one continuous camera frame, "
    "no bars, borders, frames, split-screen, collage or panels."
)
GRID_FRAME = (
    "Landscape 16:9, full-bleed edge-to-edge; preserve the required 2x2 grid, "
    "with no outer bars, borders or frames."
)
TEXT_RULE = (
    "No captions, text overlays, logos or watermarks. Do not invent writing; "
    "show only a short inscription explicitly required by the narration, in the setting's language."
)
NO_GAME_UI = (
    "NO GAME UI/HUD, minimap, radar, compass or on-screen game menus; "
    "real physical maps, charts and signs inside the scene remain allowed."
)
LONG_FRAME = "LEGACY LONG FULL BLEED RULE"
LONG_UI = "LEGACY LONG GAME HUD RULE"
STYLE_START = "ABSOLUTE FINAL VISUAL STYLE LOCK"
STYLE_END = "END ABSOLUTE FINAL VISUAL STYLE LOCK"


def test_compactor_replaces_legacy_format_block_and_preserves_safety_suffix():
    namespace = _exec_functions(
        ("compact_flow_image_prompt",),
        {
            "re": re,
            "FULL_BLEED_FRAME_RULES": LONG_FRAME,
            "NO_GAME_UI_PROMPT_RULE": LONG_UI,
            "COMPACT_NO_GAME_UI_PROMPT_RULE": NO_GAME_UI,
            "COMPACT_IMAGE_FRAME_RULES": COMPACT_FRAME,
            "COMPACT_IMAGE_GRID_FRAME_RULES": GRID_FRAME,
            "COMPACT_IMAGE_TEXT_RULES": TEXT_RULE,
            "FLOW_FINAL_STYLE_LOCK_START": STYLE_START,
            "FLOW_FINAL_STYLE_LOCK_END": STYLE_END,
            "YOUTUBE_CONTENT_SAFETY_MARKER": "YOUTUBE CONTENT SAFETY CONSTRAINTS",
            "SETTING_TEXT_LANGUAGE_MARKER": "SETTING-BASED VISIBLE TEXT LANGUAGE:",
            "STORY_LITERAL_VISUAL_RULE_MARKER": "V88.2.1 LITERAL VISUAL SEMANTICS:",
            "LOCATION_PROMPT_LOCK_MARKER": "V88.2.1 LOCATION LOCK:",
            "FLOW_IMAGE_REFERENCE_PRIORITY_MARKER": "IMAGE REFERENCE PRIORITY:",
            "FLOW_REFERENCE_ANTI_CLONE_MARKER": "SINGLE HUMAN REFERENCE ANTI-CLONE LOCK",
            "style_format_requirements": lambda: "MANDATORY FINAL IMAGE FORMAT — compact selected medium",
            "FLOW_IMAGE_GRID_2X2_MARKER": "[FLOW IMAGE GRID 2X2]",
        },
    )
    compact = namespace["compact_flow_image_prompt"]
    legacy = (
        "An elderly man places a letter on the table.\n\n"
        "MANDATORY FINAL IMAGE FORMAT — OLD LONG BLOCK\n"
        + LONG_FRAME + "\n" + LONG_UI
        + "\n\nYOUTUBE CONTENT SAFETY CONSTRAINTS\nKeep the scene non-graphic."
    )
    result = compact(legacy)
    assert "OLD LONG BLOCK" not in result
    assert LONG_FRAME not in result and LONG_UI not in result
    assert result.count("Landscape 16:9") == 1
    assert result.count(TEXT_RULE) == 1
    assert "YOUTUBE CONTENT SAFETY CONSTRAINTS" in result
    assert "Keep the scene non-graphic." in result


def test_compactor_preserves_the_deliberate_2x2_grid_contract():
    namespace = _exec_functions(
        ("compact_flow_image_prompt",),
        {
            "re": re,
            "FULL_BLEED_FRAME_RULES": LONG_FRAME,
            "NO_GAME_UI_PROMPT_RULE": LONG_UI,
            "COMPACT_NO_GAME_UI_PROMPT_RULE": NO_GAME_UI,
            "COMPACT_IMAGE_FRAME_RULES": COMPACT_FRAME,
            "COMPACT_IMAGE_GRID_FRAME_RULES": GRID_FRAME,
            "COMPACT_IMAGE_TEXT_RULES": TEXT_RULE,
            "FLOW_FINAL_STYLE_LOCK_START": STYLE_START,
            "FLOW_FINAL_STYLE_LOCK_END": STYLE_END,
            "YOUTUBE_CONTENT_SAFETY_MARKER": "YOUTUBE CONTENT SAFETY CONSTRAINTS",
            "SETTING_TEXT_LANGUAGE_MARKER": "SETTING-BASED VISIBLE TEXT LANGUAGE:",
            "STORY_LITERAL_VISUAL_RULE_MARKER": "V88.2.1 LITERAL VISUAL SEMANTICS:",
            "LOCATION_PROMPT_LOCK_MARKER": "V88.2.1 LOCATION LOCK:",
            "FLOW_IMAGE_REFERENCE_PRIORITY_MARKER": "IMAGE REFERENCE PRIORITY:",
            "FLOW_REFERENCE_ANTI_CLONE_MARKER": "SINGLE HUMAN REFERENCE ANTI-CLONE LOCK",
            "style_format_requirements": lambda: "MANDATORY FINAL IMAGE FORMAT — compact selected medium",
            "FLOW_IMAGE_GRID_2X2_MARKER": "[FLOW IMAGE GRID 2X2]",
        },
    )
    result = namespace["compact_flow_image_prompt"](
        "[FLOW IMAGE GRID 2X2]\nFour different related scene panels."
    )
    assert GRID_FRAME in result
    assert COMPACT_FRAME not in result
    assert "one continuous camera frame" not in result


def test_supports_video_flag_selects_native_nano_banana_2k_without_affecting_lite():
    namespace = _exec_functions(
        ("flow_profile_uses_native_2k_images", "_flow_is_native_2k_image_option"),
        {"Any": Any, "re": re},
    )
    use_native = namespace["flow_profile_uses_native_2k_images"]
    is_native_2k = namespace["_flow_is_native_2k_image_option"]
    assert use_native({"name": "pro_01", "supports_video": True}) is True
    assert use_native({"name": "lite_01", "supports_video": False}) is False
    assert use_native({"name": "legacy"}) is False
    assert is_native_2k("2K", "Исходный размер (2K)") is True
    assert is_native_2k("2K", "Original size (2K)") is True
    assert is_native_2k("2K", "Native size") is True
    assert is_native_2k("2K", "") is False
    assert is_native_2k("2K", "Upscaled") is False
    assert is_native_2k("2K", "Повышенное разрешение") is False
    assert is_native_2k("1K", "Исходный размер") is False


def test_pro_image_download_skips_upscale_but_veo_video_keeps_it():
    image_source = ast.get_source_segment(SOURCE, _method("generate_image_to_file"))
    video_source = ast.get_source_segment(SOURCE, _method("generate_video_to_file"))
    assert "flow_profile_uses_native_2k_images(self.profile)" in image_source
    assert "profile_supports_native_2k" in image_source
    assert "_flow_is_native_2k_image_option(item_label, item_caption)" in image_source
    assert "пропускаю серверный апскейл" in image_source
    assert "flow_profile_uses_native_2k_images" not in video_source
    assert "upscale_options" in video_source
    assert "1080p" in video_source


def test_final_hud_compactor_preserves_prompt_paragraphs():
    namespace = _exec_functions(
        ("enforce_no_game_ui_prompt",),
        {
            "re": re,
            "NO_GAME_UI_PROMPT_RULE": LONG_UI,
            "COMPACT_NO_GAME_UI_PROMPT_RULE": NO_GAME_UI,
        },
    )
    original = "Scene action and location.\n\nCHARACTER LOCK: preserve the exact identity.\n\nSETTING ERA LOCK: 1990s Poland."
    result = namespace["enforce_no_game_ui_prompt"](original, "image")
    assert "Scene action and location.\n\nCHARACTER LOCK" in result
    assert "\n\nSETTING ERA LOCK" in result
    assert result.endswith(NO_GAME_UI)
    assert LONG_UI not in result


def test_still_prompt_builder_uses_compact_context_and_does_not_add_long_frame_twice():
    builder = ast.get_source_segment(SOURCE, _top_function("generate_image_prompt"))
    context = ast.get_source_segment(SOURCE, _top_function("contextual_visual_integrity_rules"))
    submit = ast.get_source_segment(SOURCE, _method("_generate_ready_tile_with_retry"))
    assert "compact=True" in builder
    assert "base_prompt += \"\n\n\" + FULL_BLEED_FRAME_RULES" not in builder
    assert "if compact:" in context
    assert "FLOW_IMAGE_REFERENCE_PRIORITY_RULE" in context
    assert "compact_flow_image_prompt(prompt)" in submit


def test_compact_context_retains_cast_and_reference_wardrobe_priority_without_duplicate_shadow_rules():
    namespace = _exec_functions(
        ("contextual_visual_integrity_rules",),
        {
            "Any": Any,
            "narration_language_name": lambda language: "Polish",
            "FLOW_IMAGE_REFERENCE_PRIORITY_RULE": (
                "IMAGE REFERENCE PRIORITY: reference #1 defines protagonist identity and default wardrobe."
            ),
        },
    )
    rules = namespace["contextual_visual_integrity_rules"](
        {"country": "Poland", "era": "1990s"},
        "PROTAGONIST",
        "pl",
        reference_attached=True,
        crowd_bg=False,
        compact=True,
    )
    assert "CAST=PROTAGONIST" in rules
    assert "IMAGE REFERENCE PRIORITY" in rules
    assert "default wardrobe" in rules
    assert "STORY FACTS" in rules
    assert "NATURAL FACE SHADOW" not in rules


def test_final_image_reference_lock_is_added_once_and_video_reference_flow_is_unchanged():
    image_lock = ast.get_source_segment(SOURCE, _top_function("enforce_flow_image_reference_identity_prompt"))
    submit = ast.get_source_segment(SOURCE, _method("_generate_ready_tile_with_retry"))
    assert "reference #1 is authoritative" in SOURCE
    assert "enforce_flow_image_reference_identity_prompt(prompt, reference_images)" in submit
    assert "location_only" in image_lock
    assert "FLOW_IMAGE_REFERENCE_PRIORITY_MARKER" in image_lock


def test_gemini_secret_file_helper_is_present_and_reads_lines():
    helper = _top_function("read_secret_lines")
    module_level_use = next(
        node for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "GEMINI_API_KEYS" for target in node.targets)
    )
    assert helper.lineno < module_level_use.lineno

    namespace = _exec_functions(("read_secret_lines",), {"Path": Path})
    with tempfile.TemporaryDirectory() as temp_dir:
        secret_file = Path(temp_dir) / "gemini_keys.txt"
        secret_file.write_text("# comment\n  key-one  \n\nkey-two\n", encoding="utf-8")
        assert namespace["read_secret_lines"](secret_file) == ["key-one", "key-two"]
        assert namespace["read_secret_lines"](Path(temp_dir) / "missing.txt") == []


def test_v881013_retains_baseline_file_media_and_channel_helpers():
    required = (
        "now_iso",
        "_trim_dangling_filename_words",
        "_truncate_filename_at_word_boundary",
        "safe_name",
        "_is_audience_meta_narration",
        "_audience_meta_visual_description",
        "atomic_write_json",
        "safe_channel_history_filename",
        "channel_history_file_path",
        "load_channel_history",
        "append_channel_history_record",
        "channel_history_recent_asset_order",
        "_audio_rotation_candidates",
        "channel_history_prompt_context",
        "build_youtube_description_prompt",
        "_channel_story_keywords",
        "build_story_fingerprint",
        "detect_channel_history_overlap",
        "resolve_channel_history_id",
        "_history_variety_value",
        "choose_channel_thumbnail_style_profile",
        "choose_channel_montage_style_profile",
        "build_channel_variety_profile",
        "initialize_channel_variety_profile",
        "choose_channel_thumbnail_cue",
        "build_channel_history_record_from_state",
        "get_duration",
        "get_video_resolution",
        "is_valid_audio",
        "is_valid_video",
        "is_valid_image",
        "is_preview_delivery_asset",
        "preview_image_has_delivery_size",
        "normalize_preview_image_1280x720",
        "_looks_photorealistic_in_2d_style",
        "_image_frame_edge_report",
        "_only_side_seam_issues",
        "repair_image_side_seam",
        "image_quality_issues",
    )
    top_level = {
        node.name for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    assert set(required).issubset(top_level)
    assignments = {
        target.id
        for node in MODULE.body if isinstance(node, ast.Assign)
        for target in node.targets if isinstance(target, ast.Name)
    }
    assert {"GEMINI_KEYS_FILE", "GEMINI_PROXIES_FILE"}.issubset(assignments)
    helper = _top_function("read_secret_lines")
    module_level_use = next(
        node for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "GEMINI_API_KEYS" for target in node.targets)
    )
    assert helper.lineno < module_level_use.lineno



def test_logging_is_initialized_before_import_time_gemini_proxy_loading():
    basic_config = next(
        node for node in MODULE.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "logging"
        and node.value.func.attr == "basicConfig"
    )
    logger_assignment = next(
        node for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "log" for target in node.targets)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "logging"
        and node.value.func.attr == "getLogger"
    )
    log_filter_class = next(
        node for node in MODULE.body
        if isinstance(node, ast.ClassDef) and node.name == "_FlowWorkerLogFilter"
    )
    add_filter = next(
        node for node in MODULE.body
        if isinstance(node, ast.Expr)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Attribute)
        and isinstance(node.value.func.value, ast.Name)
        and node.value.func.value.id == "log"
        and node.value.func.attr == "addFilter"
        and node.value.args
        and isinstance(node.value.args[0], ast.Call)
        and isinstance(node.value.args[0].func, ast.Name)
        and node.value.args[0].func.id == "_FlowWorkerLogFilter"
    )
    proxy_initialization = next(
        node for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "GEMINI_PROXIES_LIST" for target in node.targets)
        and isinstance(node.value, ast.Call)
        and isinstance(node.value.func, ast.Name)
        and node.value.func.id == "load_gemini_proxies"
    )
    assert (
        basic_config.lineno
        < logger_assignment.lineno
        < log_filter_class.lineno
        < add_filter.lineno
        < proxy_initialization.lineno
    )


def test_pro_native_2k_download_uses_one_verified_submenu_sequence():
    image_method = ast.get_source_segment(SOURCE, _method("generate_image_to_file"))
    pro_start = image_method.index("if profile_supports_native_2k:")
    lite_start = image_method.index("# Nano Banana Lite profiles retain", pro_start)
    pro_branch = image_method[pro_start:lite_start]

    assert "self._open_native_2k_image_submenu(download)" in pro_branch
    assert "2K (native Nano Banana 3)" in pro_branch
    assert "reopen_menu()" not in pro_branch
    assert "wait_download_from_click(" in pro_branch

    submenu = ast.get_source_segment(SOURCE, _method("_open_native_2k_image_submenu"))
    assert "row.hover(" in submenu
    assert "row.click(" in submenu
    assert "find_native_2k_image_option()" in submenu

    find_native = ast.get_source_segment(SOURCE, _method("find_native_2k_image_option"))
    assert "_flow_is_native_2k_image_option(label_text, caption_text)" in find_native
    assert "caption_node.is_visible()" in find_native

    right_click = ast.get_source_segment(SOURCE, _method("_right_click_exact_tile"))
    assert 'target_kind == "image"' in right_click
    assert 'tile.locator("img.thumbnail[src], img[src]").first' in right_click
    assert "candidates = [media]" in right_click

    find_download = ast.get_source_segment(SOURCE, _method("find_download_label"))
    assert 'items = self.page.locator("span.item-text")' in find_download
    assert 'content.locator("mat-icon")' in find_download
    assert 'icon_name not in {"download", "file_download"}' in find_download

def main():
    test_compactor_replaces_legacy_format_block_and_preserves_safety_suffix()
    test_compactor_preserves_the_deliberate_2x2_grid_contract()
    test_supports_video_flag_selects_native_nano_banana_2k_without_affecting_lite()
    test_pro_image_download_skips_upscale_but_veo_video_keeps_it()
    test_pro_native_2k_download_uses_one_verified_submenu_sequence()
    test_still_prompt_builder_uses_compact_context_and_does_not_add_long_frame_twice()
    test_compact_context_retains_cast_and_reference_wardrobe_priority_without_duplicate_shadow_rules()
    test_final_hud_compactor_preserves_prompt_paragraphs()
    test_final_image_reference_lock_is_added_once_and_video_reference_flow_is_unchanged()
    test_gemini_secret_file_helper_is_present_and_reads_lines()
    test_logging_is_initialized_before_import_time_gemini_proxy_loading()
    test_v881013_retains_baseline_file_media_and_channel_helpers()
    assert 'PIPELINE_VERSION = "2026-12-29-V88.10.13-COMPACT-PROMPTS-NATIVE-NB3-2K"' in SOURCE
    print("V88.10.13 compact image prompt / native Nano Banana 2K regressions: PASS")


if __name__ == "__main__":
    main()
