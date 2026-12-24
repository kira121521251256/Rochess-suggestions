import sys
from pathlib import Path

import chess
import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
import chess_pilot as cp

FONT = ImageFont.truetype("C:/Windows/Fonts/seguisym.ttf", 72)


def render(board: chess.Board, flipped: bool = False, size: int = 768, highlight: list[int] | None = None) -> np.ndarray:
    image = Image.new("RGB", (size, size))
    draw = ImageDraw.Draw(image)
    cell = size // 8
    highlight = highlight or []
    for row in range(8):
        for col in range(8):
            square = cp.screen_index_to_square(row * 8 + col, flipped)
            if square in highlight:
                color = "#c4b5fd"
            else:
                color = "#eeeed2" if (row + col) % 2 == 0 else "#769656"
            draw.rectangle((col * cell, row * cell, (col + 1) * cell, (row + 1) * cell), fill=color)
    for square, piece in board.piece_map().items():
        row, col = cp.screen_row_col(square, flipped)
        fill = "#262626" if piece.color == chess.BLACK else "#fafafa"
        draw.text((col * cell + cell * 0.5, row * cell + cell * 0.5), piece.unicode_symbol(),
                  fill=fill, font=FONT, anchor="mm", stroke_width=4, stroke_fill="#111111")
    return cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR)


def play_sequence(moves: list[str], flipped: bool) -> None:
    board = chess.Board()
    before = render(board, flipped)
    classifier = cp.PieceClassifier(flipped)
    labels = classifier.learn(before, chess.Board())
    assert labels == 12, f"expected 12 piece labels, got {labels}"
    assert cp.position_matches(board, classifier.read(before)), "initial position must match"
    for uci in moves:
        move = chess.Move.from_uci(uci)
        next_board = board.copy()
        san = next_board.san(move)
        next_board.push(move)
        after = render(next_board, flipped, highlight=[move.from_square, move.to_square])
        observed = classifier.read(after)
        detected = cp.identify_move(board, observed)
        assert detected == move, f"{san} detected as {detected}"
        assert cp.position_matches(next_board, observed), f"position mismatch after {san}"
        board = next_board
    print("ok:", " ".join(moves))


def start_from_position(moves: list[str], flipped: bool) -> None:
    """Mid-opening start: White may already have moved before Show suggestions is pressed."""
    board = chess.Board()
    for uci in moves:
        board.push_uci(uci)
    image = render(board, flipped)
    classifier = cp.PieceClassifier(flipped)
    labels = classifier.learn(image, chess.Board())
    found = cp.reconstruct_position(classifier.read(image))
    assert found is not None, f"could not reconstruct {moves}"
    assert found.board_fen() == board.board_fen() and found.turn == board.turn, \
        f"{moves}: got {found.fen()} expected {board.fen()}"
    print("start ok:", " ".join(moves) or "(initial)", "| flipped" if flipped else "| normal", "| labels", labels)


def catch_up(plies: list[str], skipped: int, flipped: bool) -> None:
    """Board jumps ahead by `skipped` plies at once (fast opponent) and must still be identified."""
    board = chess.Board()
    for uci in plies:
        board.push_uci(uci)
    image = render(board, flipped)
    classifier = cp.PieceClassifier(flipped)
    classifier.learn(image, chess.Board())
    start = chess.Board()
    for uci in plies[:len(plies) - skipped]:
        start.push_uci(uci)
    line = cp.identify_line(start, classifier.read(image), 3)
    expected = [chess.Move.from_uci(u) for u in plies[-skipped:]]
    assert line == expected, f"{plies}: got {line} expected {expected}"
    print("catch-up ok:", " ".join(plies))


def misread_square(plies: list[str]) -> None:
    """A single unreliable square ('?') should not stop the move being recognized."""
    board = chess.Board()
    before = render(board, False)
    classifier = cp.PieceClassifier(False)
    classifier.learn(before, chess.Board())
    for uci in plies:
        move = chess.Move.from_uci(uci)
        board = board.copy()
        board.push(move)
    observed = classifier.read(render(board, False, highlight=[move.from_square, move.to_square]))
    observed[chess.A1] = "?"
    previous = board.copy()
    previous.pop()
    line = cp.identify_line_relaxed(previous, observed, 2)
    assert line == [move], f"got {line}"
    print("misread ok:", " ".join(plies))


def main() -> None:
    play_sequence(["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5c6", "d7c6"], False)
    play_sequence(["e2e4", "d7d5", "e4d5", "d8d5", "b1c3", "d5a5", "d2d4", "e7e5", "d4e5", "a5e5"], False)
    play_sequence(["a2a4", "b7b5", "a4b5", "a7a6", "b5a6", "g8f6", "a6a7", "c8b7"], False)
    play_sequence(["e2e4", "a7a6", "e4e5", "d7d5", "e5d6"], False)
    play_sequence(["e2e4", "e7e5", "g1f3", "b8c6", "f1b5", "a7a6", "b5c6", "d7c6"], True)
    play_sequence(["e2e4", "a7a6", "e4e5", "d7d5", "e5d6"], True)
    start_from_position([], False)
    start_from_position([], True)
    start_from_position(["e2e4"], True)
    start_from_position(["e2e4"], False)
    start_from_position(["e2e4", "e7e5", "g1f3"], True)
    catch_up(["e2e4", "e7e5", "d2d4", "d7d5"], 2, False)
    catch_up(["a2a4", "a7a5", "b2b4", "b7b5"], 2, True)
    misread_square(["e2e4", "e7e5"])
    print("All recognition tests passed")


if __name__ == "__main__":
    main()
