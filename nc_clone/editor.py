# dis pokazuje bajtkod Pythona, marshal odczytuje obiekty zapisane w plikach .pyc.
import curses
import dis
import io
import marshal
import os
import shlex
import subprocess
import tarfile
import zipfile
from datetime import datetime

from ui import clip, confirm_dialog, format_size

TAR_SUFFIXES = (".tar.gz", ".tgz", ".tar.xz", ".txz")
BYTECODE_SUFFIXES = (".pyc", ".pyo")
BINARY_SUFFIXES = (".pyc", ".pyo", ".pyd", ".exe", ".dll", ".so", ".dylib", ".bin", ".o")


def _sanitize_for_curses(text: str) -> str:
    """Usuwa znak NUL i znaki sterujące, które wywołują błąd w stdscr.addstr()."""
    out = []
    for ch in text:
        # Znaki sterujące zastępujemy kropką, bo psułyby ekran terminala.
        code = ord(ch)
        if code == 0 or (code < 32 and ch != " ") or code == 127:
            out.append(".")
        else:
            out.append(ch)
    return "".join(out)


def _is_binary_file(filepath: str) -> bool:
    """Rozpoznaje plik binarny po rozszerzeniu lub obecności bajtu zerowego w próbce."""
    if filepath.lower().endswith(BINARY_SUFFIXES):
        return True
    try:
        with open(filepath, "rb") as f:
            # Bajt zerowy w pierwszych 4 KiB to typowa cecha pliku binarnego.
            sample = f.read(4096)
        return b"\x00" in sample
    except OSError:
        return False


def _read_pyc_disassembly(filepath: str) -> tuple:
    """Dezasembluje bajtkod pliku .pyc / .pyo (z fallbackiem do HEX dla obcej wersji Pythona)."""
    try:
        with open(filepath, "rb") as f:
            raw = f.read()
        if len(raw) <= 16:
            raise ValueError("Plik .pyc jest za krótki (brak pełnego 16-bajtowego nagłówka).")
        magic_hex = raw[:4].hex().upper()
        # W Pythonie 3.7+ obiekt code zaczyna się po 16-bajtowym nagłówku
        # Uwaga: marshal nie jest odporny na spreparowane dane - otwieraj tylko zaufane pliki .pyc.
        code_obj = marshal.loads(raw[16:])
        if not hasattr(code_obj, "co_code"):
            raise ValueError("Odczytany obiekt nie jest obiektem kodu Pythona.")

        buf = io.StringIO()
        # dis wypisuje instrukcje do bufora w pamięci (StringIO); kod nie jest uruchamiany.
        dis.dis(code_obj, file=buf)
        header = (
            f" Bajtkod Python (.pyc): {os.path.basename(filepath)} | "
            f"magic={magic_hex} | źródło={code_obj.co_filename} "
        )
        lines = [
            _sanitize_for_curses(line.expandtabs(4))
            for line in buf.getvalue().splitlines()
        ]
        if not lines:
            lines = ["(Brak instrukcji bajtkodu do wyświetlenia)"]
        return header, lines
    except Exception as exc:
        header, hex_lines = _read_hex_dump(filepath)
        note = [
            f"Nie udało się zdezasemblować bajtkodu ({exc}).",
            "Poniżej surowy podgląd HEX pliku:",
            "─" * 78,
        ]
        return header, note + hex_lines


def _read_hex_dump(filepath: str, max_bytes: int = 65536) -> tuple:
    """Buduje podgląd HEX + ASCII (do max_bytes) dla plików binarnych."""
    try:
        total_size = os.path.getsize(filepath)
        with open(filepath, "rb") as f:
            data = f.read(max_bytes)
    except OSError as exc:
        return f" Podgląd HEX: {os.path.basename(filepath)} ", [f"Nie można otworzyć pliku: {exc}"]

    header = (
        f" Podgląd HEX (plik binarny): {os.path.basename(filepath)} | "
        f"{format_size(len(data))} / {format_size(total_size)} B "
    )
    lines = []
    # Podgląd HEX: po 16 bajtów w wierszu - adres, wartości szesnastkowe i znaki ASCII.
    for offset in range(0, len(data), 16):
        chunk = data[offset : offset + 16]
        # {b:02X} to dwie cyfry szesnastkowe wielkimi literami.
        hex_left = " ".join(f"{b:02X}" for b in chunk[:8])
        hex_right = " ".join(f"{b:02X}" for b in chunk[8:])
        hex_col = f"{hex_left:<23}  {hex_right:<23}"
        ascii_col = "".join(chr(b) if 32 <= b <= 126 else "." for b in chunk)
        lines.append(f"{offset:08X}  {hex_col}  │{ascii_col}│")
    if total_size > max_bytes:
        lines.append(f"... (pokazano pierwsze {format_size(max_bytes)} B z {format_size(total_size)} B)")
    if not lines:
        lines = ["(Plik jest pusty)"]
    return header, lines


def _is_tar_archive(filepath: str) -> bool:
    return filepath.lower().endswith(TAR_SUFFIXES)


def _read_zip_listing(filepath: str) -> tuple:
    try:
        with zipfile.ZipFile(filepath, "r") as zf:
            # Lista zawartości archiwum ZIP, bez rozpakowywania.
            infos = zf.infolist()
            total_raw = sum(info.file_size for info in infos)
            total_comp = sum(info.compress_size for info in infos)
            header = (
                f" Archiwum ZIP: {os.path.basename(filepath)} | "
                f"Pozycji: {len(infos)} | "
                f"{format_size(total_comp)} / {format_size(total_raw)} B "
            )
            lines = [
                f"{'Rozmiar':>12}  {'Spakowany':>12}  {'Data':<16}  Ścieżka",
                "─" * 78,
            ]
            for info in infos:
                y, m, d, hh, mm, _ss = info.date_time
                dt = f"{d:02d}.{m:02d}.{y % 100:02d} {hh:02d}:{mm:02d}"
                if info.is_dir():
                    raw_col = "►KATALOG◄"
                    comp_col = ""
                else:
                    raw_col = format_size(info.file_size)
                    comp_col = format_size(info.compress_size)
                lines.append(f"{raw_col:>12}  {comp_col:>12}  {dt:<16}  {_sanitize_for_curses(info.filename)}")
            if not infos:
                lines.append("(Archiwum jest puste)")
            return header, lines
    except (OSError, zipfile.BadZipFile) as exc:
        return f" Archiwum ZIP: {os.path.basename(filepath)} ", [f"Nie można odczytać archiwum: {exc}"]


def _read_tar_listing(filepath: str) -> tuple:
    try:
        with tarfile.open(filepath, "r:*") as tf:
            # Lista zawartości archiwum TAR; tryb "r:*" sam rozpoznaje kompresję.
            members = tf.getmembers()
            total_raw = sum(m.size for m in members if m.isfile())
            header = (
                f" Archiwum TAR: {os.path.basename(filepath)} | "
                f"Pozycji: {len(members)} | "
                f"Rozmiar danych: {format_size(total_raw)} B "
            )
            lines = [
                f"{'Rozmiar':>12}  {'Typ':<10}  {'Data':<16}  Ścieżka",
                "─" * 78,
            ]
            for member in members:
                dt = datetime.fromtimestamp(member.mtime).strftime("%d.%m.%y %H:%M")
                if member.isdir():
                    raw_col = "►KATALOG◄"
                    kind = "katalog"
                elif member.issym() or member.islnk():
                    raw_col = "0"
                    kind = "dowiąz."
                else:
                    raw_col = format_size(member.size)
                    kind = "plik"
                lines.append(f"{raw_col:>12}  {kind:<10}  {dt:<16}  {_sanitize_for_curses(member.name)}")
            if not members:
                lines.append("(Archiwum jest puste)")
            return header, lines
    except (OSError, tarfile.TarError) as exc:
        return f" Archiwum TAR: {os.path.basename(filepath)} ", [f"Nie można odczytać archiwum: {exc}"]


def view_file_utf8(stdscr, filepath: str):
    """Podgląd pliku tekstowego UTF-8, bajtkodu .pyc, binarnego HEX lub archiwum (F3)."""
    # Wybór rodzaju podglądu: archiwum, bajtkod, plik binarny albo tekst.
    lower = filepath.lower()
    if lower.endswith(".zip") and zipfile.is_zipfile(filepath):
        base_header, lines = _read_zip_listing(filepath)
    elif _is_tar_archive(filepath) and tarfile.is_tarfile(filepath):
        base_header, lines = _read_tar_listing(filepath)
    elif lower.endswith(BYTECODE_SUFFIXES):
        base_header, lines = _read_pyc_disassembly(filepath)
    elif _is_binary_file(filepath):
        base_header, lines = _read_hex_dump(filepath)
    else:
        base_header = f" Podgląd (UTF-8): {os.path.basename(filepath)} "
        try:
            # errors="replace" wstawia znak zastępczy zamiast przerwać na błędnym bajcie.
            with open(filepath, "r", encoding="utf-8", errors="replace") as f:
                lines = [
                    _sanitize_for_curses(line.rstrip("\r\n").expandtabs(4))
                    for line in f
                ]
        except OSError as exc:
            lines = [f"Nie można otworzyć pliku: {exc}"]

    if not lines:
        lines = ["(Plik jest pusty)"]

    stdscr.nodelay(False)
    scroll = 0
    bg = curses.color_pair(1)
    bar = curses.color_pair(3) | curses.A_BOLD

    try:
        while True:
            max_y, max_x = stdscr.getmaxyx()
            body_h = max(1, max_y - 2)
            # Ogranicz przewijanie do zakresu pliku.
            scroll = max(0, min(scroll, max(0, len(lines) - body_h)))

            stdscr.erase()
            header = f"{base_header}| Wiersz {scroll + 1}/{len(lines)} "
            stdscr.addstr(0, 0, clip(header, max_x - 1), bar)

            for i in range(body_h):
                idx = scroll + i
                text = lines[idx] if idx < len(lines) else ""
                stdscr.addstr(1 + i, 0, clip(text, max_x - 1), bg)

            footer = " ↑/↓ Przewiń | PgUp/PgDn Strona | Home/End Początek/Koniec | F3/ESC/Q Zamknij "
            stdscr.addstr(max_y - 1, 0, clip(footer, max_x - 1), bar)
            stdscr.refresh()

            key = stdscr.getch()
            if key in (27, ord("q"), ord("Q"), curses.KEY_F3):
                break
            elif key == curses.KEY_UP:
                scroll -= 1
            elif key == curses.KEY_DOWN:
                scroll += 1
            elif key == curses.KEY_PPAGE:
                scroll -= body_h
            elif key == curses.KEY_NPAGE:
                scroll += body_h
            elif key == curses.KEY_HOME:
                scroll = 0
            elif key == curses.KEY_END:
                scroll = max(0, len(lines) - body_h)
    finally:
        stdscr.nodelay(True)


def edit_file_utf8(stdscr, filepath: str) -> str:
    """Uruchamia zewnętrzny edytor (EDITOR/VISUAL) albo wbudowany edytor UTF-8 (F4)."""
    if _is_binary_file(filepath):
        return f"Plik binarny ({os.path.basename(filepath)}) — użyj F3 (bajtkod / HEX)"

    # Zmienne środowiskowe EDITOR/VISUAL pozwalają wskazać własny edytor.
    ext_editor = os.environ.get("EDITOR") or os.environ.get("VISUAL")
    if ext_editor:
        curses.def_prog_mode()
        curses.endwin()
        try:
            # shlex dzieli tekst polecenia na listę argumentów.
            cmd = shlex.split(ext_editor, posix=(os.name != "nt")) + [filepath]
            subprocess.call(cmd)
            return f"Zamknięto edytor: {os.path.basename(filepath)}"
        except OSError as exc:
            return f"Błąd edytora zewnętrznego: {exc}"
        finally:
            curses.reset_prog_mode()
            curses.curs_set(0)
            stdscr.nodelay(True)
            stdscr.keypad(True)

    try:
        with open(filepath, "r", encoding="utf-8", errors="replace") as f:
            lines = [_sanitize_for_curses(line.rstrip("\r\n")) for line in f]
    except OSError as exc:
        return f"Nie można otworzyć pliku: {exc}"

    if not lines:
        lines = [""]

    # Stan edytora: pozycja kursora, przewinięcie i flaga niezapisanych zmian.
    row, col = 0, 0
    scroll_y, scroll_x = 0, 0
    dirty = False
    note = ""
    bg = curses.color_pair(1)
    bar = curses.color_pair(3) | curses.A_BOLD

    stdscr.nodelay(False)
    curses.curs_set(1)
    try:
        while True:
            max_y, max_x = stdscr.getmaxyx()
            body_h = max(1, max_y - 2)
            body_w = max(1, max_x - 1)

            if row < scroll_y:
                scroll_y = row
            elif row >= scroll_y + body_h:
                scroll_y = row - body_h + 1
            if col < scroll_x:
                scroll_x = col
            elif col >= scroll_x + body_w:
                scroll_x = col - body_w + 1

            stdscr.erase()
            mod = " *" if dirty else ""
            header = f" Edytor (UTF-8): {os.path.basename(filepath)}{mod} | Ln {row + 1}, Kol {col + 1} "
            stdscr.addstr(0, 0, clip(header, body_w), bar)

            for i in range(body_h):
                idx = scroll_y + i
                text = lines[idx][scroll_x : scroll_x + body_w] if idx < len(lines) else ""
                stdscr.addstr(1 + i, 0, clip(text, body_w), bg)

            footer = f" {note} | " if note else " "
            footer += "Ctrl+S / F2 Zapisz | ESC Zamknij "
            stdscr.addstr(max_y - 1, 0, clip(footer, body_w), bar)
            stdscr.move(1 + (row - scroll_y), min(body_w - 1, col - scroll_x))
            stdscr.refresh()
            note = ""

            try:
                ch = stdscr.get_wch()
            except curses.error:
                continue

            # Ctrl+S (kod \x13) lub F2: zapis. Uwaga: końce linii zostaną zapisane jako LF.
            if ch in ("\x13", curses.KEY_F2):
                try:
                    with open(filepath, "w", encoding="utf-8", newline="\n") as f:
                        f.write("\n".join(lines) + "\n")
                    dirty = False
                    note = "Zapisano"
                except OSError as exc:
                    note = f"Błąd zapisu: {exc}"
            elif ch == "\x1b":
                if dirty and confirm_dialog(stdscr, "Zapisać zmiany przed wyjściem?", max_y, max_x):
                    try:
                        with open(filepath, "w", encoding="utf-8", newline="\n") as f:
                            f.write("\n".join(lines) + "\n")
                        return f"Zapisano: {os.path.basename(filepath)}"
                    except OSError as exc:
                        return f"Błąd zapisu: {exc}"
                return f"Zamknięto edytor: {os.path.basename(filepath)}"
            elif ch == curses.KEY_UP and row > 0:
                row -= 1
                col = min(col, len(lines[row]))
            elif ch == curses.KEY_DOWN and row < len(lines) - 1:
                row += 1
                col = min(col, len(lines[row]))
            elif ch == curses.KEY_LEFT:
                if col > 0:
                    col -= 1
                elif row > 0:
                    row -= 1
                    col = len(lines[row])
            elif ch == curses.KEY_RIGHT:
                if col < len(lines[row]):
                    col += 1
                elif row < len(lines) - 1:
                    row += 1
                    col = 0
            elif ch == curses.KEY_HOME:
                col = 0
            elif ch == curses.KEY_END:
                col = len(lines[row])
            elif ch in ("\n", "\r", curses.KEY_ENTER):
                # Enter: podziel wiersz w miejscu kursora (cięcie list [:col] i [col:]).
                rest = lines[row][col:]
                lines[row] = lines[row][:col]
                lines.insert(row + 1, rest)
                row += 1
                col = 0
                dirty = True
            elif ch in ("\x08", "\x7f", curses.KEY_BACKSPACE):
                # Backspace: usuń znak przed kursorem lub połącz z poprzednim wierszem.
                if col > 0:
                    lines[row] = lines[row][: col - 1] + lines[row][col:]
                    col -= 1
                    dirty = True
                elif row > 0:
                    prev_len = len(lines[row - 1])
                    lines[row - 1] += lines.pop(row)
                    row -= 1
                    col = prev_len
                    dirty = True
            elif ch == curses.KEY_DC:
                # Delete: usuń znak pod kursorem lub dołącz następny wiersz.
                if col < len(lines[row]):
                    lines[row] = lines[row][:col] + lines[row][col + 1 :]
                    dirty = True
                elif row < len(lines) - 1:
                    lines[row] += lines.pop(row + 1)
                    dirty = True
            elif ch == "\t":
                # Tab wstawia 4 spacje.
                lines[row] = lines[row][:col] + "    " + lines[row][col:]
                col += 4
                dirty = True
            elif isinstance(ch, str) and ch.isprintable():
                # Zwykły znak: wstaw go w miejscu kursora.
                lines[row] = lines[row][:col] + ch + lines[row][col:]
                col += 1
                dirty = True
    finally:
        curses.curs_set(0)
        stdscr.nodelay(True)
