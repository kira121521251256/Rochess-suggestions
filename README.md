# Roblox Chess Pilot

This application gives you move suggestions in Roblox chess games — specifically for the Roblox game **[RoChess!](https://www.roblox.com/games/130878180532794/RoChess)**, though it may work in other games. It watches the board on your screen, asks a Stockfish engine for the best move, and either draws an orange suggestion arrow over the board (you make the move) or, in **Auto-play** mode, clicks the piece and the target square for you. There is also an **Auto scan** button that instantly takes a snapshot of the board.

> **A Stockfish engine is not included.** You will have to install one yourself — the app cannot suggest moves without it.

## Requirements

- Windows 10 or 11
- Python 3.10 or newer, with Tkinter (included with the python.org installer)
- **[Stockfish](https://stockfishchess.org/download/) for Windows (required)** — a UCI-compatible engine executable, e.g. `stockfish-windows-x86-64-avx2.exe` or `stockfish-windows-x86-64-universal.exe`. Stockfish is the only engine this app has been built and tested with; other UCI engines may work but are untested.

## Setup

```powershell
git clone https://github.com/kira121521251256/Rochess-suggestions.git
cd Rochess-suggestions
python -m pip install -r requirements.txt
```

Put the Stockfish executable anywhere in one of these places:

- `engine/stockfish.exe` inside this folder (just drop it in), or
- `stockfish.exe` next to `chess_pilot.py`, or
- a `stockfish/` folder next to this project (the layout used during development), or
- anywhere on your `PATH`

If Stockfish is somewhere else, click **Locate…** in the app and pick the `.exe` once; the path is remembered in `settings.json`.

If no engine is found, the app shows **Choose Stockfish** instead of **Stockfish found** and will not play until you locate one.

## Start

Double-click `Start Chess Pilot.bat`, or run:

```powershell
python chess_pilot.py
```

## Use

1. Open Roblox, launch **[RoChess!](https://www.roblox.com/games/130878180532794/RoChess)**, and start a **new match**. The app reconstructs the current opening position from the starting board, so it also works if a move or two has already been made (for example when you play Black).
2. Keep the entire board visible and unobstructed. Do not move or resize the Roblox window after selecting the board.
3. In RoChess Pilot, click **Select board on screen** and drag roughly around the 8×8 board. The app snaps the selection to the exact grid.
4. Choose your side: White if your pieces are at the bottom, Black if they are at the top.
5. Choose a **Mode**:
   - **Suggestion arrow** — an orange arrow appears on the board showing Stockfish's recommended move (knights get an L-shaped arrow). You make the move yourself; the next arrow appears after your opponent replies.
   - **Auto-play (clicks for me)** — the app moves the mouse for you: it clicks the piece, waits for Roblox's selection highlight to confirm the piece was picked up, then clicks the target square and checks the move landed (retrying if it didn't). The mouse is only touched while Auto-play is running.
6. Optional: press **Auto scan** to instantly take a snapshot of the board. It is saved as `auto-scan.png` next to the script, a preview appears in the window, and the status line shows the recognized position (piece count, side to move, FEN).
7. Press **F8** to stop at any time. Closing the app also stops it.

## How it works

- **Screen reading**: the app captures the selected board area and reads each of the 64 squares by comparing the piece's silhouette and brightness against templates learned from the starting position. It never injects into Roblox or reads game memory.
- **Move tracking**: it searches legal chess moves forward from its last known position until the board matches what it sees, so it keeps up with your moves, the opponent's replies (including fast ones), and recovers if a square is briefly misread.
- **Suggestions**: Stockfish searches to depth 14 (adjustable with **Strength**, which maps to Stockfish's Skill Level 0–20). The arrow is drawn in a separate click-through, always-on-top window that is excluded from screen capture, so it never blocks your clicks or corrupts the board reading.
- **Auto-play**: brings Roblox to the front, clicks the source square, confirms the position changed (the piece is selected), clicks the destination square, and verifies the resulting board position. Up to 3 attempts per move, then it falls back to waiting for the board to change.
- **Auto scan**: instantly grabs the selected board (or finds the board in the Roblox window if none is selected), saves a PNG snapshot, shows a preview, and reports the position it recognizes.
- **Board detection**: after you drag a rough rectangle, the app snaps it to the real 8×8 board by finding the checkerboard region.

## Notes

- **This app is built for RoChess!** Its board snapping and piece recognition were tuned against the RoChess board and piece style (other Roblox chess games with a standard 8×8 board and piece unicode-style icons may also work, but they are not the target and are untested).
- **A Stockfish engine is required.** The app uses your existing Stockfish installation; it does not bundle one. Download it yourself from the official site and point the app to it (see Setup).
- The app learns the piece appearance from the starting position, so it adapts to the game's piece style.
- It handles the opening from the starting position (including a few moves already played). Joining a game mid-way through a long match is not supported.
- Promotions work: the arrow shows the pawn move and the app waits for the promoted piece to appear.
- **Auto-play controls the mouse** only while it is running, and you can stop it at any time with **F8**.
- Use it in games where engine assistance is allowed. Many online chess services (including rated modes in some Roblox chess games) prohibit engine assistance; follow each game's rules.

## Is this safe? (Not a virus)

The whole app is the single readable Python file `chess_pilot.py` (about 1,300 lines, no obfuscation, no bundled binaries, no compiled `.exe`). Here is exactly what it does and does not do:

**What it does**
- **Reads your screen** — only the rectangle you select with **Select board on screen** (plus a one-time scan around it to snap to the board, and the Roblox window area for **Auto scan**). It uses Pillow's `ImageGrab`, the same screenshot API any screenshot tool uses.
- **Draws the suggestion arrow** in its own click-through, always-on-top window — this never moves your mouse.
- **In Auto-play mode only**, moves the mouse and clicks the piece and target square. It does **not** type keys or send keyboard shortcuts; the only hotkey it registers is **F8** to stop.
- **Starts the Stockfish executable you choose** (via `python-chess`'s UCI launcher) and talks to it over stdin/stdout. Nothing else is launched.
- **Saves your preferences** (strength, engine path) to `settings.json` next to the script, and saves the Auto scan snapshot as `auto-scan.png` next to it.

**What it does not do**
- No internet access, no network code, no telemetry, no analytics, no auto-update, no accounts.
- No reading of Roblox memory, no injection, no DLLs, no packing, no encryption, no `eval`/`exec`, no hidden downloads.
- Doesn't touch the mouse at all unless you pick the Auto-play mode.

**Why an antivirus or SmartScreen might still warn**
- It is an unsigned Python script started from a `.bat` file, and it uses screen capture, mouse input and Windows APIs (`win32api`, `win32gui`, `ctypes`). Antivirus tools often flag unsigned scripts that do screen capture or control the mouse, even when harmless.
- If you ever build a standalone `.exe` with PyInstaller, some antivirus engines will almost certainly flag it as a false positive. The project intentionally ships source only.

**How to check for yourself**
- Read `chess_pilot.py` — search it for `import` and you'll see only the libraries in `requirements.txt`.
- Run `python test_chess_pilot.py` to see it work on synthetic boards.
- Upload the source folder (zip) to [VirusTotal](https://www.virustotal.com/) or run it in Windows Sandbox / a VM. Don't run builds from strangers.
- If you don't trust it, don't run it. That's always the right answer for a script that captures your screen.

## Development

Run the recognition tests:

```powershell
python test_chess_pilot.py
```

The tests render synthetic boards with a piece font and check that piece reading, move detection, castling, captures, en passant, flipped (Black-side) orientation, mid-opening start, and catch-up after a skipped move all work.

## License

MIT. See [LICENSE](LICENSE).
