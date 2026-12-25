from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import chess
import chess.engine
import cv2
import numpy as np
import win32api
import win32con
import win32gui
import win32process
from PIL import Image, ImageDraw, ImageFont, ImageGrab

APP_NAME = "Roblox Chess Pilot"
ROOT = Path(__file__).resolve().parent
SETTINGS_FILE = ROOT / "settings.json"
ARROW_COLOR = (245, 166, 35, 220)


def find_stockfish() -> Path:
    """Look for stockfish.exe in common places: next to the app, in engine/, or on PATH."""
    candidates = [
        ROOT / "engine" / "stockfish.exe",
        ROOT / "stockfish.exe",
        ROOT.parent / "stockfish" / "stockfish-windows-x86-64-universal.exe",
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    for folder in [ROOT, ROOT / "engine", ROOT.parent]:
        if folder.is_dir():
            for found in sorted(folder.glob("stockfish*.exe")):
                return found
    import shutil
    on_path = shutil.which("stockfish")
    if on_path:
        return Path(on_path)
    return ROOT / "engine" / "stockfish.exe"


DEFAULT_ENGINE = find_stockfish()


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def as_tuple(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.right, self.bottom


class BoardSelector:
    def __init__(self, parent=None) -> None:
        self.parent = parent
        self.rect: Rect | None = None

    def select(self) -> Rect | None:
        import tkinter as tk

        overlay = tk.Toplevel(self.parent) if self.parent else tk.Tk()
        overlay.overrideredirect(True)
        overlay.attributes("-topmost", True)
        overlay.attributes("-alpha", 0.45)
        overlay.configure(bg="black")
        width = overlay.winfo_screenwidth()
        height = overlay.winfo_screenheight()
        overlay.geometry(f"{width}x{height}+0+0")
        canvas = tk.Canvas(overlay, bg="black", highlightthickness=0, cursor="crosshair")
        canvas.pack(fill="both", expand=True)
        canvas.create_text(width // 2, 40, text="Drag around the chessboard only  |  Esc to cancel",
                           fill="white", font=("Segoe UI", 20, "bold"))
        state: dict[str, object] = {"start": None, "rect": None, "shape": None}

        def on_press(event) -> None:
            state["start"] = (event.x, event.y)
            state["rect"] = None

        def on_move(event) -> None:
            if not state["start"]:
                return
            x0, y0 = state["start"]
            if state["shape"]:
                canvas.delete(state["shape"])
            state["shape"] = canvas.create_rectangle(x0, y0, event.x, event.y, outline="#41d499", width=3)

        def on_release(event) -> None:
            if not state["start"]:
                return
            x0, y0 = state["start"]
            x1, y1 = event.x, event.y
            if abs(x1 - x0) >= 2 and abs(y1 - y0) >= 2:
                state["rect"] = Rect(
                    min(x0, x1) + overlay.winfo_rootx(), min(y0, y1) + overlay.winfo_rooty(),
                    max(x0, x1) + overlay.winfo_rootx(), max(y0, y1) + overlay.winfo_rooty(),
                )
            overlay.destroy()

        def on_escape(_event) -> None:
            overlay.destroy()

        canvas.bind("<ButtonPress-1>", on_press)
        canvas.bind("<B1-Motion>", on_move)
        canvas.bind("<ButtonRelease-1>", on_release)
        overlay.bind("<Escape>", on_escape)
        overlay.focus_force()
        canvas.focus_set()
        overlay.wait_window()
        self.rect = state["rect"]  # type: ignore[assignment]
        return self.rect


def is_roblox_window(hwnd: int) -> bool:
    try:
        if not win32gui.IsWindowVisible(hwnd):
            return False
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            name = win32process.GetModuleFileNameEx(process, 0)
            return Path(name).name.lower() == "robloxplayerbeta.exe"
        finally:
            win32api.CloseHandle(process)
    except Exception:
        return False


def find_roblox() -> int | None:
    windows: list[int] = []
    win32gui.EnumWindows(lambda hwnd, _: windows.append(hwnd) if is_roblox_window(hwnd) else None, None)
    return windows[0] if windows else None


def focus_roblox() -> int:
    """Bring the Roblox window to the foreground so clicks land in the game."""
    hwnd = find_roblox()
    if hwnd is None:
        raise RuntimeError("Roblox window was not found. Open RoChess first.")
    for _ in range(4):
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
        win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
        current = win32api.GetCurrentThreadId()
        foreground = win32gui.GetForegroundWindow()
        other = win32process.GetWindowThreadProcessId(foreground)[0] if foreground else 0
        attached = False
        if other and other != current:
            try:
                attached = bool(win32process.AttachThreadInput(current, other, True))
            except Exception:
                attached = False
        try:
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        finally:
            if attached:
                try:
                    win32process.AttachThreadInput(current, other, False)
                except Exception:
                    pass
        time.sleep(0.2)
        if win32gui.GetForegroundWindow() == hwnd:
            return hwnd
    raise RuntimeError("Couldn't bring Roblox to the front. Click the Roblox window, then try again.")


def capture_board(rect: Rect) -> np.ndarray:
    image = ImageGrab.grab(rect.as_tuple(), all_screens=True)
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


def screen_row_col(square: int, flipped: bool) -> tuple[int, int]:
    row, col = 7 - chess.square_rank(square), chess.square_file(square)
    return (7 - row, 7 - col) if flipped else (row, col)


def square_center(rect: Rect, square: int, flipped: bool) -> tuple[int, int]:
    row, col = screen_row_col(square, flipped)
    return (rect.left + int((col + 0.5) * rect.width / 8),
            rect.top + int((row + 0.5) * rect.height / 8))


def board_changed(first: np.ndarray, second: np.ndarray) -> bool:
    if first.shape != second.shape:
        return True
    small_first = cv2.resize(first, (256, 256), interpolation=cv2.INTER_AREA)
    small_second = cv2.resize(second, (256, 256), interpolation=cv2.INTER_AREA)
    return float(np.mean(cv2.absdiff(small_first, small_second))) > 0.8


def tile_difference(first: np.ndarray, second: np.ndarray, square: int, flipped: bool) -> float:
    row, col = screen_row_col(square, flipped)
    a = PieceClassifier.tile(first, row, col)
    b = PieceClassifier.tile(second, row, col)
    return float(np.mean(cv2.absdiff(a, b)))


def screen_index_to_square(index: int, flipped: bool) -> int:
    row, col = divmod(index, 8)
    return chess.square(7 - col, row) if flipped else chess.square(col, 7 - row)


def checker_contrast(image: np.ndarray) -> float:
    """Return how strongly the 8x8 cells alternate light/dark."""
    brightness = []
    for row in range(8):
        for col in range(8):
            tile = PieceClassifier.tile(image, row, col)
            border = np.concatenate((tile[2:8, :].reshape(-1, 3), tile[-8:-2, :].reshape(-1, 3),
                                     tile[:, 2:8].reshape(-1, 3), tile[:, -8:-2].reshape(-1, 3)))
            brightness.append(float(np.median(border)))
    even = [b for i, b in enumerate(brightness) if (i // 8 + i % 8) % 2 == 0]
    odd = [b for i, b in enumerate(brightness) if (i // 8 + i % 8) % 2 == 1]
    return abs(float(np.mean(even)) - float(np.mean(odd)))


def snap_board_rect(rect: Rect) -> Rect:
    screen = ImageGrab.grab(all_screens=True)
    image = cv2.cvtColor(np.asarray(screen), cv2.COLOR_RGB2BGR)
    full_h, full_w = image.shape[:2]
    margin_x, margin_y = int(rect.width * 0.15), int(rect.height * 0.15)
    left, top = max(0, rect.left - margin_x), max(0, rect.top - margin_y)
    right, bottom = min(full_w, rect.right + margin_x), min(full_h, rect.bottom + margin_y)
    crop = image[top:bottom, left:right]
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    mask = ((hsv[:, :, 1] > 35) & (hsv[:, :, 2] > 80)).astype(np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((21, 21), np.uint8))
    count, _, stats, _ = cv2.connectedComponentsWithStats(mask)
    center_x = (rect.left + rect.right) / 2 - left
    center_y = (rect.top + rect.bottom) / 2 - top
    candidates = []
    for i in range(1, count):
        x, y, w, h, _area = stats[i]
        if w < 160 or h < 160 or not (0.85 <= w / h <= 1.18):
            continue
        if not (x <= center_x <= x + w and y <= center_y <= y + h):
            continue
        candidates.append(Rect(left + int(x), top + int(y), left + int(x + w), top + int(y + h)))
    candidates.sort(key=lambda r: r.width * r.height, reverse=True)
    for candidate in candidates:
        if abs(candidate.width - candidate.height) > 0.02 * max(candidate.width, candidate.height):
            continue
        try:
            if checker_contrast(capture_board(candidate)) > 12:
                return candidate
        except Exception:
            continue
    side = min(rect.width, rect.height)
    cx, cy = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    return Rect(cx - side // 2, cy - side // 2, cx - side // 2 + side, cy - side // 2 + side)


class PieceClassifier:
    MIN_PIECE_AREA = 300
    MIN_SCORE = 0.72
    COLOR_TOLERANCE = 55.0

    def __init__(self, flipped: bool = False) -> None:
        self.flipped = flipped
        self.templates: dict[str, list[tuple[np.ndarray, float]]] = {}

    @staticmethod
    def tile(image: np.ndarray, row: int, col: int) -> np.ndarray:
        h, w = image.shape[:2]
        x1, y1 = round(col * w / 8), round(row * h / 8)
        x2, y2 = round((col + 1) * w / 8), round((row + 1) * h / 8)
        return cv2.resize(image[y1:y2, x1:x2], (80, 80), interpolation=cv2.INTER_AREA)

    @staticmethod
    def silhouette(tile: np.ndarray) -> tuple[np.ndarray, float]:
        """Return the filled piece silhouette and its brightness in 0..255 (dark pieces below 128)."""
        dark = (tile.max(axis=2) < 110).astype(np.uint8)
        dark[:5, :] = 0
        dark[-5:, :] = 0
        dark[:, :5] = 0
        dark[:, -5:] = 0
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
        closed = cv2.morphologyEx(dark, cv2.MORPH_CLOSE, kernel, iterations=2)
        padded = np.zeros((90, 90), np.uint8)
        padded[5:-5, 5:-5] = closed
        flooded = padded.copy()
        mask = np.zeros((92, 92), np.uint8)
        cv2.floodFill(flooded, mask, (0, 0), 1)
        holes = flooded[5:-5, 5:-5] == 0
        filled = (closed > 0) | holes
        brightness = 0.0
        if filled.sum() > 0:
            luminance = cv2.cvtColor(tile, cv2.COLOR_BGR2GRAY)
            brightness = float(np.percentile(luminance[filled], 85))
        return filled, brightness

    def square_at(self, row: int, col: int) -> int:
        if self.flipped:
            return chess.square(7 - col, row)
        return chess.square(col, 7 - row)

    CLUSTER_IOU = 0.9

    def learn(self, image: np.ndarray, start_board: chess.Board) -> int:
        """Build templates from the image alone, so pieces that already moved off their home squares are handled."""
        tiles: list[tuple[int, np.ndarray, float]] = []
        for row in range(8):
            for col in range(8):
                mask, brightness = self.silhouette(self.tile(image, row, col))
                if mask.sum() >= self.MIN_PIECE_AREA:
                    tiles.append((self.square_at(row, col), mask, brightness))
        clusters: list[dict] = []
        for square, mask, brightness in tiles:
            for cluster in clusters:
                if abs(cluster["brightness"] - brightness) > self.COLOR_TOLERANCE:
                    continue
                intersection = np.logical_and(mask, cluster["mask"]).sum()
                union = np.logical_or(mask, cluster["mask"]).sum()
                if float(intersection) / max(1, int(union)) >= self.CLUSTER_IOU:
                    cluster["members"].append(square)
                    break
            else:
                clusters.append({"mask": mask, "brightness": brightness, "members": [square]})
        self.templates.clear()
        votes: dict[str, list[dict]] = {}
        for cluster in clusters:
            counts: dict[str, int] = {}
            for square in cluster["members"]:
                piece = start_board.piece_at(square)
                if piece:
                    counts[piece.symbol()] = counts.get(piece.symbol(), 0) + 1
            if not counts:
                continue
            label = max(counts, key=lambda key: counts[key])
            votes.setdefault(label, []).append(cluster)
        unlabeled: list[dict] = []
        for label, candidates in votes.items():
            winner = max(candidates, key=lambda cluster: len(cluster["members"]))
            self.templates.setdefault(label, []).append((winner["mask"], winner["brightness"]))
            unlabeled.extend(cluster for cluster in candidates if cluster is not winner)
        occupied = {square for square, _, _ in tiles}
        for cluster in unlabeled:
            missing = {start_board.piece_at(square).symbol() for square in chess.SQUARES
                       if start_board.piece_at(square) and square not in occupied
                       and start_board.piece_at(square).symbol() not in self.templates}
            if len(missing) == 1:
                self.templates.setdefault(missing.pop(), []).append((cluster["mask"], cluster["brightness"]))
        return len(self.templates)

    def classify(self, image: np.ndarray, row: int, col: int) -> str | None:
        mask, brightness = self.silhouette(self.tile(image, row, col))
        if mask.sum() < self.MIN_PIECE_AREA:
            return None
        best, best_score = None, -1.0
        for symbol, templates in self.templates.items():
            for template, template_brightness in templates:
                if abs(brightness - template_brightness) > self.COLOR_TOLERANCE:
                    continue
                intersection = np.logical_and(mask, template).sum()
                union = np.logical_or(mask, template).sum()
                score = float(intersection) / max(1, int(union))
                if score > best_score:
                    best, best_score = symbol, score
        if best_score >= self.MIN_SCORE:
            return best
        return "?"

    def read(self, image: np.ndarray) -> dict[int, str | None]:
        return {self.square_at(row, col): self.classify(image, row, col)
                for row in range(8) for col in range(8)}


def state_mismatches(board: chess.Board, observed: dict[int, str | None]) -> int:
    """Squares whose piece differs from the observation; unreadable squares ('?') are ignored."""
    count = 0
    for square, seen in observed.items():
        if seen == "?":
            continue
        piece = board.piece_at(square)
        if (piece.symbol() if piece else None) != seen:
            count += 1
    return count


def position_matches(board: chess.Board, observed: dict[int, str | None]) -> bool:
    return state_mismatches(board, observed) == 0


def identify_line(board: chess.Board, observed: dict[int, str | None], max_plies: int = 3,
                  tolerance: int = 0) -> list[chess.Move] | None:
    """Return the moves from board to the observed position (up to max_plies), or None if unclear."""
    if state_mismatches(board, observed) <= tolerance:
        return []
    frontier: list[tuple[chess.Board, list[chess.Move]]] = [(board, [])]
    visited = {(board.board_fen(), board.turn)}
    for _ in range(max_plies):
        next_frontier: list[tuple[chess.Board, list[chess.Move]]] = []
        for state, line in frontier:
            base = state_mismatches(state, observed)
            for move in state.legal_moves:
                after = state.copy(stack=False)
                after.push(move)
                score = state_mismatches(after, observed)
                if score <= tolerance:
                    return line + [move]
                if score < base:
                    key = (after.board_fen(), after.turn)
                    if key not in visited:
                        visited.add(key)
                        next_frontier.append((after, line + [move]))
        frontier = next_frontier
        if not frontier:
            break
    return None


def identify_line_relaxed(board: chess.Board, observed: dict[int, str | None], max_plies: int = 2) -> list[chess.Move] | None:
    """Like identify_line, but tolerates one misread square. Only returns when every plausible line agrees."""
    solutions: dict[tuple[str, bool], list[chess.Move]] = {}

    def collect(state: chess.Board, line: list[chess.Move], depth: int, visited: set) -> None:
        if len(solutions) > 6:
            return
        if state_mismatches(state, observed) <= 1:
            solutions[(state.board_fen(), state.turn)] = line
            return
        if depth == 0:
            return
        base = state_mismatches(state, observed)
        for move in state.legal_moves:
            after = state.copy(stack=False)
            after.push(move)
            score = state_mismatches(after, observed)
            key = (after.board_fen(), after.turn)
            if score < base and key not in visited:
                visited.add(key)
                collect(after, line + [move], depth - 1, visited)

    collect(board, [], max_plies, {(board.board_fen(), board.turn)})
    if len(solutions) != 1:
        return None
    return next(iter(solutions.values()))


def identify_move(board: chess.Board, observed: dict[int, str | None]) -> chess.Move | None:
    line = identify_line(board, observed, 1)
    return line[0] if line else None


def reconstruct_position(observed: dict[int, str | None], max_plies: int = 24, beam: int = 64,
                         timeout: float = 5.0) -> chess.Board | None:
    """Find the shortest legal line from the starting position that matches the observed board."""
    start = chess.Board()
    if state_mismatches(start, observed) == 0:
        return start
    deadline = time.monotonic() + timeout
    frontier = [start]
    visited = {(start.board_fen(), start.turn)}
    for _ in range(max_plies):
        if time.monotonic() > deadline or not frontier:
            break
        next_states: list[tuple[int, chess.Board]] = []
        for state in frontier:
            base = state_mismatches(state, observed)
            for move in state.legal_moves:
                candidate = state.copy(stack=False)
                candidate.push(move)
                score = state_mismatches(candidate, observed)
                if score == 0:
                    return candidate
                if score < base:
                    key = (candidate.board_fen(), candidate.turn)
                    if key not in visited:
                        visited.add(key)
                        next_states.append((score, candidate))
        next_states.sort(key=lambda item: item[0])
        frontier = [state for _, state in next_states[:beam]]
    return None


def arrow_points(rect: Rect, from_square: int, to_square: int, flipped: bool) -> list[tuple[float, float]]:
    """Screen points for the arrow path, bent into an L for knights."""
    w, h = rect.width, rect.height

    def center(square: int) -> tuple[float, float]:
        row, col = screen_row_col(square, flipped)
        return ((col + 0.5) * w / 8, (row + 0.5) * h / 8)

    src, dst = center(from_square), center(to_square)
    sr, sc = screen_row_col(from_square, flipped)
    tr, tc = screen_row_col(to_square, flipped)
    dr, dc = tr - sr, tc - sc
    if sorted((abs(dr), abs(dc))) == [1, 2]:
        bend = (src[0], dst[1]) if abs(dr) == 2 else (dst[0], src[1])
        return [src, bend, dst]
    return [src, dst]


def render_arrow(rect: Rect, from_square: int, to_square: int, flipped: bool,
                 color: tuple[int, int, int, int] = ARROW_COLOR) -> Image.Image:
    w, h = rect.width, rect.height
    scale = 3
    cell = min(w, h) / 8 * scale
    img = Image.new("RGBA", (w * scale, h * scale), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    path = [(x * scale, y * scale) for x, y in arrow_points(rect, from_square, to_square, flipped)]
    shaft = cell * 0.21
    head_length = cell * 0.48
    head_width = cell * 0.50
    tip = path[-1]
    prev = path[-2]
    dx, dy = tip[0] - prev[0], tip[1] - prev[1]
    length = max(1.0, (dx * dx + dy * dy) ** 0.5)
    ux, uy = dx / length, dy / length
    base = (tip[0] - ux * head_length, tip[1] - uy * head_length)
    points = path[:-1] + [base]
    for a, b in zip(points, points[1:]):
        draw.line([a, b], fill=color, width=round(shaft))
    for x, y in points:
        r = shaft / 2
        draw.ellipse([x - r, y - r, x + r, y + r], fill=color)
    px, py = -uy, ux
    left = (base[0] + px * head_width / 2, base[1] + py * head_width / 2)
    right = (base[0] - px * head_width / 2, base[1] - py * head_width / 2)
    draw.polygon([tip, left, right], fill=color)
    return img.resize((w, h), Image.Resampling.LANCZOS)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]


class ArrowOverlay:
    """A click-through, screen-capture-excluded layered window that draws the suggestion arrow."""
    WDA_EXCLUDEFROMCAPTURE = 0x11
    ULW_ALPHA = 2
    AC_SRC_OVER = 0
    AC_SRC_ALPHA = 1
    _class_atom: int | None = None
    _gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    _user = ctypes.WinDLL("user32", use_last_error=True)
    _gdi.CreateCompatibleDC.argtypes = [wintypes.HDC]
    _gdi.CreateCompatibleDC.restype = wintypes.HDC
    _gdi.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
                                      ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
    _gdi.CreateDIBSection.restype = wintypes.HBITMAP
    _gdi.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
    _gdi.SelectObject.restype = wintypes.HGDIOBJ
    _gdi.DeleteObject.argtypes = [wintypes.HGDIOBJ]
    _gdi.DeleteDC.argtypes = [wintypes.HDC]
    _user.UpdateLayeredWindow.argtypes = [
        wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
        wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.DWORD, ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
    ]
    _user.UpdateLayeredWindow.restype = wintypes.BOOL
    _user.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
    _user.SetWindowDisplayAffinity.restype = wintypes.BOOL
    _user.GetWindowDisplayAffinity.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user.GetWindowDisplayAffinity.restype = wintypes.BOOL

    def __init__(self) -> None:
        self.hwnd: int | None = None
        self.memdc = None
        self.bitmap = None
        self.bits = None
        self.bits_ptr = None
        self.size: tuple[int, int] | None = None
        self.capture_excluded = False

    @classmethod
    def _ensure_class(cls) -> int:
        if cls._class_atom:
            return cls._class_atom
        wc = win32gui.WNDCLASS()
        wc.hInstance = win32api.GetModuleHandle(None)
        wc.lpszClassName = "ChessPilotArrowOverlay"
        wc.lpfnWndProc = lambda hwnd, msg, wp, lp: win32gui.DefWindowProc(hwnd, msg, wp, lp)
        cls._class_atom = win32gui.RegisterClass(wc)
        return cls._class_atom

    def _create(self) -> None:
        atom = self._ensure_class()
        ex_style = (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_NOACTIVATE |
                    win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_TOPMOST)
        self.hwnd = win32gui.CreateWindowEx(
            ex_style, atom, "ChessPilotArrow", win32con.WS_POPUP, 0, 0, 1, 1,
            None, None, win32api.GetModuleHandle(None), None,
        )
        try:
            if self._user.SetWindowDisplayAffinity(self.hwnd, self.WDA_EXCLUDEFROMCAPTURE):
                self.capture_excluded = True
            else:
                self.capture_excluded = False
        except Exception:
            self.capture_excluded = False

    def _ensure_bitmap(self, width: int, height: int) -> None:
        if self.size == (width, height):
            return
        self._release_bitmap()
        self.memdc = self._gdi.CreateCompatibleDC(None)
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0
        bmi.bmiHeader.biSizeImage = width * height * 4
        self.bits_ptr = ctypes.c_void_p()
        self.bitmap = self._gdi.CreateDIBSection(None, ctypes.byref(bmi), 0, ctypes.byref(self.bits_ptr), None, 0)
        self._gdi.SelectObject(self.memdc, self.bitmap)
        self.size = (width, height)

    def _release_bitmap(self) -> None:
        if self.memdc:
            self._gdi.DeleteDC(self.memdc)
            self.memdc = None
        if self.bitmap:
            self._gdi.DeleteObject(self.bitmap)
            self.bitmap = None
        self.bits_ptr = None
        self.size = None

    def show(self, rect: Rect, image: Image.Image) -> None:
        if self.hwnd is None:
            self._create()
        width, height = image.size
        self._ensure_bitmap(width, height)
        rgba = np.asarray(image.convert("RGBA"), dtype=np.float32)
        alpha = rgba[:, :, 3] / 255.0
        bgra = np.empty((height, width, 4), dtype=np.uint8)
        bgra[:, :, 0] = (rgba[:, :, 2] * alpha).round().astype(np.uint8)
        bgra[:, :, 1] = (rgba[:, :, 1] * alpha).round().astype(np.uint8)
        bgra[:, :, 2] = (rgba[:, :, 0] * alpha).round().astype(np.uint8)
        bgra[:, :, 3] = rgba[:, :, 3].astype(np.uint8)
        data = bgra.tobytes()
        ctypes.memmove(self.bits_ptr, data, len(data))
        blend = _BLENDFUNCTION(self.AC_SRC_OVER, 0, 255, self.AC_SRC_ALPHA)
        self._user.UpdateLayeredWindow(
            self.hwnd, None, ctypes.byref(wintypes.POINT(rect.left, rect.top)),
            ctypes.byref(wintypes.SIZE(width, height)), self.memdc, ctypes.byref(wintypes.POINT(0, 0)),
            0, ctypes.byref(blend), self.ULW_ALPHA,
        )
        win32gui.ShowWindow(self.hwnd, win32con.SW_SHOWNOACTIVATE)

    def hide(self) -> None:
        if self.hwnd:
            win32gui.ShowWindow(self.hwnd, win32con.SW_HIDE)

    def destroy(self) -> None:
        if self.hwnd:
            win32gui.DestroyWindow(self.hwnd)
            self.hwnd = None
        self._release_bitmap()


class Engine:
    def __init__(self, path: Path, skill: int, depth: int) -> None:
        self.engine = chess.engine.SimpleEngine.popen_uci(str(path))
        self.engine.configure({"Skill Level": skill, "Threads": 1})
        self.depth = depth

    def best_move(self, board: chess.Board) -> chess.Move:
        result = self.engine.play(board, chess.engine.Limit(depth=self.depth))
        if result.move is None:
            raise RuntimeError("Stockfish did not return a move.")
        return result.move

    def close(self) -> None:
        try:
            self.engine.quit()
        except Exception:
            pass


class ChessPilot:
    def __init__(self) -> None:
        self.settings = self.load_settings()
        self.running = False
        self.stop_event = threading.Event()
        self.worker: threading.Thread | None = None
        self.status = "Ready"
        self.last_move = "—"
        self.listener: Callable[[str, str], None] | None = None
        self.lock = threading.Lock()

    def load_settings(self) -> dict:
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except (OSError, ValueError):
            pass
        return {}

    def save_settings(self) -> None:
        SETTINGS_FILE.write_text(json.dumps(self.settings, indent=2), encoding="utf-8")

    def log(self, status: str, move: str | None = None) -> None:
        with self.lock:
            self.status = status
            if move is not None:
                self.last_move = move
        if self.listener:
            self.listener(status, self.last_move)

    def start(self, color: str, rect: Rect, engine_path: Path, skill: int, depth: int,
              auto_play: bool = False) -> None:
        if self.running:
            return
        self.stop_event.clear()
        self.running = True
        self.worker = threading.Thread(target=self.play, args=(color, rect, engine_path, skill, depth, auto_play),
                                       daemon=True)
        self.worker.start()

    def click_square(self, rect: Rect, square: int, flipped: bool) -> None:
        x, y = square_center(rect, square, flipped)
        win32api.SetCursorPos((x, y))
        time.sleep(0.12)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
        time.sleep(0.06)
        win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
        time.sleep(0.12)

    def auto_play_move(self, rect: Rect, classifier: PieceClassifier, board: chess.Board,
                       move: chess.Move, flipped: bool) -> bool:
        """Click the piece, confirm it was picked up, click the target square, confirm the move landed."""
        expected = board.copy(stack=False)
        expected.push(move)
        source = chess.square_name(move.from_square)
        target = chess.square_name(move.to_square)
        for attempt in range(3):
            if self.stop_event.is_set():
                return False
            focus_roblox()
            before = capture_board(rect)
            self.log(f"Auto-play: clicking {source}…")
            self.click_square(rect, move.from_square, flipped)
            selected = before
            deadline = time.monotonic() + 1.2
            while time.monotonic() < deadline and not self.stop_event.is_set():
                time.sleep(0.1)
                candidate = capture_board(rect)
                if board_changed(before, candidate):
                    selected = candidate
                    break
            if not board_changed(before, selected):
                self.log(f"Couldn't confirm the piece on {source} was selected. Retrying…")
                time.sleep(0.3)
                continue
            self.log(f"{source} selected — clicking {target}…")
            time.sleep(0.15)
            self.click_square(rect, move.to_square, flipped)
            deadline = time.monotonic() + 2.5
            while time.monotonic() < deadline and not self.stop_event.is_set():
                current = capture_board(rect)
                observed = classifier.read(current)
                if position_matches(expected, observed):
                    return True
                time.sleep(0.12)
            if self.stop_event.is_set():
                return False
            self.log("Move didn't register. Clearing the selection and retrying…")
            self.click_square(rect, move.from_square, flipped)
            time.sleep(0.3)
        return False

    def wait_for_board(self, rect: Rect, classifier: PieceClassifier, board: chess.Board,
                       arrow: Image.Image | None = None) -> tuple[chess.Board, list[str]] | None:
        """Wait until the screen shows a different legal position; return it and the moves (SAN) that got there."""
        stuck_since = time.monotonic()
        overlay = ArrowOverlay() if arrow is not None else None
        showing = False
        try:
            if overlay is not None and arrow is not None:
                overlay.show(rect, arrow)
                showing = True
            while not self.stop_event.is_set():
                observed = classifier.read(capture_board(rect))
                mismatch = state_mismatches(board, observed)
                if mismatch > 0:
                    if overlay is not None and showing:
                        overlay.hide()
                        showing = False
                    line = identify_line(board, observed, 3)
                    if line is None:
                        line = identify_line_relaxed(board, observed, 2)
                    if line:
                        time.sleep(0.25)
                        recheck = identify_line(board, classifier.read(capture_board(rect)), 3)
                        if recheck is None:
                            recheck = identify_line_relaxed(board, classifier.read(capture_board(rect)), 2)
                        if recheck is not None and [m.uci() for m in recheck] == [m.uci() for m in line]:
                            updated = board.copy(stack=False)
                            texts = []
                            for played in line:
                                texts.append(updated.san(played))
                                updated.push(played)
                            return updated, texts
                    elif time.monotonic() - stuck_since > 6:
                        rebuilt = None
                        try:
                            rebuilt = reconstruct_position(observed, max_plies=32, beam=96, timeout=1.5)
                        except Exception:
                            rebuilt = None
                        if rebuilt is not None and (rebuilt.board_fen(), rebuilt.turn) != (board.board_fen(), board.turn):
                            return rebuilt, []
                        stuck_since = time.monotonic()
                elif overlay is not None and not showing and arrow is not None:
                    overlay.show(rect, arrow)
                    showing = True
                time.sleep(0.15)
            return None
        finally:
            if overlay is not None:
                overlay.destroy()

    def play(self, color: str, rect: Rect, engine_path: Path, skill: int, depth: int, auto_play: bool = False) -> None:
        my_color = chess.WHITE if color == "white" else chess.BLACK
        flipped = color == "black"
        engine: Engine | None = None
        last_move = "—"
        try:
            if not engine_path.exists():
                raise RuntimeError("Stockfish was not found. Use Locate to choose stockfish.exe.")
            self.log("Reading the board…")
            classifier = PieceClassifier(flipped)
            time.sleep(0.25)
            initial = capture_board(rect)
            learned = classifier.learn(initial, chess.Board())
            if learned < 12:
                raise RuntimeError("Couldn't see all the pieces. Keep the whole chessboard visible and try again.")
            found = reconstruct_position(classifier.read(initial))
            if found is None:
                raise RuntimeError("Couldn't recognize this position. Start from a new match, or move further into the opening.")
            board = found
            if board.is_game_over():
                raise RuntimeError("Game over: " + board.result())
            engine = Engine(engine_path, skill, depth)
            while not self.stop_event.is_set() and not board.is_game_over():
                if board.turn == my_color:
                    self.log("Stockfish is thinking…", last_move)
                    move = engine.best_move(board)
                    if self.stop_event.is_set():
                        break
                    san = board.san(move)
                    if auto_play:
                        self.log(f"Auto-play: {san}")
                        placed = self.auto_play_move(rect, classifier, board, move, flipped)
                        if self.stop_event.is_set():
                            break
                        if placed:
                            board.push(move)
                            last_move = san
                            self.log(f"Played {san}. Waiting for opponent…", last_move)
                        else:
                            self.log("Auto-play couldn't place the move. Waiting for the board to change…", last_move)
                        if not placed:
                            result = self.wait_for_board(rect, classifier, board)
                            if result is None:
                                break
                            board, texts = result
                            if texts:
                                last_move = " ".join(texts)
                                self.log(f"Board updated: {last_move}.", last_move)
                        continue
                    arrow = render_arrow(rect, move.from_square, move.to_square, flipped)
                    self.log(f"Suggested: {san}  ({chess.square_name(move.from_square)} → {chess.square_name(move.to_square)})", san)
                    result = self.wait_for_board(rect, classifier, board, arrow)
                    if result is None:
                        break
                    board, texts = result
                    if texts:
                        last_move = " ".join(texts)
                    if len(texts) == 1 and texts[0] == san:
                        self.log(f"You played {san}. Waiting for opponent…", last_move)
                    elif texts:
                        self.log(f"Played: {' '.join(texts)}. Waiting for opponent…", last_move)
                    else:
                        self.log("Board updated. Waiting for opponent…", last_move)
                else:
                    self.log("Waiting for opponent…", last_move)
                    result = self.wait_for_board(rect, classifier, board)
                    if result is None:
                        break
                    board, texts = result
                    if texts:
                        last_move = " ".join(texts)
                        self.log(f"Opponent played {', '.join(texts)}.", last_move)
                    else:
                        self.log("Board updated.", last_move)
            if board.is_game_over() and not self.stop_event.is_set():
                self.log(f"Game over: {board.result()}")
        except Exception as exc:
            self.log(str(exc))
        finally:
            if engine:
                engine.close()
            self.running = False
            self.stop_event.set()
            if self.listener:
                self.listener(self.status, self.last_move)

    def stop(self) -> None:
        self.stop_event.set()
        self.running = False
        if self.worker and self.worker.is_alive() and self.worker is not threading.current_thread():
            self.worker.join(timeout=3)
        self.log("Stopped")


def main() -> None:
    import tkinter as tk
    from tkinter import filedialog, messagebox

    BG = "#f2f0ea"
    CARD = "#fbfaf6"
    BORDER = "#dcd7cc"
    INK = "#1b2026"
    MUTED = "#717a84"
    ACCENT = "#2f6b4f"
    ACCENT_HOVER = "#3a7e5e"
    ACCENT_SOFT = "#e6efe9"
    DANGER = "#a14444"
    FONT = "Segoe UI"

    pilot = ChessPilot()
    root = tk.Tk()
    root.title("RoChess Pilot")
    root.configure(bg=BG)
    root.resizable(False, False)
    root.protocol("WM_DELETE_WINDOW", lambda: (pilot.stop(), root.destroy()))

    try:
        from PIL import ImageTk

        icon = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(icon)
        draw.rounded_rectangle((2, 2, 62, 62), radius=14, fill=INK)
        glyph = ImageFont.truetype(str(Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts" / "seguisym.ttf"), 38)
        draw.text((32, 33), "♞", font=glyph, fill="#fbfaf6", anchor="mm")
        icon_image = ImageTk.PhotoImage(icon)
        root.iconphoto(True, icon_image)
    except Exception:
        icon_image = None

    def card(parent, **pack_options):
        frame = tk.Frame(parent, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        frame.pack(fill="x", **pack_options)
        return frame

    def caption(parent, text):
        return tk.Label(parent, text=text, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w")

    def button(parent, text, command, *, bg, fg, hover_bg, hover_fg=None, bordered=False,
               font=(FONT, 10), padx=14, pady=8):
        if bordered:
            wrapper = tk.Frame(parent, bg=BORDER)
            widget = tk.Button(wrapper, text=text, command=command, bg=bg, fg=fg, activebackground=hover_bg,
                               activeforeground=hover_fg or fg, disabledforeground=MUTED, relief="flat", bd=0,
                               highlightthickness=0, takefocus=0, cursor="hand2", font=font, padx=padx, pady=pady)
            widget.pack(padx=1, pady=1)
            result = wrapper
        else:
            widget = tk.Button(parent, text=text, command=command, bg=bg, fg=fg, activebackground=hover_bg,
                               activeforeground=hover_fg or fg, disabledforeground=MUTED, relief="flat", bd=0,
                               highlightthickness=0, takefocus=0, cursor="hand2", font=font, padx=padx, pady=pady)
            result = widget
        widget.bind("<Enter>", lambda _e: widget.configure(bg=hover_bg, fg=hover_fg or fg)
                    if str(widget["state"]) != "disabled" else None)
        widget.bind("<Leave>", lambda _e: widget.configure(bg=bg, fg=fg)
                    if str(widget["state"]) != "disabled" else None)
        return result

    outer = tk.Frame(root, bg=BG)
    outer.pack(fill="both", expand=True, padx=24, pady=22)

    header = tk.Frame(outer, bg=BG)
    header.pack(fill="x")
    if icon_image is not None:
        tk.Label(header, image=icon_image, bg=BG, bd=0).pack(side="left", padx=(0, 12))
    titles = tk.Frame(header, bg=BG)
    titles.pack(side="left", anchor="w")
    tk.Label(titles, text="RoChess Pilot", bg=BG, fg=INK, font=(FONT, 17, "bold")).pack(anchor="w")
    tk.Label(titles, text="Stockfish move suggestions for RoChess", bg=BG, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
    tk.Label(header, text="Press F8 to stop", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="right", anchor="s", pady=(0, 2))

    guide = card(outer, pady=(18, 12))
    tk.Label(guide, text="Start a new RoChess match, keep the whole board visible, select the board below, then press "
                        "Show suggestions (or Auto-play). In Suggestions an orange arrow marks the move — you make it "
                        "yourself. In Auto-play the app clicks the piece, confirms it's selected, then clicks the "
                        "target square for you. F8 stops at any time.",
             bg=CARD, fg=MUTED, font=(FONT, 9), justify="left", anchor="w", wraplength=452).pack(fill="x", padx=16, pady=12)

    play = card(outer, pady=(0, 12))
    play_inner = tk.Frame(play, bg=CARD)
    play_inner.pack(fill="x", padx=16, pady=14)

    tk.Label(play_inner, text="Your side", bg=CARD, fg=INK, font=(FONT, 10, "bold")).grid(row=0, column=0, sticky="w")
    color_var = tk.StringVar(value="white")
    side_group = tk.Frame(play_inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    side_group.grid(row=1, column=0, sticky="w", pady=(8, 0))
    side_widgets: dict[str, tk.Button] = {}

    def paint_side() -> None:
        for side, widget in side_widgets.items():
            if side == color_var.get():
                widget.configure(bg=INK, fg="#ffffff", activebackground=INK, activeforeground="#ffffff")
            else:
                widget.configure(bg=CARD, fg=INK, activebackground=ACCENT_SOFT, activeforeground=INK)

    def pick_side(value: str) -> None:
        color_var.set(value)
        paint_side()

    for side, label in (("white", "♙  White"), ("black", "♟  Black")):
        widget = tk.Button(side_group, text=label, command=lambda v=side: pick_side(v), relief="flat", bd=0,
                           highlightthickness=0, takefocus=0, cursor="hand2", font=(FONT, 10, "bold"),
                           padx=16, pady=7)
        widget.pack(side="left", padx=3, pady=3)
        side_widgets[side] = widget
    paint_side()
    caption(play_inner, "Pieces at the bottom = White · pieces at the top = Black").grid(
        row=1, column=1, sticky="w", padx=(14, 0), pady=(8, 0))

    tk.Label(play_inner, text="Mode", bg=CARD, fg=INK, font=(FONT, 10, "bold")).grid(
        row=2, column=0, columnspan=2, sticky="w", pady=(14, 0))
    mode_var = tk.StringVar(value="suggest")
    mode_group = tk.Frame(play_inner, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    mode_group.grid(row=3, column=0, columnspan=2, sticky="w", pady=(8, 0))
    mode_widgets: dict[str, tk.Button] = {}

    def paint_mode() -> None:
        for value, widget in mode_widgets.items():
            if value == mode_var.get():
                widget.configure(bg=INK, fg="#ffffff", activebackground=INK, activeforeground="#ffffff")
            else:
                widget.configure(bg=CARD, fg=INK, activebackground=ACCENT_SOFT, activeforeground=INK)

    def pick_mode(value: str) -> None:
        mode_var.set(value)
        paint_mode()
        update_action_label()

    for value, label in (("suggest", "Suggestion arrow"), ("auto", "Auto-play (clicks for me)")):
        widget = tk.Button(mode_group, text=label, command=lambda v=value: pick_mode(v), relief="flat", bd=0,
                           highlightthickness=0, takefocus=0, cursor="hand2", font=(FONT, 10, "bold"),
                           padx=16, pady=7)
        widget.pack(side="left", padx=3, pady=3)
        mode_widgets[value] = widget
    paint_mode()

    board_card = card(outer, pady=(0, 12))
    board_inner = tk.Frame(board_card, bg=CARD)
    board_inner.pack(fill="x", padx=16, pady=14)
    tk.Label(board_inner, text="Board", bg=CARD, fg=INK, font=(FONT, 10, "bold")).pack(anchor="w")
    board_row = tk.Frame(board_inner, bg=CARD)
    board_row.pack(fill="x", pady=(8, 0))
    button(board_row, "Select board on screen", lambda: choose_board(), bg=CARD, fg=INK,
           hover_bg=ACCENT_SOFT, bordered=True, pady=7).pack(side="left")
    selection_var = tk.StringVar(value="Not selected")
    tk.Label(board_row, textvariable=selection_var, bg=CARD, fg=MUTED, font=(FONT, 10), anchor="w").pack(
        side="left", padx=(12, 0))
    button(board_row, "Auto scan", lambda: auto_scan(), bg=CARD, fg=INK,
           hover_bg=ACCENT_SOFT, bordered=True, pady=7).pack(side="right")

    engine_card = card(outer, pady=(0, 12))
    engine_inner = tk.Frame(engine_card, bg=CARD)
    engine_inner.pack(fill="x", padx=16, pady=14)
    engine_head = tk.Frame(engine_inner, bg=CARD)
    engine_head.pack(fill="x")
    tk.Label(engine_head, text="Engine", bg=CARD, fg=INK, font=(FONT, 10, "bold")).pack(side="left")
    button(engine_head, "Change engine…", lambda: locate_engine(), bg=CARD, fg=MUTED, hover_bg=ACCENT_SOFT,
           hover_fg=INK, font=(FONT, 9), padx=8, pady=3).pack(side="right")

    engine_row = tk.Frame(engine_inner, bg=CARD)
    engine_row.pack(fill="x", pady=(8, 0))
    engine_dot = tk.Canvas(engine_row, width=10, height=10, bg=CARD, highlightthickness=0)
    engine_dot.pack(side="left", padx=(0, 8))
    engine_var = tk.StringVar(value=DEFAULT_ENGINE.name if DEFAULT_ENGINE.exists() else "No Stockfish found")
    engine_label = tk.Label(engine_row, textvariable=engine_var, bg=CARD, fg=INK, font=(FONT, 10))
    engine_label.pack(side="left")
    engine_dot.create_oval(1, 1, 9, 9, fill=ACCENT, outline="")
    if not DEFAULT_ENGINE.exists():
        engine_dot.create_oval(1, 1, 9, 9, fill=DANGER, outline="")

    strength_row = tk.Frame(engine_inner, bg=CARD)
    strength_row.pack(fill="x", pady=(10, 0))
    tk.Label(strength_row, text="Strength", bg=CARD, fg=INK, font=(FONT, 10)).pack(side="left")
    caption(strength_row, "Skill level 0–20").pack(side="left", padx=(8, 0))
    skill_var = tk.StringVar(value=str(pilot.settings.get("skill", 20)))
    stepper = tk.Frame(strength_row, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
    stepper.pack(side="right")
    skill_label = tk.Label(stepper, textvariable=skill_var, bg=CARD, fg=INK, font=(FONT, 10, "bold"),
                           width=3, pady=4)
    skill_label.pack(side="left")

    def change_skill(delta: int) -> None:
        value = min(20, max(0, int(skill_var.get()) + delta))
        skill_var.set(str(value))

    minus = button(stepper, "−", lambda: change_skill(-1), bg=CARD, fg=MUTED, hover_bg=ACCENT_SOFT, hover_fg=INK,
                   font=(FONT, 11), padx=8, pady=2)
    plus = button(stepper, "+", lambda: change_skill(1), bg=CARD, fg=MUTED, hover_bg=ACCENT_SOFT, hover_fg=INK,
                  font=(FONT, 11), padx=8, pady=2)
    minus.pack(side="left")
    plus.pack(side="left")

    status_card = card(outer, pady=(0, 16))
    status_inner = tk.Frame(status_card, bg=CARD)
    status_inner.pack(fill="x", padx=16, pady=14)
    tk.Label(status_inner, text="Status", bg=CARD, fg=INK, font=(FONT, 10, "bold")).pack(anchor="w")
    status_row = tk.Frame(status_inner, bg=CARD)
    status_row.pack(fill="x", pady=(8, 0))
    status_dot = tk.Canvas(status_row, width=10, height=10, bg=CARD, highlightthickness=0)
    status_dot.pack(side="left", padx=(0, 8), anchor="n", pady=(4, 0))
    status_dot.create_oval(1, 1, 9, 9, fill=MUTED, outline="")
    status_text = tk.Frame(status_row, bg=CARD)
    status_text.pack(side="left", fill="x", expand=True)
    status_var = tk.StringVar(value="Ready. Select your board to begin.")
    move_var = tk.StringVar(value="Last move: —")
    tk.Label(status_text, textvariable=status_var, bg=CARD, fg=INK, font=(FONT, 10, "bold"), anchor="w",
             justify="left", wraplength=420).pack(anchor="w")
    tk.Label(status_text, textvariable=move_var, bg=CARD, fg=MUTED, font=(FONT, 9), anchor="w").pack(
        anchor="w", pady=(3, 0))

    start_button = button(outer, "Show suggestions", lambda: start(), bg=INK, fg="#ffffff",
                          hover_bg="#2c3540", font=(FONT, 11, "bold"), pady=11)
    start_button.pack(fill="x")
    stop_button = tk.Button(outer, text="Stop  ·  F8", command=lambda: stop(), bg=BG, fg=MUTED,
                            activebackground=BG, activeforeground=DANGER, relief="flat", bd=0,
                            highlightthickness=0, takefocus=0, cursor="hand2", font=(FONT, 9), pady=8)
    stop_button.pack(fill="x", pady=(6, 0))

    def update_action_label() -> None:
        start_button.configure(text="Auto-play" if mode_var.get() == "auto" else "Show suggestions")

    root.update_idletasks()
    window_w = max(500, root.winfo_reqwidth())
    window_h = root.winfo_reqheight()
    screen_w, screen_h = root.winfo_screenwidth(), root.winfo_screenheight()
    root.geometry(f"{window_w}x{window_h}+{max(0, (screen_w - window_w) // 2)}+{max(0, (screen_h - window_h) // 2 - 20)}")

    selected: Rect | None = None
    engine_path = Path(pilot.settings.get("engine_path", str(DEFAULT_ENGINE)))

    def set_status_color(color: str) -> None:
        status_dot.delete("all")
        status_dot.create_oval(1, 1, 9, 9, fill=color, outline="")

    def set_start_enabled(enabled: bool) -> None:
        if enabled:
            start_button.configure(state="normal", bg=INK, fg="#ffffff")
        else:
            start_button.configure(state="disabled", bg="#c9c4b8", fg="#8b877d")

    def restore_window() -> None:
        if root.state() in ("withdrawn", "iconic"):
            root.deiconify()
        root.lift()
        root.attributes("-topmost", True)
        root.after(300, lambda: root.attributes("-topmost", False))

    def update_status(status: str, move: str) -> None:
        def apply() -> None:
            status_var.set(status)
            move_var.set(f"Last move: {move}")
            if pilot.running:
                set_start_enabled(False)
                set_status_color(ACCENT)
                stop_button.configure(fg=DANGER)
            else:
                set_start_enabled(True)
                set_status_color(MUTED)
                stop_button.configure(fg=MUTED)
                restore_window()
        root.after(0, apply)

    pilot.listener = update_status

    def choose_board() -> None:
        nonlocal selected
        if pilot.running:
            return
        if find_roblox() is None:
            messagebox.showwarning(APP_NAME, "Open Roblox and your RoChess match first.", parent=root)
            return
        selection_var.set("Drag around the board…")
        root.withdraw()
        root.update_idletasks()
        time.sleep(0.2)
        selector = BoardSelector(root)
        chosen = selector.select()
        if chosen and chosen.width >= 160 and chosen.height >= 160:
            time.sleep(0.25)
            selected = snap_board_rect(chosen)
            selection_var.set(f"Locked · {selected.width} × {selected.height}")
        else:
            selected = None
            selection_var.set("Not selected")
        restore_window()

    def locate_engine() -> None:
        nonlocal engine_path
        filename = filedialog.askopenfilename(title="Choose Stockfish", filetypes=[("Executable", "*.exe")], parent=root)
        if filename:
            engine_path = Path(filename)
            engine_var.set(engine_path.name)
            engine_dot.delete("all")
            engine_dot.create_oval(1, 1, 9, 9, fill=ACCENT, outline="")

    snapshot_image = None
    snapshot_label: tk.Label | None = None

    def auto_scan() -> None:
        """Instantly grab the current board, save a snapshot and read the position."""
        nonlocal snapshot_image, snapshot_label
        if pilot.running:
            return
        rect = selected
        if rect is None:
            hwnd = find_roblox()
            if hwnd is not None:
                left, top, right, bottom = win32gui.GetWindowRect(hwnd)
                try:
                    rect = snap_board_rect(Rect(left, top, right, bottom))
                    if checker_contrast(capture_board(rect)) <= 12:
                        rect = None
                except Exception:
                    rect = None
        if rect is None:
            status_var.set("Auto scan: couldn't find the board. Use Select board on screen first.")
            return
        try:
            snapshot = capture_board(rect)
            snapshot_path = ROOT / "auto-scan.png"
            cv2.imwrite(str(snapshot_path), snapshot)
            status_var.set("Auto scan: snapshot saved.")
            move_var.set("Reading the position…")
            root.update_idletasks()
            flipped = color_var.get() == "black"
            summary = None
            for try_flipped in (flipped, not flipped):
                classifier = PieceClassifier(try_flipped)
                if classifier.learn(snapshot, chess.Board()) < 12:
                    continue
                found = reconstruct_position(classifier.read(snapshot))
                if found is not None:
                    side = "White" if found.turn == chess.WHITE else "Black"
                    pieces = chess.popcount(found.occupied)
                    summary = f"{pieces} pieces · {side} to move · {found.fen()}"
                    break
            if summary is None:
                status_var.set("Auto scan: snapshot saved, but couldn't read the position.")
            else:
                status_var.set("Auto scan: " + summary)
                move_var.set(f"Snapshot saved to {snapshot_path.name}")
            try:
                from PIL import ImageTk

                preview = Image.fromarray(cv2.cvtColor(snapshot, cv2.COLOR_BGR2RGB)).resize((168, 168), Image.Resampling.LANCZOS)
                snapshot_image = ImageTk.PhotoImage(preview)
                if snapshot_label is None:
                    snapshot_label = tk.Label(board_inner, bg=CARD, bd=0)
                    snapshot_label.pack(anchor="w", pady=(10, 0))
                snapshot_label.configure(image=snapshot_image)
            except Exception:
                pass
        except Exception as exc:
            status_var.set(f"Auto scan failed: {exc}")

    def start() -> None:
        if not selected:
            messagebox.showinfo(APP_NAME, "Select the chessboard on your screen first.", parent=root)
            return
        if not engine_path.exists():
            messagebox.showwarning(APP_NAME, "Choose a Stockfish engine first with Change engine…", parent=root)
            return
        try:
            pilot.settings.update(skill=int(skill_var.get()), engine_path=str(engine_path))
            pilot.save_settings()
        except OSError:
            pass
        set_start_enabled(False)
        set_status_color(ACCENT)
        pilot.start(color_var.get(), selected, engine_path, int(skill_var.get()), 14,
                    auto_play=mode_var.get() == "auto")
        root.iconify()

    def stop() -> None:
        pilot.stop()
        status_var.set("Stopped")
        move_var.set("Last move: —")
        set_start_enabled(True)
        set_status_color(MUTED)
        stop_button.configure(fg=MUTED)
        update_action_label()
        restore_window()

    class HotkeyListener:
        def __init__(self) -> None:
            self.user32 = ctypes.windll.user32
            self.user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
            self.user32.RegisterHotKey(None, 1, 0, win32con.VK_F8)

        def poll(self) -> None:
            message = wintypes.MSG()
            if self.user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1) and message.message == win32con.WM_HOTKEY:
                root.after(0, stop)
            root.after(80, self.poll)

    hotkeys = HotkeyListener()
    hotkeys.poll()
    root.mainloop()


if __name__ == "__main__":
    main()
