from __future__ import annotations
import ast
import logging
import re
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "flow_pipeline.py").read_text(encoding="utf-8")
MODULE = ast.parse(SOURCE, filename="flow_pipeline.py")

def _function(name: str, owner: ast.ClassDef | None = None):
    body = owner.body if owner is not None else MODULE.body
    return next(node for node in body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name)

def _class(name: str):
    return next(node for node in MODULE.body if isinstance(node, ast.ClassDef) and node.name == name)

def test_detector_recognizes_exact_message_and_reset():
    node = _function("detect_flow_nano_banana3_image_quota")
    ns = {"Any": Any, "re": re, "FLOW_NANO_BANANA3_QUOTA_FALLBACK_SECONDS": 900, "FLOW_NANO_BANANA3_QUOTA_SAFETY_MARGIN_SECONDS": 90}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "nb3_detector_test.py", "exec"), ns)
    detect = ns["detect_flow_nano_banana3_image_quota"]
    message = "You requested 1 image with 🍌 Nano Banana 3, which has 0 images left and resets in about 2 hours. You can wait for reset."
    result = detect(message)
    assert result is not None
    assert result["reset_after_seconds"] == 7290
    assert detect("Nano Banana 3 has 4 images left and resets in about 2 hours") is None
    assert detect("Veo has 0 images left and resets in about 2 hours") is None

def test_detector_uses_safe_fallback_if_reset_duration_missing():
    node = _function("detect_flow_nano_banana3_image_quota")
    ns = {"Any": Any, "re": re, "FLOW_NANO_BANANA3_QUOTA_FALLBACK_SECONDS": 900, "FLOW_NANO_BANANA3_QUOTA_SAFETY_MARGIN_SECONDS": 90}
    exec(compile(ast.Module(body=[node], type_ignores=[]), "nb3_detector_fallback_test.py", "exec"), ns)
    result = ns["detect_flow_nano_banana3_image_quota"]("Nano Banana 3 has 0 images left. Switch models.")
    assert result is not None and result["reset_after_seconds"] == 990

def test_only_pro_image_tasks_are_blocked_and_expire_cleanly():
    helper = _function("flow_profile_uses_native_2k_images")
    method = _function("model_quota_blocked", _class("FlowAccountManager"))
    ns = {"Any": Any, "time": time, "log": logging.getLogger("nb3-test")}
    exec(compile(ast.Module(body=[helper, method], type_ignores=[]), "nb3_filter_test.py", "exec"), ns)
    class FakeManager:
        model_quota_blocked = ns["model_quota_blocked"]
        def __init__(self):
            self.parallel_state_lock = threading.RLock()
            self.saved = 0
            self.states = {
                "pro_01": type("State", (), {"nano_banana3_reset_at": time.time()+600, "nano_banana3_last_error": "quota"})(),
                "lite_01": type("State", (), {"nano_banana3_reset_at": time.time()+600, "nano_banana3_last_error": "quota"})(),
            }
        def _save_persistent_session_usage(self):
            self.saved += 1
    m=FakeManager()
    pro={"name":"pro_01","supports_video":True}
    lite={"name":"lite_01","supports_video":False}
    assert m.model_quota_blocked(pro,"image") is True
    assert m.model_quota_blocked(pro,"video") is False
    assert m.model_quota_blocked(lite,"image") is False
    m.states["pro_01"].nano_banana3_reset_at=time.time()-1
    assert m.model_quota_blocked(pro,"image") is False
    assert m.states["pro_01"].nano_banana3_reset_at == 0.0
    assert m.saved == 1

def test_profile_selection_skips_model_cooldowns():
    cls=_class("FlowAccountManager")
    available=ast.unparse(_function("available_profiles",cls))
    chooser=ast.unparse(_function("choose_profile",cls))
    pool=ast.unparse(_function("worker_has_selectable_profile",cls))
    assert "model_quota_blocked" in available
    assert "model_quota_blocked" in chooser
    assert "FlowNanoBanana3QuotaWaitError" in chooser
    assert "nano_banana3_blocked_profiles" in pool

def test_persistence_and_specialized_catch_order():
    cls=_class("FlowAccountManager")
    save=ast.unparse(_function("_save_persistent_session_usage",cls))
    load=ast.unparse(_function("_load_persistent_session_usage",cls))
    assert '"nano_banana3_reset_at"' in save and '"nano_banana3_last_error"' in save
    assert '"nano_banana3_reset_at"' in load
    pairs=[
        [h.type.id for h in n.handlers]
        for n in ast.walk(MODULE)
        if isinstance(n,ast.Try)
        and any(isinstance(h.type,ast.Name) and h.type.id=="FlowNanoBanana3QuotaError" for h in n.handlers)
        and any(isinstance(h.type,ast.Name) and h.type.id=="FlowQuotaError" for h in n.handlers)
    ]
    assert len(pairs)>=3
    assert sum(1 for p in pairs if p.index("FlowNanoBanana3QuotaError")<p.index("FlowQuotaError"))>=3

def main():
    test_detector_recognizes_exact_message_and_reset()
    test_detector_uses_safe_fallback_if_reset_duration_missing()
    test_only_pro_image_tasks_are_blocked_and_expire_cleanly()
    test_profile_selection_skips_model_cooldowns()
    test_persistence_and_specialized_catch_order()
    print("V88.10.15 Nano Banana 3 quota cooldown regressions: PASS")

if __name__=="__main__":
    main()
