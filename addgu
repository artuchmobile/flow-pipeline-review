from __future__ import annotations

import ctypes
from ctypes import wintypes
import ipaddress
import json
import logging
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import psutil
import requests

log = logging.getLogger("flow_pipeline")

# AdGuard server-selection policy.
MAX_PING_MS = 150
ALLOW_FALLBACK_ABOVE_MAX_PING = False  # Never select a server above the requested latency ceiling.
MAX_SWITCH_CANDIDATES_PER_CALL = 3
CONNECTION_VERIFY_TIMEOUT_SECONDS = 36.0
CONNECTION_VERIFY_POLL_SECONDS = 1.5
STABLE_IP_CONFIRMATIONS = 2

ADGUARD_EXCLUDE_KEYWORDS = (
    "россия", "russia", "беларус", "belarus", "китай", "china", "гонконг", "hong kong",
)
STATE_FILE = Path(__file__).resolve().parent / "adguard_rotator_state.json"
ADGUARD_EXE_CANDIDATES = [
    Path(r"C:\Program Files\AdGuardVpn\AdGuardVpn.exe"),
    Path(r"C:\Program Files (x86)\AdguardVpn\AdguardVpn.exe"),
    Path(r"C:\Program Files\AdGuard VPN\AdguardVpn.exe"),
    Path(r"C:\Program Files (x86)\AdGuard VPN\AdguardVpn.exe"),
]
_SERVICE_MARKERS = ("svc", "service", "updater", "helper", "crash", "tun", "driver")
_LIST_ROW_RE = re.compile(
    r"^(.+?),\s*(?:Пинг|Ping)\s*:\s*(\d{1,4})\s*(?:мс|ms)", re.IGNORECASE,
)
_rotate_lock = threading.Lock()

SW_SHOW = 5
SW_RESTORE = 9
WM_CLOSE = 0x0010

# Set DPI awareness before pywinauto is imported so UIA and cursor coordinates agree.
if __import__("os").name == "nt":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
else:  # Keeps static analysis/import checks safe outside Windows.
    user32 = None
    kernel32 = None


def _load_state() -> dict[str, Any]:
    if STATE_FILE.is_file():
        try:
            data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "cycle": int(data.get("cycle", 1)),
                    "used": list(data.get("used", [])),
                    "last": str(data.get("last", "")),
                }
        except Exception:
            pass
    return {"cycle": 1, "used": [], "last": ""}


def _save_state(state: dict[str, Any]) -> None:
    try:
        STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        log.warning("[AdGuard UI] Не удалось сохранить состояние %s: %s", STATE_FILE.name, exc)


def get_public_ip(timeout: float = 5.0) -> str | None:
    """Read a literal public IP without inheriting HTTP(S)_PROXY from the shell."""
    session = requests.Session()
    session.trust_env = False
    try:
        for url in ("https://api.ipify.org", "https://ifconfig.me/ip"):
            try:
                response = session.get(url, timeout=timeout)
                if response.status_code != 200:
                    continue
                value = response.text.strip()
                ipaddress.ip_address(value)
                return value
            except Exception:
                continue
    finally:
        session.close()
    return None


def _list_adguard_processes() -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "exe"]):
        try:
            name = proc.info.get("name") or ""
            if "adguard" in name.casefold():
                result.append({
                    "pid": int(proc.info["pid"]),
                    "name": name,
                    "exe": proc.info.get("exe") or "",
                })
        except Exception:
            continue
    return result


def _find_adguard_exe() -> Path | None:
    service_dirs: list[Path] = []
    for proc in _list_adguard_processes():
        name = proc["name"].casefold()
        exe = proc["exe"]
        if not exe or "vpn" not in name or not name.endswith(".exe"):
            continue
        path = Path(exe)
        if any(marker in name for marker in _SERVICE_MARKERS):
            if path.parent.is_dir():
                service_dirs.append(path.parent)
            continue
        if path.is_file():
            return path

    for folder in service_dirs:
        for name in ("AdGuardVpn.exe", "AdguardVpn.exe", "AdGuard VPN.exe"):
            candidate = folder / name
            if candidate.is_file():
                return candidate
        for candidate in folder.glob("*.exe"):
            lowered = candidate.name.casefold()
            if "adguard" in lowered and "vpn" in lowered and not any(m in lowered for m in _SERVICE_MARKERS):
                return candidate

    return next((path for path in ADGUARD_EXE_CANDIDATES if path.is_file()), None)


def _enum_all_windows() -> list[dict[str, Any]]:
    if user32 is None:
        return []
    windows: list[dict[str, Any]] = []
    enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        try:
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            length = user32.GetWindowTextLengthW(hwnd)
            title_buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, title_buf, length + 1)
            class_buf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, class_buf, 256)
            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            windows.append({
                "hwnd": int(hwnd), "pid": int(pid.value), "title": title_buf.value,
                "cls": class_buf.value, "visible": bool(user32.IsWindowVisible(hwnd)),
                "width": rect.right - rect.left, "height": rect.bottom - rect.top,
            })
        except Exception:
            pass
        return True

    user32.EnumWindows(enum_proc(callback), 0)
    return windows


def _find_adguard_window_info() -> dict[str, Any] | None:
    procs = _list_adguard_processes()
    gui_pids = {
        item["pid"] for item in procs
        if not any(marker in item["name"].casefold() for marker in _SERVICE_MARKERS)
    }
    candidates = []
    for window in _enum_all_windows():
        by_pid = window["pid"] in gui_pids
        by_title = "adguard" in window["title"].casefold() and "vpn" in window["title"].casefold()
        if not (by_pid or by_title):
            continue
        score = (50 if by_title else 0) + (30 if by_pid else 0) + (40 if window["visible"] else 0)
        if window["width"] >= 250 and window["height"] >= 300:
            score += 60
        elif window["width"] > 0 and window["height"] > 0:
            score += 10
        if window["cls"].casefold() in ("tooltips_class32", "msctfime ui", "ime"):
            score -= 100
        candidates.append((score, window))
    if not candidates:
        return None
    candidates.sort(key=lambda item: item[0], reverse=True)
    score, window = candidates[0]
    return window if score >= 30 else None


def _force_foreground(hwnd: int) -> None:
    user32.ShowWindow(hwnd, SW_SHOW)
    user32.ShowWindow(hwnd, SW_RESTORE)
    foreground = user32.GetForegroundWindow()
    if foreground and foreground != hwnd:
        current_tid = kernel32.GetCurrentThreadId()
        foreground_tid = user32.GetWindowThreadProcessId(foreground, None)
        if foreground_tid and foreground_tid != current_tid:
            user32.AttachThreadInput(foreground_tid, current_tid, True)
            try:
                user32.SetForegroundWindow(hwnd)
                user32.BringWindowToTop(hwnd)
            finally:
                user32.AttachThreadInput(foreground_tid, current_tid, False)
            return
    user32.SetForegroundWindow(hwnd)
    user32.BringWindowToTop(hwnd)


def _open_and_focus_adguard_window():
    if user32 is None:
        raise RuntimeError("AdGuard UI automation is available only on Windows.")
    from pywinauto import Application

    info = _find_adguard_window_info()
    if info is None:
        exe = _find_adguard_exe()
        if not exe:
            raise RuntimeError("Не найден GUI-файл AdGuardVpn.exe.")
        log.info("[AdGuard UI] Запускаю/поднимаю %s", exe)
        subprocess.Popen([str(exe)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline and info is None:
            time.sleep(0.5)
            info = _find_adguard_window_info()
    if info is None:
        raise RuntimeError(f"Окно AdGuard VPN не найдено. Процессы: {_list_adguard_processes()!r}")

    hwnd = info["hwnd"]
    _force_foreground(hwnd)
    time.sleep(0.6)
    app = Application(backend="uia").connect(handle=hwnd)
    window = app.window(handle=hwnd).wrapper_object()
    try:
        window.set_focus()
    except Exception:
        pass
    time.sleep(0.3)
    return window, hwnd


def _is_clickable_rect(rect, win_rect) -> bool:
    if rect is None:
        return False
    top_limit = win_rect.top + 115
    bottom_limit = win_rect.bottom - 18
    center_y = (rect.top + rect.bottom) // 2
    return (
        rect.width() >= 100 and 20 <= rect.height() <= 120
        and top_limit <= center_y <= bottom_limit
        and rect.left >= win_rect.left + 100
        and rect.right <= win_rect.right + 10
    )


def _extract_location_rows(win) -> tuple[list[dict[str, Any]], str]:
    """Read rows like 'Finland, Helsinki, Ping: 43 ms' and infer the connected row."""
    win_rect = win.rectangle()
    midpoint_x = win_rect.left + int(win_rect.width() * 0.48)
    left_panel_chunks: list[str] = []
    rows_by_label: dict[str, dict[str, Any]] = {}

    for element in win.descendants():
        try:
            text = (element.window_text() or "").strip()
            if not text:
                continue
            rect = element.rectangle()
        except Exception:
            continue

        if rect.width() > 0 and rect.height() > 0 and rect.right <= midpoint_x:
            if not _LIST_ROW_RE.match(text):
                left_panel_chunks.append(text)
        match = _LIST_ROW_RE.match(text)
        if not match:
            continue
        label, ping = match.group(1).strip(), int(match.group(2))
        if ping <= 0:
            continue
        in_view = _is_clickable_rect(rect, win_rect)
        existing = rows_by_label.get(label)
        if existing is None or (in_view and not existing["in_view"]):
            rows_by_label[label] = {
                "label": label, "ping": ping, "rect": rect, "in_view": in_view,
                "element": element, "is_connected": False,
            }

    left_panel_text = " | ".join(left_panel_chunks).casefold()
    rows = list(rows_by_label.values())
    for row in rows:
        parts = [part.strip().casefold() for part in row["label"].split(",") if len(part.strip()) >= 3]
        row["is_connected"] = bool(parts) and all(part in left_panel_text for part in parts)
    rows.sort(key=lambda item: (item["ping"], item["label"].casefold()))
    return rows, left_panel_text


def _get_live_rect(win, target: dict[str, Any]):
    try:
        rect = target["element"].rectangle()
        if rect is not None:
            return rect
    except Exception:
        pass
    rows, _ = _extract_location_rows(win)
    for row in rows:
        if row["label"] == target["label"]:
            target["element"] = row["element"]
            return row["rect"]
    return None


def _scroll_target_into_view(win, target: dict[str, Any]):
    from pywinauto import mouse

    win_rect = win.rectangle()
    rect = _get_live_rect(win, target)
    if _is_clickable_rect(rect, win_rect):
        return rect

    try:
        target["element"].iface_scroll_item.ScrollIntoView()
        time.sleep(0.35)
        rect = _get_live_rect(win, target)
        if _is_clickable_rect(rect, win_rect):
            return rect
    except Exception:
        pass

    list_x = win_rect.left + int(win_rect.width() * 0.72)
    list_y = win_rect.top + int(win_rect.height() * 0.55)
    user32.SetCursorPos(list_x, list_y)
    time.sleep(0.12)
    rect = _get_live_rect(win, target)
    if rect is not None and rect.width() >= 100 and rect.height() >= 20:
        center_target_y = win_rect.top + int(win_rect.height() * 0.55)
        stagnant = 0
        previous_top = rect.top
        for _ in range(60):
            if _is_clickable_rect(rect, win_rect):
                return rect
            delta = ((rect.top + rect.bottom) // 2) - center_target_y
            step = 8 if abs(delta) > 500 else (4 if abs(delta) > 180 else 2)
            mouse.scroll(coords=(list_x, list_y), wheel_dist=(-step if delta > 0 else step))
            time.sleep(0.12)
            rect = _get_live_rect(win, target)
            if rect is None:
                break
            if rect.top == previous_top:
                stagnant += 1
                if stagnant >= 4:
                    break
            else:
                stagnant = 0
                previous_top = rect.top
        if _is_clickable_rect(rect, win_rect):
            return rect

    for _ in range(15):
        mouse.scroll(coords=(list_x, list_y), wheel_dist=10)
        time.sleep(0.05)
    time.sleep(0.2)
    for _ in range(70):
        rect = _get_live_rect(win, target)
        if _is_clickable_rect(rect, win_rect):
            return rect
        mouse.scroll(coords=(list_x, list_y), wheel_dist=-4)
        time.sleep(0.12)
    return _get_live_rect(win, target)


def _click_location_row(win, target: dict[str, Any]) -> bool:
    from pywinauto import mouse

    win_rect = win.rectangle()
    rect = _scroll_target_into_view(win, target)
    if not _is_clickable_rect(rect, win_rect):
        log.warning("[AdGuard UI] Не удалось докрутить '%s' в видимую область; пропускаю.",
                    target["label"])
        return False
    x = rect.left + max(30, int(rect.width() * 0.30))
    y = (rect.top + rect.bottom) // 2
    user32.SetCursorPos(x, y)
    time.sleep(0.15)
    mouse.click(coords=(x, y))
    log.info("[AdGuard UI] Выбрана строка '%s' (%s мс).", target["label"], target["ping"])
    return True


def _current_connected_label(win) -> str:
    rows, _ = _extract_location_rows(win)
    return next((row["label"] for row in rows if row["is_connected"]), "")


def rotate_adguard_windows_vpn(
        reason: str = "scheduled rotation", max_ping_ms: int = MAX_PING_MS,
) -> str | None:
    """Choose the lowest-ping unused AdGuard location <= max_ping_ms and verify its live route.

    A switch succeeds only when the UI identifies the requested connected location and
    the public exit IP is stable across consecutive checks. When the old IP is unavailable
    (for example, AdGuard's kill switch blocks traffic during a disconnect), a stable new
    IP plus the connected-location label is still required.
    """
    with _rotate_lock:
        if user32 is None:
            log.error("[AdGuard UI] Переключение поддерживается только в Windows.")
            return None

        old_ip = get_public_ip(timeout=5.0)
        state = _load_state()
        used_set = {str(value) for value in state.get("used", [])}
        last_label = str(state.get("last", ""))
        cycle = int(state.get("cycle", 1))

        hwnd = None
        try:
            win, hwnd = _open_and_focus_adguard_window()
        except Exception as exc:
            log.warning("[AdGuard UI] Не удалось открыть окно AdGuard VPN: %s", exc)
            return None

        try:
            rows, _ = _extract_location_rows(win)
            current_connected = next((row["label"] for row in rows if row["is_connected"]), "")
            if current_connected:
                used_set.add(current_connected)

            allowed = [
                row for row in rows
                if not any(bad in row["label"].casefold() for bad in ADGUARD_EXCLUDE_KEYWORDS)
            ]
            pool = [row for row in allowed if row["ping"] <= int(max_ping_ms)]
            if not pool:
                fastest = allowed[0]["ping"] if allowed else None
                log.error(
                    "[AdGuard UI] Нет разрешённых серверов с пингом <= %s мс (минимум=%s); "
                    "не переключаюсь на более медленный сервер.",
                    max_ping_ms, fastest,
                )
                return None

            candidates = [
                row for row in pool
                if row["label"] not in used_set and not row["is_connected"]
            ]
            if not candidates:
                cycle += 1
                used_set.clear()
                if current_connected:
                    used_set.add(current_connected)
                elif last_label:
                    used_set.add(last_label)
                candidates = [
                    row for row in pool
                    if row["label"] not in used_set and not row["is_connected"]
                ] or [row for row in pool if not row["is_connected"]]
                log.info("[AdGuard UI] Круг серверов завершён; начинаю цикл #%s с минимального пинга.", cycle)

            for attempt, target in enumerate(candidates[:MAX_SWITCH_CANDIDATES_PER_CALL], start=1):
                log.warning(
                    "[AdGuard UI] Цикл #%s: пробую '%s' (%s мс), попытка %s/%s; причина=%s",
                    cycle, target["label"], target["ping"], attempt,
                    min(len(candidates), MAX_SWITCH_CANDIDATES_PER_CALL), reason,
                )
                clicked = _click_location_row(win, target)
                used_set.add(target["label"])
                state.update({"cycle": cycle, "used": sorted(used_set), "last": target["label"]})
                _save_state(state)
                if not clicked:
                    continue

                deadline = time.monotonic() + CONNECTION_VERIFY_TIMEOUT_SECONDS
                last_candidate_ip = ""
                stable_count = 0
                while time.monotonic() < deadline:
                    time.sleep(CONNECTION_VERIFY_POLL_SECONDS)
                    ip_now = get_public_ip(timeout=4.0)
                    connected_label = _current_connected_label(win)
                    label_matches = connected_label.casefold() == target["label"].casefold()
                    ip_changed = bool(ip_now) and (old_ip is None or ip_now != old_ip)

                    if ip_changed and label_matches:
                        if ip_now == last_candidate_ip:
                            stable_count += 1
                        else:
                            last_candidate_ip = str(ip_now)
                            stable_count = 1
                        if stable_count >= STABLE_IP_CONFIRMATIONS:
                            log.warning(
                                "[AdGuard UI] ✅ IP подтверждён: %s -> %s; сервер=%s; ping=%s мс",
                                old_ip or "(до переключения недоступен)", ip_now,
                                target["label"], target["ping"],
                            )
                            return target["label"]
                    else:
                        last_candidate_ip = ""
                        stable_count = 0

                log.warning(
                    "[AdGuard UI] Сервер '%s' не подтвердился за %.0fс "
                    "(old_ip=%r, current_ui=%r); перехожу к следующему.",
                    target["label"], CONNECTION_VERIFY_TIMEOUT_SECONDS, old_ip,
                    _current_connected_label(win),
                )
            return None
        except Exception as exc:
            log.exception("[AdGuard UI] Ошибка переключения локации: %s", exc)
            return None
        finally:
            if hwnd:
                try:
                    user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                except Exception:
                    pass


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
    print("Текущий IP:", get_public_ip())
    print("Сохранённое состояние:", _load_state())
    print("Ручной тест:", rotate_adguard_windows_vpn("ручной тест"))
