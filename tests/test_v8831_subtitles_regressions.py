from __future__ import annotations

import ast
import asyncio
import builtins
import copy
import difflib
import inspect
import json
import math
import os
import pathlib
import re
import shutil
import subprocess
import symtable
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = pathlib.Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")
FUNCTIONS = {node.name: node for node in MODULE.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
CALLOUT_CONSTANTS = {"_CALLOUT_ABBREVIATION_GROUPS"}
ASSIGNMENTS = [
    node for node in MODULE.body
    if isinstance(node, (ast.Assign, ast.AnnAssign))
    and any(isinstance(target, ast.Name) and target.id in CALLOUT_CONSTANTS
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]))
]


class CaptureLog:
    def __init__(self):
        self.rows = []

    def info(self, *args, **kwargs):
        self.rows.append(("info", args))

    def warning(self, *args, **kwargs):
        self.rows.append(("warning", args))

    def error(self, *args, **kwargs):
        self.rows.append(("error", args))


def isolated(names: tuple[str, ...] | list[str], *, assignments=(), **globals_: Any):
    missing = [name for name in names if name not in FUNCTIONS]
    assert not missing, f"Missing isolated V88.3.1 functions: {missing}"
    nodes = list(assignments) + [FUNCTIONS[name] for name in names]
    values = {
        "Any": Any, "Path": Path, "SimpleNamespace": SimpleNamespace,
        "re": re, "math": math, "json": json, "copy": copy, "difflib": difflib,
        "unicodedata": unicodedata, "defaultdict": defaultdict, "os": os,
        "shutil": shutil, "subprocess": subprocess, "FFMPEG_BIN": "ffmpeg",
        "HW_ENCODER": "h264_nvenc", "ENCODER_PRESET": "p4", "FFMPEG_CLEAN_META_AV": [],
        "FPS": 30, "SUBTITLE_MARGIN_V": 16, "SUBTITLE_FONT_SIZE": 25,
        "ENABLE_UNIFIED_LOOK_PASS": True, "CALLOUT_MAX_PER_MINUTE": 1.2,
        "CALLOUT_MIN_GAP_SEC": 18.0, "ENABLE_PROGRAMMATIC_CALLOUTS": True,
        "CALLOUTS_GUI_ENABLED": True,
        "ensure_directory": lambda path: Path(path).mkdir(parents=True, exist_ok=True),
        "is_valid_video": lambda path: Path(path).is_file() and Path(path).stat().st_size > 0,
        "_stage_subtitle_file_for_ffmpeg": lambda path: Path(path),
        "_ffmpeg_filter_quote": lambda value: str(value),
        "build_unified_look_filter": lambda style, variety_profile=None: "eq=contrast=1.02",
        "normalize_visual_style": lambda value: str(value),
        "build_programmatic_callout_ffmpeg_input_args": lambda cards, fps: [],
        "get_duration": lambda path: 10.0,
        "log": CaptureLog(),
    }
    values.update(globals_)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "v8831_isolated.py", "exec"), values)
    return values


def test_hardsub_is_opt_in_and_unified_look_is_kept_in_both_modes():
    ns = isolated(("add_subtitles_to_video", "build_programmatic_callout_filter_graph"))
    assert inspect.signature(ns["add_subtitles_to_video"]).parameters["burn_subtitles"].default is False
    with tempfile.TemporaryDirectory(prefix="v8831-hardsub-") as directory:
        root = Path(directory)
        video = root / "input.mp4"
        video.write_bytes(b"input video bytes")
        commands = []
        real_run = subprocess.run

        def fake_run(command, **kwargs):
            commands.append(list(command))
            Path(command[-1]).write_bytes(b"rendered mp4 bytes")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        ns["subprocess"].run = fake_run
        try:
            clean = ns["add_subtitles_to_video"](
                video, root / "missing.ass", root, "clean", visual_style_id="realistic",
                variety_profile={"ambient_gain_db": -15.5},
            )
            assert clean == root / "clean.mp4"
            clean_cmd = commands[-1]
            clean_filter = clean_cmd[clean_cmd.index("-vf") + 1]
            assert "eq=contrast=1.02" in clean_filter and "subtitles=filename=" not in clean_filter
            assert any(row[0] == "info" and row[1][0].startswith("[Subtitles] Hardsub disabled")
                       for row in ns["log"].rows)
            ass_file = root / "input.ass"
            ass_file.write_text("[Script Info]\\n" + ("; test subtitle row\\n" * 4), encoding="utf-8")
            burned = ns["add_subtitles_to_video"](
                video, ass_file, root, "burned", visual_style_id="realistic", burn_subtitles=True,
            )
            assert burned == root / "burned.mp4"
            burned_cmd = commands[-1]
            assert "subtitles=filename=" in burned_cmd[burned_cmd.index("-vf") + 1]
        finally:
            ns["subprocess"].run = real_run
        graph = ns["build_programmatic_callout_filter_graph"](
            "eq=contrast=1.02", "", [{"png_path": "callout.png", "start_sec": 12.0, "end_sec": 15.0}],
        )
        assert "[0:v]eq=contrast=1.02[lookpass]" in graph
        assert "[callout_overlay0]null[v]" in graph and "subtitles=" not in graph


def test_transcribe_audio_ass_export_disables_unsafe_short_segment_merges():
    transcribe = FUNCTIONS["transcribe_audio"]
    calls = [
        node for node in ast.walk(transcribe)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "result"
        and node.func.attr == "to_ass"
    ]
    assert len(calls) == 2, f"Expected both initial and proofread ASS exports, found {len(calls)}"
    for call in calls:
        min_dur = next((kw.value for kw in call.keywords if kw.arg == "min_dur"), None)
        assert min_dur is not None and ast.unparse(min_dur) == "0.0", ast.unparse(call)


def test_external_srt_is_utf8_without_bom_and_has_valid_subrip_timing():
    ns = isolated(("_srt_timestamp", "export_external_srt"))
    with tempfile.TemporaryDirectory(prefix="v8831-srt-") as directory:
        output = Path(directory) / "Final_Video.srt"
        segments = [
            {"start": 1.234, "end": 3.5, "text": "От тёплого сияния..."},
            {"start": 65.0, "end": 68.125, "text": "в Соединённых Штатах"},
        ]
        assert ns["export_external_srt"](segments, output) == output
        raw = output.read_bytes()
        text = raw.decode("utf-8")
        assert raw and not raw.startswith(b"\xef\xbb\xbf")
        assert re.search(r"(?m)^1\n00:00:01,234 --> 00:00:03,500\nОт тёплого сияния\.\.\.$", text)
        assert re.search(r"(?m)^2\n00:01:05,000 --> 00:01:08,125\nв Соединённых Штатах$", text)
        assert len(re.findall(r"(?m)^\d+$", text)) == 2


def test_proofread_restores_initial_and_internal_short_function_words_without_timing_shift():
    ns = isolated(("_normalized_narration_tokens", "_merge_split_whisper_tokens",
                   "_sync_whisper_word_timings", "proofread_whisper_segments"))
    cases = [
        ([{"start": 0.42, "end": 2.85, "text": "Тёплого сияния достаточно."}],
         "От тёплого сияния достаточно.", "От тёплого сияния достаточно."),
        ([{"start": 4.2, "end": 11.6,
           "text": "Мы наблюдаем Соединённых Штатах и пространстве-времени движемся горизонту событий."}],
         "Мы наблюдаем в Соединённых Штатах и в пространстве-времени движемся к горизонту событий.",
         "Мы наблюдаем в Соединённых Штатах и в пространстве-времени движемся к горизонту событий."),
    ]
    for segments, source_text, expected in cases:
        start, end = segments[0]["start"], segments[0]["end"]
        corrected, stats = ns["proofread_whisper_segments"](segments, source_text, _allow_fragment_merge=False)
        assert corrected[0]["text"] == expected, corrected[0]["text"]
        assert corrected[0]["start"] == start and corrected[0]["end"] == end
        assert stats["token_edits"] >= 1
    first, _stats = ns["proofread_whisper_segments"](
        [{"start": 0.0, "end": 2.0, "text": "Тёплого сияния..."}], "От тёплого сияния...",
        _allow_fragment_merge=False,
    )
    assert first[0]["text"].startswith("От тёплого")
    assert not first[0]["text"].startswith("От Тёплого")


def test_callout_validator_accepts_nominative_location_against_oblique_transcript():
    captured_prompts = []
    response = {"cards": [{
        "type": "location", "title": "Соединённые Штаты", "subtitle": "",
        "start_sec": 12.0, "duration_sec": 3.5,
    }]}
    ns = isolated(
        ("_callout_normalized_tokens", "_callout_number_word_value", "_callout_numeric_value",
         "_callout_token_matches", "_callout_token_supported", "_callout_is_numeric_token",
         "plan_programmatic_callouts"),
        assignments=ASSIGNMENTS,
        call_text_api=lambda prompt: (captured_prompts.append(prompt) or json.dumps(response, ensure_ascii=False)),
    )
    transcript = [{"start": 8.0, "end": 24.0,
                   "text": "В экспедиции работают в Соединённых Штатах и изучают северные территории."}]
    cards = ns["plan_programmatic_callouts"](transcript, 70.0, "ru", "geography-test")
    assert len(cards) == 1, cards
    assert cards[0]["title"] == "Соединённые Штаты"
    prompt = captured_prompts[0]
    assert "именительном падеже" in prompt
    assert "Соединённых Штатах" in prompt and "Соединённые Штаты" in prompt
    assert ns["_callout_token_supported"]("Соединённые", ["Соединённых"])
    assert ns["_callout_token_supported"]("Штаты", ["Штатах"])


def test_flow_slow_network_warning_formats_all_arguments_without_type_error():
    class FormattingLog:
        def __init__(self):
            self.warning_messages = []

        @staticmethod
        def _format(args):
            return args[0] % tuple(args[1:]) if len(args) > 1 else (args[0] if args else "")

        def info(self, *args, **kwargs):
            self._format(args)

        def warning(self, *args, **kwargs):
            self.warning_messages.append(self._format(args))

        def error(self, *args, **kwargs):
            self._format(args)

    class TestFlowTechnicalError(Exception):
        pass

    class ResetPage:
        url = "https://flow.google.com/"

        def is_closed(self):
            return False

        async def goto(self, *args, **kwargs):
            raise RuntimeError("net::ERR_CONNECTION_RESET")

    class Controller:
        def __init__(self):
            self.page = ResetPage()

        async def _wait_for_flow_document_ready(self, timeout):
            return False

    method = next(
        node for cls in MODULE.body if isinstance(cls, ast.ClassDef) and cls.name == "FlowController"
        for node in cls.body if isinstance(node, ast.AsyncFunctionDef)
        and node.name == "_open_flow_home_slow_network"
    )
    logger = FormattingLog()
    namespace = {
        "asyncio": asyncio, "FlowTechnicalError": TestFlowTechnicalError,
        "FLOW_HOME_URL": "https://flow.google.com/",
        "FLOW_PAGE_NAVIGATION_ATTEMPTS": 1, "FLOW_PAGE_NAVIGATION_TIMEOUT_MS": 1000,
        "FLOW_PAGE_READY_TIMEOUT_SECONDS": 0, "log": logger,
    }
    exec(compile(ast.Module(body=[method], type_ignores=[]), "v8831_flow_method.py", "exec"), namespace)
    Controller._open_flow_home_slow_network = namespace["_open_flow_home_slow_network"]
    try:
        asyncio.run(Controller()._open_flow_home_slow_network("test-profile"))
    except TestFlowTechnicalError:
        pass
    assert logger.warning_messages
    assert any("ERR_CONNECTION_RESET" in message for message in logger.warning_messages)


def test_gui_defaults_and_stage4_signature_include_hardsub_setting():
    run_pipeline = next(node for node in MODULE.body
                        if isinstance(node, ast.AsyncFunctionDef) and node.name == "run_pipeline")
    args, defaults = run_pipeline.args.args, run_pipeline.args.defaults
    default_map = {arg.arg: default for arg, default in zip(args[-len(defaults):], defaults)}
    assert "burn_subtitles" in default_map and isinstance(default_map["burn_subtitles"], ast.Constant)
    assert default_map["burn_subtitles"].value is False
    assert '"burn_subtitles_enabled": bool(burn_subtitles)' in SOURCE
    assert 'saved_settings.get("burn_subtitles", False)' in SOURCE
    assert '"burn_subtitles": burn_subtitles_enabled' in SOURCE
    assert "burn_subtitles=%s" in SOURCE
    assert (
        'PIPELINE_VERSION = "2026-12-27-V88.10.6-HAPP-LAST-RESORT-FLOW-ROTATION"' in SOURCE
        or any(
            f'PIPELINE_VERSION = "2026-12-24-{version}-' in SOURCE
            for version in ("V88.10.2", "V88.10.3", "V88.10.4", "V88.10.5")
        )
    )



def test_process_project_hardsub_signature_and_ast_wiring():
    # Build just the two definitions so inspect.signature checks the actual
    # callable signatures without importing the heavyweight browser pipeline.
    signature_namespace = {"Path": Path, "FlowAccountManager": object}
    signature_nodes = [FUNCTIONS["process_project"], FUNCTIONS["run_pipeline"]]
    exec(
        compile(ast.Module(body=signature_nodes, type_ignores=[]), "v8832_signatures.py", "exec"),
        signature_namespace,
    )
    for function_name in ("process_project", "run_pipeline"):
        parameter = inspect.signature(signature_namespace[function_name]).parameters.get("burn_subtitles")
        assert parameter is not None, function_name
        assert parameter.default is False, function_name

    run_pipeline = FUNCTIONS["run_pipeline"]
    process_calls = [
        node for node in ast.walk(run_pipeline)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "process_project"
    ]
    assert len(process_calls) == 1, f"Unexpected process_project call count: {len(process_calls)}"
    for call in process_calls:
        keyword = next((item for item in call.keywords if item.arg == "burn_subtitles"), None)
        assert keyword is not None, ast.unparse(call)
        assert ast.unparse(keyword.value) == "bool(burn_subtitles)"

    run_gui = FUNCTIONS["run_gui"]
    pipeline_calls = [
        node for node in ast.walk(run_gui)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "run_pipeline"
    ]
    assert len(pipeline_calls) == 1, f"Unexpected run_pipeline call count in GUI: {len(pipeline_calls)}"
    gui_keyword = next(
        (item for item in pipeline_calls[0].keywords if item.arg == "burn_subtitles"),
        None,
    )
    assert gui_keyword is not None
    assert ast.unparse(gui_keyword.value) == "burn_subtitles_enabled"
    assert 'saved_settings.get("burn_subtitles", False)' in SOURCE
    assert "burn_subtitles_enabled = bool(burn_subtitles_var.get())" in SOURCE
    assert '"burn_subtitles": burn_subtitles_enabled' in SOURCE


def test_process_project_run_pipeline_and_gui_have_no_unresolved_global_names():
    module_table = symtable.symtable(SOURCE, "flow_pipeline.py", "exec")
    module_names = set(module_table.get_identifiers())
    builtin_names = set(dir(builtins))

    for function_name in ("process_project", "run_pipeline", "run_gui"):
        function_node = FUNCTIONS[function_name]
        matching_scopes = [
            child for child in module_table.get_children()
            if child.get_name() == function_name and child.get_lineno() == function_node.lineno
        ]
        assert len(matching_scopes) == 1, f"Could not identify symtable scope for {function_name}"
        pending = [matching_scopes[0]]
        unresolved = []
        while pending:
            scope = pending.pop()
            for symbol in scope.get_symbols():
                name = symbol.get_name()
                if symbol.is_global() and symbol.is_referenced():
                    if name not in module_names and name not in builtin_names:
                        unresolved.append(f"{scope.get_name()}:{name}")
            pending.extend(scope.get_children())
        assert not unresolved, f"{function_name} has unresolved global names: {sorted(set(unresolved))}"
