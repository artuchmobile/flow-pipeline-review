from __future__ import annotations

import ast
import difflib
import json
import logging
import math
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

SOURCE = pathlib.Path("flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")

FUNCTIONS = {
    "_flow_quic_modes_after_current",
    "_flow_quic_extra_attempt_budget",
    "_contains_empty_bible_host_markers",
    "_empty_bible_topic_text",
    "_empty_bible_documentary_scene_description",
    "_coerce_empty_bible_scene_plan",
    "_sanitize_empty_bible_generated_prompt",
    "_callout_normalized_tokens",
    "_callout_number_word_value",
    "_callout_numeric_value",
    "_callout_token_matches",
    "_callout_token_supported",
    "_callout_is_numeric_token",
    "plan_programmatic_callouts",
    "render_programmatic_callout_png",
    "build_programmatic_callout_ffmpeg_input_args",
    "build_programmatic_callout_filter_graph",
    "_strip_midas_service_and_negative_clauses",
    "_strip_prompt_boilerplate",
    "_mask_negative_human_phrases",
    "_find_positive_living_match",
}
ASSIGNMENTS = {
    "_EMPTY_BIBLE_HOST_MARKER_PATTERN",
    "_CALLOUT_ABBREVIATION_GROUPS",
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
    assert FUNCTIONS <= extracted, f"Missing isolated helpers: {sorted(FUNCTIONS - extracted)}"

    ns = {
        "Any": Any,
        "Path": Path,
        "Image": Image,
        "ImageDraw": ImageDraw,
        "ImageFont": ImageFont,
        "difflib": difflib,
        "json": json,
        "logging": logging,
        "math": math,
        "os": os,
        "re": re,
        "unicodedata": unicodedata,
        "defaultdict": defaultdict,
        "hashlib": __import__("hashlib"),
        "log": logging.getLogger("v87.2-tests"),
        "FLOW_FINAL_STYLE_LOCK_START": "[[FLOW_STYLE_LOCK_START]]",
        "FLOW_FINAL_STYLE_LOCK_END": "[[FLOW_STYLE_LOCK_END]]",
        "visual_style_description": lambda *args, **kwargs: "",
        "visual_style_rules": lambda *args, **kwargs: "",
        "normalize_visual_style": lambda value: "realistic",
        "FPS": 30,
        "FLOW_QUIC_TOGGLE_MAX_ATTEMPTS": 4,
        "CALLOUT_MAX_PER_MINUTE": 1.2,
        "CALLOUT_MIN_GAP_SEC": 18.0,
        "ENABLE_PROGRAMMATIC_CALLOUTS": True,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v87_2_isolated.py", "exec"), ns)
    return ns


class CaptureLog:
    def __init__(self):
        self.rows = []

    def info(self, message, *args):
        self.rows.append(message % args if args else str(message))

    def warning(self, message, *args):
        self.rows.append(message % args if args else str(message))


def test_callout_grounding_and_number_flexions(ns):
    segments = [
        {
            "start": 10.0, "end": 20.0,
            "text": "За жизнь сердца происходит более двух с половиной миллиардов ударов.",
        },
        {
            "start": 38.0, "end": 50.0,
            "text": "Сердце человека имеет четыре камеры, которые работают согласованно.",
        },
        {
            "start": 78.0, "end": 90.0,
            "text": "Солнце Мексики освещает всё побережье.",
        },
        {
            "start": 118.0, "end": 130.0,
            "text": "Spokojny poranek w Jastarni w 1938 roku.",
        },
    ]
    cards = [
        {
            "type": "stat", "title": "2,5 млрд ударов", "subtitle": "сердце за жизнь",
            "start_sec": 14.0, "duration_sec": 4.5,
        },
        {
            "type": "stat", "title": "4 камеры сердца", "subtitle": "главная полость сердца",
            "start_sec": 42.0, "duration_sec": 2.5,
        },
        {
            "type": "location", "title": "Мексика", "subtitle": "Солнце над Мексикой",
            "start_sec": 82.0, "duration_sec": 3.6,
        },
        {
            "type": "date", "title": "1938 • Jastarnia", "subtitle": "historic seaside resort",
            "start_sec": 122.0, "duration_sec": 3.6,
        },
        {
            "type": "stat", "title": "Марс 2099", "subtitle": "неподтверждённое открытие",
            "start_sec": 162.0, "duration_sec": 3.6,
        },
    ]
    captured = CaptureLog()
    ns["log"] = captured
    ns["call_text_api"] = lambda prompt: json.dumps({"cards": cards}, ensure_ascii=False)
    result = ns["plan_programmatic_callouts"](segments, 240.0, "ru", "callout regression")

    assert [item["title"] for item in result] == [
        "2,5 млрд ударов", "4 камеры сердца", "Мексика", "1938 • Jastarnia"
    ], result
    assert result[0]["duration_sec"] == 4.2
    assert result[1]["duration_sec"] == 3.0
    assert result[0]["subtitle"] == "сердце за жизнь"
    assert result[1]["subtitle"] == "главная полость сердца"
    assert result[2]["subtitle"] == "Солнце над Мексикой"
    assert result[3]["subtitle"] == "", "Unverified subtitle must be cleared without dropping title"
    assert any("[Callouts] Raw LLM cards=5 | accepted=4 | dropped=1" in row for row in captured.rows), captured.rows
    assert any("title_ungrounded=1" in row for row in captured.rows), captured.rows

    # Decimal digits match spoken number words in Russian; standalone numeric words and
    # inflected place/heart names match in Russian and Polish.
    assert ns["_callout_token_supported"]("2,5", ["двух", "с", "половиной"])
    assert ns["_callout_token_supported"]("4", ["четыре"])
    assert ns["_callout_token_matches"]("Мексика", "Мексики")
    assert ns["_callout_token_matches"]("сердце", "сердца")
    assert ns["_callout_token_matches"]("Jastarnia", "Jastarni")
    assert ns["_callout_token_supported"]("1938", ["roku", "1938"])

    # Small timing deviations are clamped/shifted rather than discarded.
    ns["call_text_api"] = lambda prompt: json.dumps({
        "cards": [{
            "type": "chapter", "title": "сердце", "subtitle": "",
            "start_sec": 2.5, "duration_sec": 2.5,
        }]
    }, ensure_ascii=False)
    shifted = ns["plan_programmatic_callouts"](
        [{"start": 0.0, "end": 6.0, "text": "Работа сердца начинается с первого сокращения."}],
        60.0, "ru", "time clamp",
    )
    assert len(shifted) == 1 and shifted[0]["start_sec"] == 3.0
    assert shifted[0]["duration_sec"] == 3.0


def test_dynamic_width_and_real_ffmpeg_overlay(ns, temp_dir):
    short_png = temp_dir / "short.png"
    long_png = temp_dir / "long.png"
    assert ns["render_programmatic_callout_png"]({"title": "1894"}, short_png) == short_png
    assert ns["render_programmatic_callout_png"](
        {"title": "2,5 миллиарда ударов"}, long_png
    ) == long_png
    with Image.open(short_png) as short_image, Image.open(long_png) as long_image:
        assert short_image.width < long_image.width <= 660, (
            short_image.size, long_image.size
        )

    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        raise AssertionError("FFmpeg/FFprobe are required for the V87.2 overlay regression")

    background = temp_dir / "black_6s.mp4"
    output = temp_dir / "callout_overlay.mp4"
    subprocess.run([
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=640x360:r=30:d=6",
        "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-t", "6",
        str(background),
    ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    card = {
        "png_path": str(long_png),
        "start_sec": 2.0,
        "duration_sec": 3.0,
        "end_sec": 5.0,
    }
    png_inputs = ns["build_programmatic_callout_ffmpeg_input_args"]([card], 30)
    assert png_inputs[:6] == ["-loop", "1", "-framerate", "30", "-t", "5.000000"]
    graph = ns["build_programmatic_callout_filter_graph"]("null", "null", [card])
    command = [
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(background), *png_inputs,
        "-filter_complex", graph, "-map", "[v]", "-an", "-t", "6",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(output),
    ]
    subprocess.run(command, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def max_pixel_in_region(second, filename):
        frame = temp_dir / filename
        subprocess.run([
            "ffmpeg", "-y", "-hide_banner", "-loglevel", "error",
            "-ss", str(second), "-i", str(output), "-frames:v", "1", str(frame),
        ], check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with Image.open(frame) as image:
            region = image.convert("RGB").crop((64, 64, 400, 150))
            return max(max(pixel) for pixel in region.getdata())

    assert max_pixel_in_region(0.5, "before.png") < 20, "Card appeared before start_sec"
    assert max_pixel_in_region(3.5, "visible.png") > 80, "Card missing at t=3.5s"
    assert max_pixel_in_region(5.6, "after.png") < 20, "Card persisted after end_sec"

    actual_duration = float(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", str(output),
    ], text=True).strip())
    assert abs(actual_duration - 6.0) < 0.05, actual_duration


def test_empty_character_bible_never_invents_host(ns):
    mode, description = ns["_coerce_empty_bible_scene_plan"](
        "PROTAGONIST", "35-year-old male narrator in a studio",
        "Сегодня мы узнаем о сердце и его четырёх камерах.", 1, True,
    )
    assert mode == "NONE"
    assert "сердце" in description.casefold()
    assert not ns["_contains_empty_bible_host_markers"](description), description

    mode_both, _ = ns["_coerce_empty_bible_scene_plan"](
        "BOTH", "a presenter with a guest", "Сегодня мы узнаем о сердце.", 2, True,
    )
    assert mode_both == "NONE"

    generated = (
        "A 35-year-old male narrator sits in a brightly lit contemporary studio, "
        "speaking to camera."
    )
    cleaned = ns["_sanitize_empty_bible_generated_prompt"](
        generated, "Сегодня мы узнаем о сердце и его четырёх камерах.", "image", True,
    )
    assert "сердце" in cleaned.casefold()
    assert not ns["_contains_empty_bible_host_markers"](cleaned), cleaned

    # A real story with a non-empty bible keeps its protagonist and prompt untouched.
    mode_with_character, description_with_character = ns["_coerce_empty_bible_scene_plan"](
        "PROTAGONIST", "Mateo rides along the coast", "Mateo rides along the coast", 1, False,
    )
    assert mode_with_character == "PROTAGONIST"
    assert description_with_character == "Mateo rides along the coast"
    original_prompt = "Mateo, the protagonist, rides his horse beside the coast."
    assert ns["_sanitize_empty_bible_generated_prompt"](
        original_prompt, "Mateo rides along the coast", "image", False
    ) == original_prompt

    assert "EMPTY_CHARACTER_BIBLE_NO_HOST_RULE" in SOURCE
    assert "if empty_character_bible:" in SOURCE
    assert "generated, segment_text, \"video\", empty_character_bible" in SOURCE
    assert "base_prompt, segment_text, \"image\", empty_character_bible" in SOURCE
    assert "Empty character_bible is authoritative" in SOURCE


def test_midas_animal_negation_and_positive_animals(ns):
    negative = "no people, no animals, macro blood vessels"
    assert ns["_find_positive_living_match"](negative) is None
    cleaned_heading = ns["_strip_midas_service_and_negative_clauses"](
        "ANIMALS\nno people, no creatures, macro blood vessels"
    )
    assert "animals" not in cleaned_heading.casefold()
    assert ns["_find_positive_living_match"](
        "Nube the donkey standing on a hillside"
    ) is not None
    assert ns["_find_positive_living_match"](
        "a giant black stallion in a field"
    ) is not None


def test_four_quic_switches_and_image_budget(ns):
    assert ns["_flow_quic_modes_after_current"]("default") == (
        "disabled", "enabled", "default", "disabled"
    )
    assert ns["_flow_quic_modes_after_current"]("disabled") == (
        "enabled", "default", "disabled", "enabled"
    )
    assert len(ns["_flow_quic_modes_after_current"]("enabled")) == 4

    base_image_budget = 8
    total_budget = base_image_budget + ns["FLOW_QUIC_TOGGLE_MAX_ATTEMPTS"]
    assert total_budget >= 12

    remaining = total_budget
    profile_one_standard = 2
    profile_one_quic = ns["_flow_quic_extra_attempt_budget"](
        "image", remaining, profile_one_standard, target_used=0
    )
    assert profile_one_quic == 4
    remaining -= profile_one_standard + profile_one_quic

    profile_two_standard = 2
    profile_two_quic = ns["_flow_quic_extra_attempt_budget"](
        "image", remaining, profile_two_standard, target_used=4
    )
    assert remaining == 6 and profile_two_quic == 4
    assert profile_two_standard + profile_two_quic <= remaining
    assert "FLOW_MAX_TOTAL_IMAGE_GENERATION_ATTEMPTS = 8" in SOURCE
    assert '"--enable-quic"' in SOURCE
    assert 'quic_mode not in {"default", "disabled", "enabled"}' in SOURCE
    assert "if kind != \"image\":" in SOURCE


def main():
    ns = load_helpers()
    with tempfile.TemporaryDirectory(prefix="flow-v87-2-tests-") as work:
        temp_dir = pathlib.Path(work)
        test_callout_grounding_and_number_flexions(ns)
        test_dynamic_width_and_real_ffmpeg_overlay(ns, temp_dir)
        test_empty_character_bible_never_invents_host(ns)
        test_midas_animal_negation_and_positive_animals(ns)
        test_four_quic_switches_and_image_budget(ns)
    print("V87.2 isolated regression suite: PASS")


if __name__ == "__main__":
    main()
