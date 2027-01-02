# ctypes pozwala wywoływać funkcje systemu Windows (tu: przenoszenie do Kosza).
# curses rysuje interfejs w terminalu; na Windows wymaga pakietu windows-curses.
# Pozostałe moduły to biblioteka standardowa: JSON, pliki, procesy, archiwa.
import ctypes
from ctypes import wintypes
import curses
import json
import locale
import os
import shutil
import subprocess
import tarfile
import time
import zipfile

# Własne moduły projektu: pobieranie, edytor/podgląd i rysowanie interfejsu.
from downloader import DownloadTask, load_queue
from editor import edit_file_utf8, view_file_utf8
from ui import (
    Panel,
    clip,
    confirm_dialog,
    draw_download_modal,
    draw_panel,
    drive_modal,
    help_modal,
    init_colors,
    input_unicode,
    panel_col_widths,
    queue_modal,
)

# Ustawienia regionalne systemu, aby curses poprawnie wyświetlał polskie znaki.
locale.setlocale(locale.LC_ALL, "")

CONFIG_FILE = os.path.join(os.path.expanduser("~"), ".nc_clone_config.json")
ARCHIVE_SUFFIXES = (".zip", ".tar.gz", ".tgz", ".tar.xz", ".txz")

# Górny pasek: szerokie kafelki narzędzi paneli rozłożone na całą szerokość okna
TOP_BAR_ITEMS = [
    ("D", "Dyski", ord("d")),
    ("+", "Zazn", ord("+")),
    ("-", "Odzn", ord("-")),
    ("*", "Odwr", ord("*")),
    ("/", "Filtr", ord("/")),
    ("C", "Porówn", ord("c")),
    ("Z", "Pakuj", ord("z")),
    ("U", "Rozpak", ord("u")),
    ("S", "Sortuj", ord("s")),
]

# Dolny pasek: szerokie kafelki klawiszy funkcyjnych (prefiks, etykieta, kod klawisza)
BOTTOM_BAR_ITEMS = [
    ("F1", "Pomoc", curses.KEY_F1),
    ("F3", "Podgląd", curses.KEY_F3),
    ("F4", "Edycja", curses.KEY_F4),
    ("F5", "Kopiuj", curses.KEY_F5),
    ("F6", "Przenieś", curses.KEY_F6),
    ("F7", "Katalog", curses.KEY_F7),
    ("Del", "Kosz", curses.KEY_DC),
    ("F8", "Usuń", curses.KEY_F8),
    ("F9", "Pobierz", curses.KEY_F9),
    ("F10", "Kolejka", curses.KEY_F10),
    ("Q", "Wyjdź", ord("q")),
]


def build_menu_tiles(items: list, max_x: int) -> list:
    """Dzieli całą szerokość max_x równo między kafelki paska menu."""
    count = len(items)
    if count == 0 or max_x <= 0:
        return []
    # divmod dzieli z resztą: każdy kafelek dostaje base_w znaków, a "extra" pierwszych o 1 więcej.
    base_w, extra = divmod(max_x, count)
    tiles = []
    col = 0
    for idx, (prefix, label, key_code) in enumerate(items):
        tile_w = base_w + (1 if idx < extra else 0)
        if tile_w <= 0:
            continue
        tiles.append((col, col + tile_w - 1, key_code, prefix, label))
        col += tile_w
    return tiles


def draw_menu_tiles(
    stdscr,
    row: int,
    max_x: int,
    tiles: list,
    style: str = "bottom",
    flash_btn=None,
):
    """Rysuje szerokie kafelki (ciemny prefiks + cyjanowa etykieta) na górze i na dole."""
    key_attr = curses.A_BOLD
    label_attr = curses.color_pair(7)
    flash_attr = curses.color_pair(6) | curses.A_BOLD

    # Kliknięty kafelek przez chwilę (do czasu "until") jest podświetlony na żółto.
    active_flash = None
    if flash_btn is not None:
        flash_row, _flash_start, _flash_label, until = flash_btn
        if flash_row == row and time.monotonic() < until:
            active_flash = flash_btn

    last_idx = len(tiles) - 1
    for idx, (start, end, _key_code, prefix, label) in enumerate(tiles):
        tile_w = end - start + 1
        if start >= max_x or tile_w <= 0:
            continue

        sep = 1 if (idx < last_idx and tile_w >= 4) else 0
        inner_w = tile_w - sep
        is_flashing = active_flash is not None and active_flash[1] == start

        shown_prefix = prefix[:inner_w]
        rem_w = inner_w - len(shown_prefix)
        if rem_w >= 3:
            shown_label = (" " + label)[:rem_w].ljust(rem_w)
        else:
            shown_label = label[:rem_w].ljust(rem_w)

        try:
            stdscr.addstr(
                row,
                start,
                shown_prefix,
                flash_attr if is_flashing else key_attr,
            )
            if rem_w > 0:
                stdscr.addstr(
                    row,
                    start + len(shown_prefix),
                    shown_label,
                    flash_attr if is_flashing else label_attr,
                )
            if sep:
                stdscr.addstr(row, start + inner_w, " ", curses.A_NORMAL)
        except curses.error:
            pass

    return active_flash


def run_shell_command(stdscr, command: str, cwd: str) -> str:
    """Uruchamia polecenie w powłoce systemowej w katalogu aktywnego panelu."""
    # Zapamiętaj ekran curses i oddaj terminal zwykłej powłoce.
    curses.def_prog_mode()
    curses.endwin()
    try:
        print(f"\n[{cwd}] $ {command}\n")
        # shell=True: tekst trafia do powłoki, więc działają np. potoki; cwd to katalog aktywnego panelu.
        res = subprocess.run(command, shell=True, cwd=cwd)
        input("\nNaciśnij Enter, aby wrócić do NC Clone...")
        return f"Polecenie zakończone (kod {res.returncode}): {command}"
    except OSError as exc:
        return f"Błąd uruchamiania polecenia: {exc}"
    finally:
        # Blok finally wykonuje się zawsze: przywróć tryb curses, nawet po błędzie.
        curses.reset_prog_mode()
        curses.curs_set(0)
        stdscr.nodelay(True)
        stdscr.keypad(True)


def is_supported_archive(filename: str) -> bool:
    """Sprawdza po rozszerzeniu, czy plik jest obsługiwanym archiwum."""
    return filename.lower().endswith(ARCHIVE_SUFFIXES)


def load_config() -> tuple:
    """Wczytuje ostatnie katalogi paneli lub zwraca domyślne (cwd i katalog domowy)."""
    default_left = os.getcwd()
    default_right = os.path.expanduser("~")
    if not os.path.exists(CONFIG_FILE):
        return default_left, default_right
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            # Zamień tekst JSON na słownik; brakujące lub błędne ścieżki zastępujemy domyślnymi.
            data = json.load(f)
        left_path = data.get("left_path", default_left)
        right_path = data.get("right_path", default_right)
        if not isinstance(left_path, str) or not os.path.isdir(left_path):
            left_path = default_left
        if not isinstance(right_path, str) or not os.path.isdir(right_path):
            right_path = default_right
        return left_path, right_path
    except (OSError, json.JSONDecodeError, AttributeError):
        return default_left, default_right


def save_config(left_path: str, right_path: str):
    """Zapisuje bieżące ścieżki obu paneli do pliku konfiguracyjnego JSON."""
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            # ensure_ascii=False zachowuje polskie litery, indent=2 daje czytelne wcięcia.
            json.dump(
                {
                    "left_path": os.path.abspath(left_path),
                    "right_path": os.path.abspath(right_path),
                },
                f,
                ensure_ascii=False,
                indent=2,
            )
    except OSError:
        pass


def compare_panels(left: Panel, right: Panel) -> tuple:
    """Zaznacza w obu panelach pliki brakujące lub nowsze/inne rozmiarem."""
    # Wyrażenie słownikowe: nazwa -> (rozmiar, data modyfikacji), tylko dla plików.
    left_files = {r[0]: (r[2], r[3]) for r in left.entries if not r[1] and r[0] != ".."}
    right_files = {r[0]: (r[2], r[3]) for r in right.entries if not r[1] and r[0] != ".."}

    left.selected.clear()
    right.selected.clear()
    # Tolerancja 2 s, bo różne systemy plików zapisują czas z różną dokładnością.
    tol = 2.0

    for name, (l_size, l_mtime) in left_files.items():
        if name not in right_files:
            left.selected.add(name)
        else:
            r_size, r_mtime = right_files[name]
            if l_mtime > r_mtime + tol or (abs(l_mtime - r_mtime) <= tol and l_size != r_size):
                left.selected.add(name)

    for name, (r_size, r_mtime) in right_files.items():
        if name not in left_files:
            right.selected.add(name)
        else:
            l_size, l_mtime = left_files[name]
            if r_mtime > l_mtime + tol or (abs(l_mtime - r_mtime) <= tol and r_size != l_size):
                right.selected.add(name)

    return len(left.selected), len(right.selected)


def find_conflicts(dst_dir: str, names: list) -> list:
    """Zwraca nazwy, które już istnieją w katalogu docelowym."""
    return [n for n in names if os.path.lexists(os.path.join(dst_dir, n))]


def batch_copy_or_move(src_panel: Panel, dst_panel: Panel, names: list, move: bool) -> str:
    """Kopiuje lub przenosi listę plików i katalogów między panelami."""
    done = 0
    last_err = ""
    for name in names:
        # os.path.join skleja ścieżkę zgodnie z zasadami danego systemu.
        src = os.path.join(src_panel.path, name)
        dst = os.path.join(dst_panel.path, name)
        try:
            exists = os.path.exists(dst)
            # Ten sam plik lub katalog w obu panelach: nic nie rób
            if exists and os.path.samefile(src, dst):
                continue
            src_is_dir = os.path.isdir(src) and not os.path.islink(src)
            if src_is_dir:
                real_src = os.path.realpath(src)
                if os.path.commonpath([real_src, os.path.realpath(dst)]) == real_src:
                    raise OSError("nie można skopiować katalogu do niego samego")
            if exists and os.path.isdir(src) != os.path.isdir(dst):
                raise OSError(f"'{name}': w celu jest element innego typu (plik/katalog)")

            # move przenosi; copytree kopiuje cały katalog; copy2 kopiuje plik wraz z datami.
            # Istniejące pliki są nadpisywane - wcześniej pytamy o zgodę.
            if move and src_is_dir and exists:
                # Scalanie z istniejącym katalogiem; oryginał usuwamy po udanej kopii
                shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
                shutil.rmtree(src)
            elif move:
                shutil.move(src, dst)
            elif os.path.isdir(src):
                shutil.copytree(src, dst, dirs_exist_ok=True)
            else:
                shutil.copy2(src, dst)
            done += 1
        except (OSError, ValueError) as exc:
            last_err = str(exc)
    src_panel.selected.clear()
    verb = "Przeniesiono" if move else "Skopiowano"
    if last_err:
        return f"{verb}: {done}/{len(names)} (błąd: {last_err})"
    return f"{verb}: {done}"


FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400


class _SHFILEOPSTRUCTW(ctypes.Structure):
    """Odpowiednik struktury SHFILEOPSTRUCTW z biblioteki shell32.dll."""

    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", wintypes.WORD),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", wintypes.LPVOID),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]


def move_to_trash(target_path: str):
    """Przenosi plik lub katalog do systemowego Kosza (Windows, macOS lub Linux)."""
    full = os.path.abspath(target_path)
    if os.name == "nt":
        op = _SHFILEOPSTRUCTW()
        op.wFunc = FO_DELETE
        # Windows wymaga listy ścieżek zakończonej dwoma znakami NUL.
        op.pFrom = full + "\0\0"
        op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
        # byref przekazuje strukturę przez wskaźnik, tak jak w języku C.
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
        if res != 0 or op.fAnyOperationsAborted:
            raise OSError(f"SHFileOperationW kod {res}")
        return

    # Na macOS i Linuksie Kosz to zwykły katalog, więc wystarczy tam przenieść element.
    trash_dir = (
        os.path.expanduser("~/.Trash")
        if os.path.isdir(os.path.expanduser("~/.Trash"))
        else os.path.expanduser("~/.local/share/Trash/files")
    )
    os.makedirs(trash_dir, exist_ok=True)
    base = os.path.basename(full)
    dest = os.path.join(trash_dir, base)
    if os.path.exists(dest):
        stem, ext = os.path.splitext(base)
        dest = os.path.join(trash_dir, f"{stem}_{int(time.time())}{ext}")
    shutil.move(full, dest)


def batch_delete(panel: Panel, names: list, use_trash: bool = False) -> str:
    """Usuwa wskazane elementy trwale albo przenosi je do Kosza."""
    done = 0
    last_err = ""
    for name in names:
        target = os.path.join(panel.path, name)
        try:
            if use_trash:
                move_to_trash(target)
            elif os.path.isdir(target):
                # rmtree usuwa katalog razem z całą zawartością - bezpowrotnie!
                shutil.rmtree(target)
            else:
                os.remove(target)
            done += 1
        except OSError as exc:
            last_err = str(exc)
    panel.selected.clear()
    verb = "Do Kosza" if use_trash else "Usunięto"
    if last_err:
        return f"{verb}: {done}/{len(names)} (błąd: {last_err})"
    return f"{verb}: {done}"


def archive_filename(name: str) -> str:
    """Dodaje rozszerzenie .zip, jeśli podana nazwa nie ma obsługiwanego."""
    return name if is_supported_archive(name) else name + ".zip"


def pack_archive(src_panel: Panel, dst_dir: str, names: list, archive_name: str) -> str:
    """Pakuje zaznaczone pliki i katalogi do archiwum .zip, .tar.gz lub .tar.xz."""
    archive_name = archive_filename(archive_name)
    lower = archive_name.lower()
    archive_path = os.path.join(dst_dir, archive_name)

    try:
        if lower.endswith(".zip"):
            # ZIP_DEFLATED włącza kompresję; "with" sam zamknie archiwum.
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for name in names:
                    full = os.path.join(src_panel.path, name)
                    if os.path.isdir(full):
                        # os.walk przechodzi rekurencyjnie przez wszystkie podkatalogi.
                        for root, _dirs, files in os.walk(full):
                            rel_root = os.path.relpath(root, src_panel.path)
                            if not files:
                                zf.write(root, rel_root)
                            for fname in files:
                                fpath = os.path.join(root, fname)
                                zf.write(fpath, os.path.relpath(fpath, src_panel.path))
                    elif os.path.isfile(full):
                        zf.write(full, name)
        else:
            # Tryb tarfile wybiera kompresję: xz (mniejszy plik) albo gzip (szybszy).
            mode = "w:xz" if lower.endswith((".tar.xz", ".txz")) else "w:gz"
            with tarfile.open(archive_path, mode) as tf:
                for name in names:
                    full = os.path.join(src_panel.path, name)
                    if os.path.exists(full):
                        tf.add(full, arcname=name)
        src_panel.selected.clear()
        return f"Spakowano do: {archive_name}"
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
        return f"Błąd pakowania archiwum: {exc}"


def archive_stem(filename: str) -> str:
    """Usuwa rozszerzenie archiwum (w tym podwójne .tar.gz) na potrzeby nazwy folderu."""
    lower = filename.lower()
    for suffix in ARCHIVE_SUFFIXES:
        if lower.endswith(suffix):
            return filename[: -len(suffix)] or "rozpakowane"
    return os.path.splitext(filename)[0] or "rozpakowane"


def count_unpack_conflicts(archive_path: str, dst_dir: str) -> int:
    """Liczy pliki, które rozpakowanie archiwum mogłoby nadpisać."""
    base_dir = os.path.join(dst_dir, archive_stem(os.path.basename(archive_path)))
    try:
        if archive_path.lower().endswith(".zip"):
            with zipfile.ZipFile(archive_path, "r") as zf:
                names = [m.filename for m in zf.infolist() if not m.is_dir()]
        else:
            with tarfile.open(archive_path, "r:*") as tf:
                names = [m.name for m in tf.getmembers() if not m.isdir()]
    except (OSError, zipfile.BadZipFile, tarfile.TarError):
        return 0  # błąd archiwum zgłosi właściwa funkcja rozpakowująca
    return sum(os.path.isfile(os.path.join(base_dir, n)) for n in names)


def confirm_overwrite(stdscr, count: int, max_y: int, max_x: int) -> bool:
    """Gdy coś miałoby zostać nadpisane, pyta o zgodę."""
    if not count:
        return True
    return confirm_dialog(stdscr, f"UWAGA: już istnieje: {count}. Nadpisać?", max_y, max_x)


def start_download(stdscr, max_y: int, max_x: int, url: str, dest_dir: str, filename: str = ""):
    """Tworzy i uruchamia zadanie pobierania; zwraca None, gdy użytkownik zrezygnuje."""
    task = DownloadTask(url, dest_dir, filename)
    if not confirm_overwrite(stdscr, int(os.path.exists(task.dest_path)), max_y, max_x):
        return None
    task.start()
    return task


def unpack_archive(archive_path: str, dst_dir: str) -> str:
    """Rozpakowuje archiwum do nowego podkatalogu z ochroną przed Zip Slip."""
    arch_filename = os.path.basename(archive_path)
    folder_name = archive_stem(arch_filename)
    base_dir = os.path.realpath(os.path.join(dst_dir, folder_name))
    lower = archive_path.lower()
    try:
        os.makedirs(base_dir, exist_ok=True)
        if lower.endswith(".zip"):
            with zipfile.ZipFile(archive_path, "r") as zf:
                # Ochrona przed atakiem "Zip Slip": wpis typu ../../plik nie może wyjść poza katalog docelowy.
                # Najpierw sprawdzamy wszystkie wpisy, dopiero potem rozpakowujemy.
                for member in zf.infolist():
                    target = os.path.realpath(os.path.join(base_dir, member.filename))
                    if os.path.commonpath([base_dir, target]) != base_dir:
                        return f"Przerwano — niebezpieczna ścieżka w archiwum: {member.filename}"
                zf.extractall(base_dir)
        else:
            with tarfile.open(archive_path, "r:*") as tf:
                for member in tf.getmembers():
                    # W archiwach TAR odrzucamy też dowiązania i pliki urządzeń.
                    if member.issym() or member.islnk() or member.isdev():
                        return f"Przerwano — niedozwolony typ wpisu w archiwum: {member.name}"
                    target = os.path.realpath(os.path.join(base_dir, member.name))
                    if os.path.commonpath([base_dir, target]) != base_dir:
                        return f"Przerwano — niebezpieczna ścieżka w archiwum: {member.name}"
                tf.extractall(base_dir)
        return f"Rozpakowano do: {folder_name}"
    except (OSError, zipfile.BadZipFile, tarfile.TarError, ValueError) as exc:
        return f"Błąd rozpakowywania archiwum: {exc}"


def main(stdscr):
    """Główna pętla zdarzeń dwupanelowego menedżera plików."""
    # Ukryj kursor terminala.
    curses.curs_set(0)
    # getch() nie czeka na klawisz, dzięki czemu pętla może odświeżać postęp pobierania.
    stdscr.nodelay(True)
    # Klawisze specjalne (strzałki, F1-F10) będą zwracane jako stałe curses.KEY_*.
    stdscr.keypad(True)
    # Włącz zdarzenia myszy.
    curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
    init_colors()

    # Odtwórz katalogi z poprzedniego uruchomienia i utwórz oba panele.
    left_path, right_path = load_config()
    left = Panel(left_path)
    right = Panel(right_path)
    active_idx = 0
    task = None
    flash_btn = None
    pending_count = len(load_queue())
    status_msg = f"Zapisanych w kolejce (F10): {pending_count}" if pending_count else ""

    try:
        # Główna pętla programu: 1) narysuj ekran, 2) odczytaj klawisz, 3) wykonaj polecenie.
        while True:
            # Rozmiar okna sprawdzamy w każdym obiegu, więc można je dowolnie zmieniać.
            max_y, max_x = stdscr.getmaxyx()
            # Wyczyść bufor ekranu przed rysowaniem.
            stdscr.erase()

            top_tiles = build_menu_tiles(TOP_BAR_ITEMS, max_x)
            bottom_tiles = build_menu_tiles(BOTTOM_BAR_ITEMS, max_x)
            if draw_menu_tiles(stdscr, 0, max_x, top_tiles, "top", flash_btn) is None:
                if flash_btn is not None and flash_btn[0] == 0:
                    flash_btn = None

            # "panel" to panel aktywny, "other" to drugi (cel kopiowania i pakowania).
            panel = left if active_idx == 0 else right
            other = right if active_idx == 0 else left
            half = max_x // 2
            prompt_row = max_y - 2
            status_row = max_y - 3

            reserved = 4 if status_msg else 3
            panel_h = max(6, max_y - reserved)
            draw_panel(stdscr, left, 0, 1, half, panel_h, active_idx == 0)
            draw_panel(stdscr, right, half, 1, max_x - half, panel_h, active_idx == 1)

            if status_msg:
                try:
                    stdscr.addstr(
                        status_row,
                        0,
                        clip(f" {status_msg}", max_x - 1),
                        curses.color_pair(4),
                    )
                except curses.error:
                    pass

            prompt_label = f"{panel.path}> "
            if len(prompt_label) > max_x // 2:
                prompt_label = "…" + prompt_label[-(max_x // 2 - 1) :]
            try:
                stdscr.addstr(
                    prompt_row,
                    0,
                    clip(prompt_label + "(: wpisz polecenie)", max_x - 1),
                    curses.A_NORMAL,
                )
            except curses.error:
                pass

            if draw_menu_tiles(stdscr, max_y - 1, max_x, bottom_tiles, "bottom", flash_btn) is None:
                if flash_btn is not None and flash_btn[0] == max_y - 1:
                    flash_btn = None

            # Przerwane pobieranie: zamknij okno, gdy wątek zakończy pracę
            if task is not None and task.cancelled and task.done:
                status_msg = f"Przerwano, zapisane w kolejce (F10): {task.filename}"
                task = None
                left.refresh()
                right.refresh()
                continue

            if task is not None:
                draw_download_modal(stdscr, task, max_y, max_x)

            # Dopiero refresh() pokazuje narysowany obraz na ekranie.
            stdscr.refresh()

            try:
                # Odczytaj klawisz lub zdarzenie myszy; -1 oznacza, że nic nie naciśnięto.
                key = stdscr.getch()
            except curses.error:
                key = -1

            if key == -1:
                # Krótka przerwa, aby pętla nie obciążała niepotrzebnie procesora.
                time.sleep(0.04)
                continue

            # Gdy trwa pobieranie, klawisze sterują tylko oknem postępu.
            if task is not None:
                if task.done:
                    status_msg = (
                        f"Zapisano: {task.filename}"
                        if not task.error and not task.cancelled
                        else f"Zapisano w kolejce (F10): {task.filename}"
                    )
                    task = None
                    left.refresh()
                    right.refresh()
                elif key in (ord("p"), ord("P")):
                    task.paused = not task.paused
                elif key in (curses.KEY_DC, 27):
                    task.cancelled = True
                continue

            # Obsługa myszy: paski menu, wiersz poleceń albo kliknięcie w panel.
            if key == curses.KEY_MOUSE:
                try:
                    # mx, my to kolumna i wiersz kliknięcia; bstate to bity opisujące rodzaj zdarzenia.
                    _id, mx, my, _z, bstate = curses.getmouse()
                except curses.error:
                    continue
                if my in (0, max_y - 1):
                    tiles = top_tiles if my == 0 else bottom_tiles
                    style = "top" if my == 0 else "bottom"
                    chosen = next((t for t in tiles if t[0] <= mx <= t[1]), None)
                    if chosen is None:
                        continue
                    start, _end, mapped, prefix, label = chosen
                    flash_btn = (my, start, f"{prefix}{label}", time.monotonic() + 0.18)
                    draw_menu_tiles(stdscr, my, max_x, tiles, style, flash_btn)
                    stdscr.refresh()
                    # Kliknięcie kafelka udaje naciśnięcie klawisza, więc kod poleceń jest wspólny.
                    key = mapped
                elif my == prompt_row:
                    cmd = input_unicode(stdscr, prompt_label, max_y, max_x)
                    if cmd:
                        status_msg = run_shell_command(stdscr, cmd, panel.path)
                        left.refresh()
                        right.refresh()
                    continue
                else:
                    active_idx = 0 if mx < half else 1
                    clicked_panel = left if active_idx == 0 else right
                    panel_x = 0 if active_idx == 0 else half
                    panel_w = half if active_idx == 0 else (max_x - half)
                    if my == 2:
                        name_w, size_w, _date_w = panel_col_widths(panel_w)
                        rel_x = mx - panel_x - 1
                        if 0 <= rel_x < name_w:
                            clicked_panel.set_sort("name")
                        elif name_w + 1 <= rel_x < name_w + 1 + size_w:
                            clicked_panel.set_sort("size")
                        elif rel_x >= name_w + 2 + size_w:
                            clicked_panel.set_sort("mtime")
                    elif bstate & curses.BUTTON4_PRESSED:
                        clicked_panel.cursor = max(0, clicked_panel.cursor - 3)
                    elif bstate & getattr(curses, "BUTTON5_PRESSED", 0x00200000):
                        clicked_panel.cursor = min(len(clicked_panel.entries) - 1, clicked_panel.cursor + 3)
                    elif 3 <= my <= panel_h - 1:
                        row_idx = clicked_panel.scroll + (my - 3)
                        if 0 <= row_idx < len(clicked_panel.entries):
                            clicked_panel.cursor = row_idx
                            if bstate & curses.BUTTON1_DOUBLE_CLICKED:
                                clicked_panel.enter()
                    continue

            status_msg = ""
            # Rozpoznawanie poleceń. ord() zamienia znak na jego kod liczbowy.
            if key in (ord("q"), ord("Q")):
                break
            elif key == ord(":"):
                cmd = input_unicode(stdscr, prompt_label, max_y, max_x)
                if cmd:
                    status_msg = run_shell_command(stdscr, cmd, panel.path)
                    left.refresh()
                    right.refresh()
            elif key == 27 and panel.filter_text:
                panel.set_filter("")
                status_msg = "Wyczyszczono filtr"
            elif key == 9:
                # 9 to kod klawisza TAB: 1 - active_idx przełącza 0 <-> 1.
                active_idx = 1 - active_idx
            elif key == curses.KEY_UP and panel.cursor > 0:
                panel.cursor -= 1
            elif key == curses.KEY_DOWN and panel.cursor < len(panel.entries) - 1:
                panel.cursor += 1
            elif key in (curses.KEY_IC, ord(" ")):
                # Insert lub spacja: zaznacz pozycję.
                panel.toggle_select()
            elif key == ord("*"):
                # Odwróć zaznaczenie.
                count = panel.invert_selection()
                status_msg = f"Odwrócono zaznaczenie (zaznaczono: {count})"
            elif key == ord("+"):
                # Zaznacz pliki pasujące do wzorca.
                pattern = input_unicode(stdscr, " Zaznacz wzorzec (np. *.pdf): ", max_y, max_x, "*.*")
                if pattern:
                    count = panel.apply_pattern(pattern, select=True)
                    status_msg = f"Zaznaczono dodatkowo: {count} ({pattern})"
            elif key == ord("-"):
                # Odznacz pliki pasujące do wzorca.
                pattern = input_unicode(stdscr, " Odznacz wzorzec (np. *.zip): ", max_y, max_x, "*.*")
                if pattern:
                    count = panel.apply_pattern(pattern, select=False)
                    status_msg = f"Odznaczono: {count} ({pattern})"
            elif key == ord("/"):
                # Filtrowanie listy po fragmencie nazwy.
                flt = input_unicode(stdscr, " Filtr nazwy (puste = wyczyść): ", max_y, max_x, panel.filter_text)
                if flt is not None:
                    panel.set_filter(flt)
                    status_msg = f"Filtr: '{flt}'" if flt else "Wyczyszczono filtr"
            elif key in (ord("d"), ord("D")):
                # Wybór dysku.
                chosen_drive = drive_modal(stdscr, panel.path)
                if chosen_drive and os.path.isdir(chosen_drive):
                    panel.path = os.path.abspath(chosen_drive)
                    panel.selected.clear()
                    panel.filter_text = ""
                    panel.cursor = 0
                    panel.scroll = 0
                    panel.refresh()
                    status_msg = f"Zmieniono dysk na: {chosen_drive}"
            elif key in (ord("c"), ord("C")):
                # Porównanie zawartości obu paneli.
                l_cnt, r_cnt = compare_panels(left, right)
                status_msg = f"Porównanie — nowsze/brakujące: lewy {l_cnt}, prawy {r_cnt}"
            elif key in (ord("z"), ord("Z")):
                # Pakowanie do katalogu z drugiego panelu.
                names = panel.targets()
                if names:
                    default_arch = (names[0] if len(names) == 1 else "archiwum") + ".zip"
                    arch = input_unicode(
                        stdscr,
                        " Archiwum (.zip / .tar.gz / .tar.xz): ",
                        max_y,
                        max_x,
                        default_arch,
                    )
                    exists = arch and os.path.exists(os.path.join(other.path, archive_filename(arch)))
                    if arch and confirm_overwrite(stdscr, int(bool(exists)), max_y, max_x):
                        status_msg = pack_archive(panel, other.path, names, arch)
                        other.refresh()
            elif key in (ord("u"), ord("U")):
                # Rozpakowanie archiwum spod kursora (pozycje w istniejącym folderze mogą zostać nadpisane).
                item = panel.current()
                if item and not item[1] and is_supported_archive(item[0]):
                    dest_folder = os.path.join(other.path, archive_stem(item[0]))
                    src_archive = os.path.join(panel.path, item[0])
                    if confirm_dialog(
                        stdscr, f"Rozpakować '{item[0]}' do {dest_folder}?", max_y, max_x
                    ) and confirm_overwrite(
                        stdscr, count_unpack_conflicts(src_archive, other.path), max_y, max_x
                    ):
                        status_msg = unpack_archive(src_archive, other.path)
                        other.refresh()
                else:
                    status_msg = "Zaznacz plik .zip, .tar.gz lub .tar.xz do rozpakowania"
            elif key in (ord("s"), ord("S")):
                # Zmiana kryterium sortowania.
                panel.cycle_sort()
                labels = {"name": "Nazwa", "size": "Rozmiar", "mtime": "Data"}
                dir_txt = "malejąco" if panel.sort_desc else "rosnąco"
                status_msg = f"Sortowanie: {labels[panel.sort_by]} ({dir_txt})"
            elif key in (10, 13, curses.KEY_ENTER):
                # Enter: wejście do katalogu.
                panel.enter()
            elif key == curses.KEY_F1:
                # F1: pomoc.
                help_modal(stdscr)
            elif key == curses.KEY_F3:
                # F3: podgląd pliku.
                item = panel.current()
                if item and not item[1]:
                    view_file_utf8(stdscr, os.path.join(panel.path, item[0]))
            elif key == curses.KEY_F4:
                # F4: edycja pliku.
                item = panel.current()
                if item and not item[1]:
                    status_msg = edit_file_utf8(stdscr, os.path.join(panel.path, item[0]))
                    left.refresh()
                    right.refresh()
            elif key == curses.KEY_F5:
                # F5: kopiowanie po potwierdzeniu.
                names = panel.targets()
                if names:
                    label = f"{len(names)} elem." if len(names) > 1 else f"'{names[0]}'"
                    if confirm_dialog(
                        stdscr, f"Kopiować {label} do {other.path}?", max_y, max_x
                    ) and (
                        panel.path == other.path
                        or confirm_overwrite(stdscr, len(find_conflicts(other.path, names)), max_y, max_x)
                    ):
                        status_msg = batch_copy_or_move(panel, other, names, move=False)
                        other.refresh()
            elif key == curses.KEY_F6:
                # F6: przenoszenie po potwierdzeniu.
                names = panel.targets()
                if names:
                    label = f"{len(names)} elem." if len(names) > 1 else f"'{names[0]}'"
                    if confirm_dialog(
                        stdscr, f"Przenieść {label} do {other.path}?", max_y, max_x
                    ) and (
                        panel.path == other.path
                        or confirm_overwrite(stdscr, len(find_conflicts(other.path, names)), max_y, max_x)
                    ):
                        status_msg = batch_copy_or_move(panel, other, names, move=True)
                        panel.refresh()
                        other.refresh()
            elif key == curses.KEY_F7:
                # F7: nowy katalog; exist_ok=False zgłosi błąd, jeśli już istnieje.
                dirname = input_unicode(stdscr, " Nowy katalog: ", max_y, max_x)
                if dirname:
                    try:
                        os.makedirs(os.path.join(panel.path, dirname), exist_ok=False)
                        status_msg = f"Utworzono katalog: {dirname}"
                        panel.refresh()
                    except OSError as exc:
                        status_msg = f"Nie można utworzyć katalogu: {exc}"
            elif key == curses.KEY_DC:
                # Delete: do Kosza.
                names = panel.targets()
                if names:
                    label = f"{len(names)} elem." if len(names) > 1 else f"'{names[0]}'"
                    if confirm_dialog(stdscr, f"Przenieść {label} do Kosza?", max_y, max_x):
                        status_msg = batch_delete(panel, names, use_trash=True)
                        panel.refresh()
            elif key == curses.KEY_F8:
                # F8: trwałe usunięcie.
                names = panel.targets()
                if names:
                    label = f"{len(names)} elem." if len(names) > 1 else f"'{names[0]}'"
                    if confirm_dialog(stdscr, f"Usunąć trwale {label}?", max_y, max_x):
                        status_msg = batch_delete(panel, names)
                        panel.refresh()
            elif key == curses.KEY_F9:
                # F9: nowe pobieranie w osobnym wątku.
                url = input_unicode(stdscr, " URL (wklej i Enter): ", max_y, max_x)
                if url:
                    task = start_download(stdscr, max_y, max_x, url, panel.path)
            elif key == curses.KEY_F10:
                # F10: kolejka niedokończonych pobrań.
                chosen = queue_modal(stdscr)
                if chosen:
                    task = start_download(
                        stdscr,
                        max_y,
                        max_x,
                        chosen["url"],
                        chosen["dest_dir"],
                        chosen.get("filename", ""),
                    )
    finally:
        # Zapisz ścieżki przy każdym zakończeniu pętli, także po błędzie.
        save_config(left.path, right.path)


if __name__ == "__main__":
    # wrapper inicjuje curses, wywołuje main i przywraca terminal nawet po wyjątku.
    curses.wrapper(main)
