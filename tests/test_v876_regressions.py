from __future__ import annotations

import ast
import asyncio
import hashlib
import pathlib
import re
import shutil
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

SOURCE = pathlib.Path("flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")


def _top_level_function(name: str):
    return next(
        node for node in MODULE.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _controller_method(name: str):
    controller = next(
        node for node in MODULE.body
        if isinstance(node, ast.ClassDef) and node.name == "FlowController"
    )
    return next(
        node for node in controller.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    )


def _matcher_namespace():
    nodes = [
        _top_level_function("_normalize_flow_upload_label"),
        _top_level_function("_flow_upload_button_matches"),
    ]
    assignments = [
        node for node in MODULE.body
        if isinstance(node, ast.Assign)
        and any(
            isinstance(target, ast.Name) and target.id in {
                "_FLOW_UPLOAD_ALLOWED_LABELS",
                "_FLOW_UPLOAD_BLOCKED_LABELS",
                "_FLOW_UPLOAD_ICON_NAMES",
            }
            for target in node.targets
        )
    ]
    namespace = {"Any": Any, "re": re}
    exec(compile(ast.Module(body=assignments + nodes, type_ignores=[]),
                 "v876_upload_match.py", "exec"), namespace)
    return namespace


class _ButtonMarkupParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.buttons = []
        self.current = None
        self.in_footer_label = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "button":
            self.current = {
                "text": "",
                "footer_text": "",
                "class": attrs.get("class", ""),
                "aria": attrs.get("aria-label", ""),
                "role": attrs.get("role", ""),
            }
        elif (
            self.current is not None
            and tag == "span"
            and "sidebar-footer-btn-text" in attrs.get("class", "").split()
        ):
            self.in_footer_label = True
            self.current["class"] += " " + attrs.get("class", "")

    def handle_endtag(self, tag):
        if tag == "span":
            self.in_footer_label = False
        elif tag == "button" and self.current is not None:
            self.buttons.append(self.current)
            self.current = None
            self.in_footer_label = False

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"] += data
            if self.in_footer_label:
                self.current["footer_text"] += data


async def _immediate_sleep(_seconds):
    return None


def test_upload_button_matching_en_ru_and_uploads_tab():
    ns = _matcher_namespace()
    matches = ns["_flow_upload_button_matches"]

    cases = (
        ('<button><span class="sidebar-footer-btn-text">Upload media</span></button>', True),
        ('<button><span class="sidebar-footer-btn-text">Загрузить</span></button>', True),
        ('<button><span class="sidebar-footer-btn-text">Загрузить медиа</span></button>', True),
        ('<button>Загрузить файл</button>', True),
        ('<button>Загрузить изображение</button>', True),
        ('<button>Upload image</button>', True),
        ('<button>Upload file</button>', True),
        ('<button>Uploads</button>', False),
        ('<button>Загрузки</button>', False),
    )
    for markup, expected in cases:
        parser = _ButtonMarkupParser()
        parser.feed(markup)
        assert len(parser.buttons) == 1, markup
        button = parser.buttons[0]
        visible_label = button["footer_text"] or button["text"]
        actual = matches(
            visible_label,
            button["aria"],
            "",
            button["role"],
            button["class"],
        )
        assert actual is expected, (markup, actual, expected)

    # The icon fallback is only accepted when the accessible/visible label is upload-related.
    assert matches("Upload from computer", "", "cloud_upload", "button", "")
    assert matches("", "Upload from computer", "drive_folder_upload", "button", "")
    assert not matches("Uploads", "", "cloud_upload", "button", "")
    assert not matches("Browse files", "", "cloud_upload", "button", "")
    assert not matches("Upload media", "", "", "tab", "")


def test_sidebar_footer_fallback_closes_modal_uploads_and_reopens_picker():
    method = _controller_method("_click_upload_action")
    namespace = {
        "Path": Path,
        "FLOW_FILE_DIALOG_LOCK": asyncio.Lock(),
        "asyncio": type("ImmediateAsyncio", (), {
            "sleep": staticmethod(_immediate_sleep),
        })(),
        "time": type("FastTime", (), {
            "calls": 0,
            "monotonic": classmethod(lambda cls: (
                setattr(cls, "calls", cls.calls + 1) or (0.0 if cls.calls <= 2 else 3.0)
            )),
        }),
        "re": re,
        "FlowTechnicalError": RuntimeError,
        "PlaywrightTimeoutError": TimeoutError,
        "log": type("NullLog", (), {
            "info": staticmethod(lambda *_a, **_k: None),
            "warning": staticmethod(lambda *_a, **_k: None),
            "error": staticmethod(lambda *_a, **_k: None),
        })(),
    }
    exec(compile(ast.Module(body=[method], type_ignores=[]),
                 "v876_upload_fallback.py", "exec"), namespace)
    upload_method = namespace["_click_upload_action"]

    class MockPage:
        def __init__(self, owner):
            self.owner = owner
            self.keyboard = self

        async def press(self, key):
            assert key == "Escape"
            self.owner.events.append("escape")
            self.owner.modal_closed = True

    class MockDialog:
        pass

    class MockFooterButton:
        pass

    class MockController:
        _click_upload_action = upload_method

        def __init__(self, path):
            self.page = MockPage(self)
            self.path = path
            self.events = []
            self.modal_closed = False
            self.modal = MockDialog()
            self.footer_button = MockFooterButton()

        def _close_native_file_dialog_if_open(self):
            return False

        async def _flow_active_asset_dialog(self):
            return None if self.modal_closed else self.modal

        async def _find_image_upload_input(self, scope=None):
            return None

        async def _flow_find_upload_button(self, scope, *, footer_only=False, legacy_only=False):
            if scope is self.modal:
                return None
            if footer_only and scope is self.page:
                self.events.append("footer_button_found")
                return self.footer_button
            return None

        async def _flow_upload_file_via_button(self, target, file_path, input_scope=None):
            assert target is self.footer_button
            assert Path(file_path).resolve() == self.path.resolve()
            assert input_scope is self.page
            self.events.append("sidebar_footer_upload")

        async def _asset_picker_is_open(self):
            return False

        async def _click_add_menu_control(self):
            self.events.append("reopen_plus")

        async def _flow_upload_debug_report(self, dialog=None):
            return "mocked DOM diagnostics"

    async def run(path):
        controller = MockController(path)
        await controller._click_upload_action(path)
        assert controller.events == [
            "escape",
            "footer_button_found",
            "sidebar_footer_upload",
            "reopen_plus",
        ], controller.events
        assert controller.modal_closed is True
        return controller

    with tempfile.TemporaryDirectory(prefix="v876-upload-") as temp_dir:
        file_path = Path(temp_dir) / "AGRIPPINA_KOVALEVA_f1a88d8d.jpg"
        file_path.write_bytes(b"mock reference image")
        asyncio.run(run(file_path))


def test_unique_preview_reference_filename_and_cleanup():
    names = {
        "make_unique_flow_preview_reference_copy",
        "prepare_thumbnail_flow_reference_paths",
        "generate_thumbnail_with_unique_flow_references",
    }
    nodes = [_top_level_function(name) for name in sorted(names)]
    namespace = {
        "Path": Path,
        "re": re,
        "hashlib": hashlib,
        "shutil": shutil,
        "asyncio": asyncio,
        "log": type("NullLog", (), {
            "warning": staticmethod(lambda *_a, **_k: None),
        })(),
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]),
                 "v876_preview_hash.py", "exec"), namespace)

    with tempfile.TemporaryDirectory(prefix="v876-preview-") as temp_dir:
        root = Path(temp_dir)
        project_a = root / "project_a"
        project_b = root / "project_b"
        work_dir = root / "_flow_work"
        project_a.mkdir()
        project_b.mkdir()
        preview_a = project_a / "Preview_Original.jpg"
        preview_b = project_b / "Preview_Original.jpg"
        preview_a.write_bytes(b"project A original preview content")
        preview_b.write_bytes(b"project B original preview content")

        copy_a = namespace["make_unique_flow_preview_reference_copy"](preview_a, work_dir)
        copy_b = namespace["make_unique_flow_preview_reference_copy"](preview_b, work_dir)
        assert copy_a.name.startswith("PREVIEW_REF_") and copy_a.suffix == ".jpg", copy_a.name
        assert copy_b.name.startswith("PREVIEW_REF_") and copy_b.suffix == ".jpg", copy_b.name
        assert re.fullmatch(r"PREVIEW_REF_[0-9a-f]{8}(?:_[0-9a-f]{8})?\.jpg", copy_a.name)
        assert copy_a.name != copy_b.name, (copy_a.name, copy_b.name)
        assert copy_a.read_bytes() == preview_a.read_bytes()
        assert copy_b.read_bytes() == preview_b.read_bytes()

        upload_paths, temporary_paths = namespace["prepare_thumbnail_flow_reference_paths"](
            [preview_a], work_dir
        )
        assert len(upload_paths) == 1 and upload_paths[0].name.startswith("PREVIEW_REF_")
        assert temporary_paths == upload_paths

        captured = {}

        async def fake_generate_flow_with_failover(
                manager, playwright, task_type, prompt, output_path,
                reference_images=None, preferred_account=None, pin_profile=False,
        ):
            assert task_type == "image"
            assert reference_images and reference_images[0].name.startswith("PREVIEW_REF_")
            assert reference_images[0].is_file()
            captured["path"] = reference_images[0]
            captured["name"] = reference_images[0].name
            output_path.write_bytes(b"generated thumbnail")

        namespace["generate_flow_with_failover"] = fake_generate_flow_with_failover
        output_path = root / "Preview_Similar_To_Original.jpg"
        asyncio.run(namespace["generate_thumbnail_with_unique_flow_references"](
            object(), object(), "thumbnail prompt", output_path, [preview_a], work_dir,
        ))
        assert captured["name"].startswith("PREVIEW_REF_")
        assert not captured["path"].exists(), "temporary hashed reference was not cleaned in finally"
        assert preview_a.name == "Preview_Original.jpg"
        assert preview_a.is_file() and preview_b.is_file()


def main():
    test_upload_button_matching_en_ru_and_uploads_tab()
    test_sidebar_footer_fallback_closes_modal_uploads_and_reopens_picker()
    test_unique_preview_reference_filename_and_cleanup()
    print("V87.6 isolated Flow upload + preview reference regressions: PASS")


if __name__ == "__main__":
    main()
