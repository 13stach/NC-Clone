import curses
import fnmatch
import os
import shutil
import string
from datetime import datetime

from downloader import load_queue, remove_queue_entry


def format_size(size: int) -> str:
    """Formatuje rozmiar w bajtach z separatorem tysięcy w postaci spacji."""
    # Format {:,} wstawia przecinki co trzy cyfry, a replace zamienia je na spacje.
    return f"{size:,}".replace(",", " ")


def format_time(seconds: float) -> str:
    """Przelicza czas w sekundach na format GG:MM:SS (lub --:--:-- poza zakresem)."""
    if seconds <= 0 or seconds > 359999:
        return "--:--:--"
    s = int(seconds)
    # Dwa dzielenia z resztą: sekundy -> godziny, minuty, sekundy.
    h, s = divmod(s, 3600)
    m, s = divmod(s, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def clip(text: str, width: int) -> str:
    """Przycina tekst do zadanej szerokości (z wielokropkiem) albo dopełnia spacjami."""
    if width <= 0:
        return ""
    if len(text) <= width:
        return text.ljust(width)
    return text[: max(1, width - 1)] + "…" if width > 1 else text[:1]


def init_colors():
    """Rejestruje pary kolorów curses używane w panelach, paskach i oknach."""
    # Każda para kolorów to (numer, kolor tekstu, kolor tła).
    curses.start_color()
    curses.init_pair(1, curses.COLOR_WHITE, curses.COLOR_BLUE)    # Tło paneli
    curses.init_pair(2, curses.COLOR_YELLOW, curses.COLOR_BLUE)   # Nagłówki i zaznaczone
    curses.init_pair(3, curses.COLOR_WHITE, curses.COLOR_CYAN)    # Aktywny wiersz / ścieżka / wybór w oknach
    curses.init_pair(4, curses.COLOR_BLACK, curses.COLOR_WHITE)   # Okna dialogowe / paski
    curses.init_pair(5, curses.COLOR_BLUE, curses.COLOR_WHITE)    # Pasek postępu
    curses.init_pair(6, curses.COLOR_BLACK, curses.COLOR_YELLOW)  # Podświetlenie kliknięcia
    curses.init_pair(7, curses.COLOR_BLACK, curses.COLOR_CYAN)    # Etykiety kafelków menu

def panel_col_widths(w: int):
    """Wylicza szerokości kolumn (Nazwa, Rozmiar, Data) dla panelu o szerokości w."""
    date_w = 14
    size_w = 11
    # Data i rozmiar mają stałą szerokość; nazwa dostaje resztę miejsca.
    name_w = max(6, w - date_w - size_w - 4)
    return name_w, size_w, date_w


class Panel:
    """Stan i operacje pojedynczego panelu plików (lista, zaznaczenie, filtr, sortowanie)."""

    SORT_FIELDS = ("name", "size", "mtime")

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        self.entries = []
        # Zbiór (set): szybkie sprawdzanie, czy nazwa jest zaznaczona, bez duplikatów.
        self.selected = set()
        self.filter_text = ""
        self.sort_by = "name"
        self.sort_desc = False
        self.cursor = 0
        self.scroll = 0
        self.refresh()

    def set_sort(self, field: str):
        """Ustawia pole sortowania (lub odwraca kierunek) i utrzymuje kursor na tym samym pliku."""
        if self.sort_by == field:
            self.sort_desc = not self.sort_desc
        else:
            self.sort_by = field
            self.sort_desc = field in ("size", "mtime")
        cur_name = self.current()[0] if self.current() else None
        self.refresh()
        if cur_name:
            for i, row in enumerate(self.entries):
                if row[0] == cur_name:
                    self.cursor = i
                    break

    def cycle_sort(self):
        """Przełącza kolejno kryterium sortowania: nazwa -> rozmiar -> data."""
        idx = self.SORT_FIELDS.index(self.sort_by)
        self.set_sort(self.SORT_FIELDS[(idx + 1) % len(self.SORT_FIELDS)])

    def refresh(self):
        """Odczytuje zawartość katalogu z dysku, nakłada filtr i sortuje katalogi przed plikami."""
        items = []
        parent = os.path.dirname(self.path)
        if parent != self.path:
            items.append(("..", True, 0, 0.0, "►W GÓRĘ◄"))
        try:
            # scandir zwraca wpisy katalogu razem z informacjami o nich.
            with os.scandir(self.path) as it:
                raw = list(it)
        except OSError:
            raw = []

        needle = self.filter_text.lower()
        dirs, files = [], []
        for entry in raw:
            if needle and needle not in entry.name.lower():
                continue
            try:
                # stat podaje rozmiar i datę; follow_symlinks=False nie podąża za dowiązaniami.
                stat = entry.stat(follow_symlinks=False)
                is_dir = entry.is_dir(follow_symlinks=False)
                row = (
                    entry.name,
                    is_dir,
                    0 if is_dir else stat.st_size,
                    stat.st_mtime,
                    "►KATALOG◄" if is_dir else format_size(stat.st_size),
                )
                (dirs if is_dir else files).append(row)
            except OSError:
                continue

        # lambda to krótka funkcja zwracająca klucz sortowania (krotkę).
        if self.sort_by == "size":
            key_fn = lambda x: (x[2], x[0].lower())
        elif self.sort_by == "mtime":
            key_fn = lambda x: (x[3], x[0].lower())
        else:
            key_fn = lambda x: x[0].lower()

        dirs.sort(key=key_fn, reverse=self.sort_desc)
        files.sort(key=key_fn, reverse=self.sort_desc)
        # Kolejność na liście: "..", potem katalogi, potem pliki.
        self.entries = items + dirs + files

        valid_names = {row[0] for row in self.entries if row[0] != ".."}
        # &= to część wspólna zbiorów: usuń zaznaczenia plików, których już nie ma.
        self.selected &= valid_names
        self.cursor = min(self.cursor, max(0, len(self.entries) - 1))

    def current(self):
        """Zwraca wpis aktualnie wskazany przez kursor albo None."""
        return self.entries[self.cursor] if self.entries else None

    def toggle_select(self):
        """Przełącza zaznaczenie bieżącego elementu i przesuwa kursor o wiersz w dół."""
        item = self.current()
        if item and item[0] != "..":
            name = item[0]
            if name in self.selected:
                self.selected.remove(name)
            else:
                self.selected.add(name)
        if self.cursor < len(self.entries) - 1:
            self.cursor += 1

    def invert_selection(self) -> int:
        """Odwraca zaznaczenie wszystkich widocznych pozycji (z pominięciem '..')."""
        visible = {row[0] for row in self.entries if row[0] != ".."}
        # Różnica zbiorów: widoczne minus zaznaczone.
        self.selected = visible - self.selected
        return len(self.selected)

    def apply_pattern(self, pattern: str, select: bool) -> int:
        """Zaznacza lub odznacza wpisy pasujące do wzorca typu glob (np. *.pdf)."""
        pat = pattern.lower()
        changed = 0
        for row in self.entries:
            name = row[0]
            if name == "..":
                continue
            # Dopasowanie wzorców z * i ?; lower() sprawia, że wielkość liter nie ma znaczenia.
            if fnmatch.fnmatchcase(name.lower(), pat):
                if select and name not in self.selected:
                    self.selected.add(name)
                    changed += 1
                elif not select and name in self.selected:
                    self.selected.remove(name)
                    changed += 1
        return changed

    def set_filter(self, text: str):
        """Ustawia filtr podciągu nazwy i resetuje pozycję listy na początek."""
        self.filter_text = text.strip()
        self.cursor = 0
        self.scroll = 0
        self.refresh()

    def targets(self) -> list:
        """Zwraca zaznaczone elementy albo — gdy brak zaznaczenia — element pod kursorem."""
        if self.selected:
            return [row[0] for row in self.entries if row[0] in self.selected]
        item = self.current()
        if item and item[0] != "..":
            return [item[0]]
        return []

    def enter(self):
        """Wchodzi do katalogu pod kursorem (lub katalogu nadrzędnego dla '..')."""
        item = self.current()
        if not item or not item[1]:
            return
        name = item[0]
        target = os.path.dirname(self.path) if name == ".." else os.path.join(self.path, name)
        if os.path.isdir(target):
            self.path = os.path.abspath(target)
            self.selected.clear()
            self.filter_text = ""
            self.cursor = 0
            self.scroll = 0
            self.refresh()


def draw_panel(stdscr, panel: Panel, x: int, y: int, w: int, h: int, active: bool):
    """Rysuje ramkę, ścieżkę, nagłówki kolumn, listę plików i stopkę panelu."""
    if w < 32 or h < 6:
        return
    bg = curses.color_pair(1)
    hdr = curses.color_pair(2) | curses.A_BOLD
    marked = curses.color_pair(2) | curses.A_BOLD
    sel = curses.color_pair(3) | curses.A_BOLD

    name_w, size_w, date_w = panel_col_widths(w)
    arrow = "▼" if panel.sort_desc else "▲"
    name_hdr = f"Nazwa{arrow}" if panel.sort_by == "name" else "Nazwa"
    size_hdr = f"Rozmiar{arrow}" if panel.sort_by == "size" else "Rozmiar"
    date_hdr = f"Data{arrow}" if panel.sort_by == "mtime" else "Data"

    # addstr(wiersz, kolumna, tekst, styl) wypisuje tekst; ramkę tworzą znaki Unicode.
    stdscr.addstr(y, x, "╔" + "═" * (w - 2) + "╗", bg)
    suffix = f" [{panel.filter_text}]" if panel.filter_text else ""
    path_label = f" {panel.path}{suffix} "
    if len(path_label) > w - 4:
        path_label = " …" + path_label[-(w - 6) :]
    px = x + max(1, (w - len(path_label)) // 2)
    stdscr.addstr(y, px, path_label, sel if active else bg)

    header = f"║{name_hdr.center(name_w)}│{size_hdr.center(size_w)}│{date_hdr.center(date_w)}║"
    stdscr.addstr(y + 1, x, header[:w], hdr)

    list_h = h - 4
    # Przewijanie: przesuń listę tak, aby kursor zawsze był widoczny.
    if panel.cursor < panel.scroll:
        panel.scroll = panel.cursor
    elif panel.cursor >= panel.scroll + list_h:
        panel.scroll = panel.cursor - list_h + 1

    for i in range(list_h):
        row_y = y + 2 + i
        idx = panel.scroll + i
        stdscr.addstr(row_y, x, "║", bg)
        if idx < len(panel.entries):
            name, _is_dir, _size, mtime, size_str = panel.entries[idx]
            is_marked = name in panel.selected
            display_name = f"*{name}" if is_marked else name
            # Zamień znacznik czasu (sekundy od 1970 r.) na czytelną datę.
            dt = datetime.fromtimestamp(mtime).strftime("%d.%m.%y %H:%M") if mtime else ""
            line = f"{clip(display_name, name_w)}│{size_str.rjust(size_w)[:size_w]}│{dt.center(date_w)}"
            if active and idx == panel.cursor:
                attr = sel
            elif is_marked:
                attr = marked
            else:
                attr = bg
            stdscr.addstr(row_y, x + 1, line, attr)
        else:
            empty = f"{' ' * name_w}│{' ' * size_w}│{' ' * date_w}"
            stdscr.addstr(row_y, x + 1, empty, bg)
        stdscr.addstr(row_y, x + w - 1, "║", bg)

    stdscr.addstr(y + h - 2, x, "╟" + "─" * (w - 2) + "╢", bg)
    cur = panel.current()
    foot_text = f" Zaznaczono: {len(panel.selected)}" if panel.selected else (f" {cur[0]}" if cur else "")
    foot_right = f"{cur[4]} " if cur else ""
    foot = clip(foot_text, w - 2 - len(foot_right)) + foot_right
    try:
        stdscr.addstr(y + h - 1, x, "╚" + foot[: w - 2] + "╝", bg)
    except curses.error:
        pass


def draw_download_modal(stdscr, task, max_y: int, max_x: int):
    """Rysuje wyśrodkowane okno postępu aktywnego zadania pobierania."""
    w = min(76, max_x - 4)
    h = 12
    if w < 40 or max_y < h + 2:
        return
    y = (max_y - h) // 2
    x = (max_x - w) // 2
    box = curses.color_pair(4)
    bar_attr = curses.color_pair(5) | curses.A_BOLD

    for row in range(h):
        try:
            stdscr.addstr(y + row, x, " " * w, box)
        except curses.error:
            pass
    stdscr.addstr(y, x, "╔" + "═" * (w - 2) + "╗", box)
    title = " Pobieranie (wznowione) " if task.resumed_from > 0 else " Pobieranie "
    stdscr.addstr(y, x + (w - len(title)) // 2, title, box | curses.A_BOLD)
    for row in range(1, h - 1):
        stdscr.addstr(y + row, x, "║", box)
        stdscr.addstr(y + row, x + w - 1, "║", box)
    try:
        stdscr.addstr(y + h - 1, x, "╚" + "═" * (w - 2) + "╝", box)
    except curses.error:
        pass

    inner = w - 14
    stdscr.addstr(y + 2, x + 2, f"Plik:    {clip(task.filename, inner)}", box)
    stdscr.addstr(y + 3, x + 2, f"Adres:   {clip(task.url, inner)}", box)
    stdscr.addstr(y + 4, x + 2, f"Katalog: {clip(task.dest_dir, inner)}", box)

    ratio = (task.downloaded / task.total) if task.total > 0 else 0.0
    pct = min(100.0, ratio * 100.0)
    bar_w = w - 14
    # Liczba wypełnionych znaków paska postępu.
    filled = int(bar_w * min(1.0, ratio))
    stdscr.addstr(y + 6, x + 2, "█" * filled + "░" * (bar_w - filled), bar_attr)
    stdscr.addstr(y + 6, x + 3 + bar_w, f"{pct:5.1f}%", box)

    dl_gb = task.downloaded / (1024**3)
    tot_gb = task.total / (1024**3)
    # Czas do końca = pozostałe bajty / prędkość.
    rem_s = ((task.total - task.downloaded) / task.speed) if (task.speed > 0 and task.total > 0) else 0
    speed_mb = task.speed / (1024**2)

    stdscr.addstr(y + 8, x + 2, clip(f"Pobrano:   {dl_gb:.2f} GB / {tot_gb:.2f} GB", w - 4), box)
    stdscr.addstr(
        y + 9,
        x + 2,
        clip(f"Pozostało: {format_time(rem_s)}   Prędkość: {speed_mb:.1f} MB/s", w - 4),
        box,
    )
    status = "WSTRZYMANO (P)" if task.paused else "P - wstrzymaj   DEL - przerwij (zapisane w JSON)"
    if task.error:
        status = f"Błąd (w kolejce F10): {task.error}"
    elif task.done:
        status = "Zakończono — naciśnij dowolny klawisz"
    stdscr.addstr(y + 10, x + 2, clip(status.center(w - 4), w - 4), box)


def queue_modal(stdscr):
    """Wyświetla okno zapisanej kolejki pobrań (F10) i zwraca wybrany wpis do wznowienia."""
    # W oknie modalnym getch() czeka na klawisz.
    stdscr.nodelay(False)
    cursor = 0
    box = curses.color_pair(4)
    sel = curses.color_pair(3) | curses.A_BOLD

    try:
        while True:
            # Kolejkę czytamy ponownie w każdym obiegu, więc usunięcia widać od razu.
            items = load_queue()
            cursor = min(cursor, max(0, len(items) - 1))
            max_y, max_x = stdscr.getmaxyx()
            w = min(84, max_x - 4)
            h = min(16, max_y - 4)
            y = (max_y - h) // 2
            x = (max_x - w) // 2

            for row in range(h):
                try:
                    stdscr.addstr(y + row, x, " " * w, box)
                except curses.error:
                    pass
            stdscr.addstr(y, x, "╔" + "═" * (w - 2) + "╗", box)
            title = " Kolejka pobrań (JSON) "
            stdscr.addstr(y, x + (w - len(title)) // 2, title, box | curses.A_BOLD)
            for row in range(1, h - 1):
                stdscr.addstr(y + row, x, "║", box)
                stdscr.addstr(y + row, x + w - 1, "║", box)
            try:
                stdscr.addstr(y + h - 1, x, "╚" + "═" * (w - 2) + "╝", box)
            except curses.error:
                pass

            list_h = max(1, h - 4)
            if not items:
                stdscr.addstr(y + 2, x + 2, clip("Brak zapisanych pobrań w kolejce.", w - 4), box)
            else:
                for i in range(min(list_h, len(items))):
                    entry = items[i]
                    part = os.path.join(entry["dest_dir"], entry["filename"] + ".part")
                    mb = (os.path.getsize(part) / (1024**2)) if os.path.exists(part) else 0.0
                    label = f"{entry['filename']} ({mb:.1f} MB) -> {entry['dest_dir']}"
                    stdscr.addstr(y + 2 + i, x + 2, clip(label, w - 4), sel if i == cursor else box)

            hint = " ENTER Wznów | DEL Usuń wpis | ESC Zamknij "
            stdscr.addstr(y + h - 2, x + 2, clip(hint.center(w - 4), w - 4), box)
            stdscr.refresh()

            key = stdscr.getch()
            if key in (27, ord("q"), ord("Q"), curses.KEY_F10):
                return None
            elif key == curses.KEY_UP and cursor > 0:
                cursor -= 1
            elif key == curses.KEY_DOWN and cursor < len(items) - 1:
                cursor += 1
            elif key == curses.KEY_DC and items:
                entry = items[cursor]
                remove_queue_entry(entry["url"], entry["dest_dir"])
            elif key in (10, 13, curses.KEY_ENTER) and items:
                return items[cursor]
    finally:
        stdscr.nodelay(True)


def input_unicode(stdscr, prompt: str, max_y: int, max_x: int, initial: str = ""):
    """Jednowierszowe pole tekstowe na dolnym pasku z obsługą znaków Unicode (ESC anuluje)."""
    stdscr.nodelay(False)
    curses.curs_set(1)
    buf = list(initial)
    field_w = max(1, max_x - len(prompt) - 2)
    box = curses.color_pair(4)

    try:
        while True:
            visible = "".join(buf)[-field_w:]
            try:
                stdscr.addstr(max_y - 1, 0, clip(prompt + visible, max_x - 1), box)
            except curses.error:
                pass
            stdscr.move(max_y - 1, min(max_x - 2, len(prompt) + len(visible)))
            stdscr.refresh()
            try:
                # get_wch zwraca znak Unicode (str), np. "ą", albo kod klawisza specjalnego (int).
                ch = stdscr.get_wch()
            except curses.error:
                continue

            # Enter zatwierdza, ESC (\x1b) anuluje, Backspace usuwa ostatni znak.
            if ch in ("\n", "\r", curses.KEY_ENTER):
                return "".join(buf).strip()
            if ch == "\x1b":
                return None
            if ch in ("\x08", "\x7f", curses.KEY_BACKSPACE):
                if buf:
                    buf.pop()
            elif isinstance(ch, str) and ch.isprintable():
                buf.append(ch)
    finally:
        curses.curs_set(0)
        stdscr.nodelay(True)


def confirm_dialog(stdscr, message: str, max_y: int, max_x: int) -> bool:
    """Wyświetla pytanie [T/N] na dolnym pasku i zwraca True dla T/Y lub False dla N/ESC."""
    stdscr.nodelay(False)
    box = curses.color_pair(4) | curses.A_BOLD
    try:
        stdscr.addstr(max_y - 1, 0, clip(f" {message} [T/N] ", max_x - 1), box)
    except curses.error:
        pass
    stdscr.refresh()
    try:
        while True:
            try:
                ch = stdscr.get_wch()
            except curses.error:
                continue
            if isinstance(ch, str) and ch.lower() in ("t", "y"):
                return True
            if ch == "\x1b" or (isinstance(ch, str) and ch.lower() == "n"):
                return False
    finally:
        stdscr.nodelay(True)


HELP_LINES = [
    "NAWIGACJA",
    "  D / klik 'D Dyski'    Zmiana dysku w aktywnym panelu",
    "  TAB / klik w panel    Przełączanie między lewym i prawym panelem",
    "  ↑ / ↓ / kółko myszy   Poruszanie się po liście",
    "  ENTER / 2x klik       Wejście do katalogu (►W GÓRĘ◄ wraca wyżej)",
    "  S / klik w nagłówek   Sortowanie (Nazwa, Rozmiar, Data)",
    "  / i ESC               Filtrowanie po fragmencie nazwy i czyszczenie",
    "  : / klik w zachętę    Wiersz poleceń powłoki w bieżącym katalogu",
    "",
    "ZAZNACZANIE I PORÓWNYWANIE",
    "  Insert / Spacja       Zaznacz lub odznacz pozycję pod kursorem",
    "  + / -                 Zaznacz / odznacz wzorcem (np. *.pdf, *.zip)",
    "  *                     Odwróć zaznaczenie w aktywnym panelu",
    "  C                     Porównaj katalogi (nowsze i brakujące pliki)",
    "",
    "PLIKI, ARCHIWA I POBIERANIE",
    "  F1                    To okno pomocy",
    "  F3                    Podgląd UTF-8 oraz zawartości .zip / .tar.gz / .tar.xz",
    "  F4                    Edycja (EDITOR/VISUAL lub wbudowany edytor UTF-8)",
    "  F5 / F6               Kopiuj / przenieś do drugiego panelu",
    "  Delete / F8           Przenieś do Kosza / usuń trwale zaznaczone",
    "  F7                    Utwórz nowy katalog",
    "  Z / U                 Pakuj / rozpakuj (.zip, .tar.gz, .tar.xz)",
    "  F9 / F10              Pobierz z URL (wznawianie .part) / kolejka JSON",
    "  Q                     Wyjście (zapisuje ścieżki obu paneli)",
]


def help_modal(stdscr):
    """Okno pomocy z listą wszystkich skrótów (F1 lub klik w dolnym pasku)."""
    stdscr.nodelay(False)
    scroll = 0
    box = curses.color_pair(4)
    title_attr = curses.color_pair(3) | curses.A_BOLD

    try:
        while True:
            max_y, max_x = stdscr.getmaxyx()
            w = min(82, max(40, max_x - 4))
            h = min(len(HELP_LINES) + 4, max(8, max_y - 2))
            y = (max_y - h) // 2
            x = (max_x - w) // 2
            body_h = max(1, h - 4)
            scroll = max(0, min(scroll, max(0, len(HELP_LINES) - body_h)))

            for row in range(h):
                try:
                    stdscr.addstr(y + row, x, " " * w, box)
                except curses.error:
                    pass
            stdscr.addstr(y, x, "╔" + "═" * (w - 2) + "╗", box)
            title = " Pomoc — skróty klawiszowe "
            stdscr.addstr(y, x + max(1, (w - len(title)) // 2), title[: w - 2], title_attr)
            for row in range(1, h - 1):
                stdscr.addstr(y + row, x, "║", box)
                stdscr.addstr(y + row, x + w - 1, "║", box)
            try:
                stdscr.addstr(y + h - 1, x, "╚" + "═" * (w - 2) + "╝", box)
            except curses.error:
                pass

            for i in range(body_h):
                idx = scroll + i
                text = HELP_LINES[idx] if idx < len(HELP_LINES) else ""
                stdscr.addstr(y + 1 + i, x + 2, clip(text, w - 4), box)

            hint = " ↑/↓ Przewiń | F1 / ESC / ENTER / Q Zamknij "
            stdscr.addstr(y + h - 2, x + 2, clip(hint.center(w - 4), w - 4), box)
            stdscr.refresh()

            key = stdscr.getch()
            if key in (27, 10, 13, curses.KEY_ENTER, ord("q"), ord("Q"), curses.KEY_F1):
                break
            elif key == curses.KEY_UP:
                scroll -= 1
            elif key == curses.KEY_DOWN:
                scroll += 1
    finally:
        stdscr.nodelay(True)


def format_drive_row(drive_path: str) -> str:
    """Formatuje wiersz dysku z wolnym i całkowitym miejscem w GB."""
    try:
        usage = shutil.disk_usage(drive_path)
        free_gb = usage.free / (1024**3)
        total_gb = usage.total / (1024**3)
        return f" {drive_path:<6} {free_gb:6.1f} GB wolne / {total_gb:6.1f} GB"
    except OSError:
        return f" {drive_path:<6} niedostępny"


def list_drives() -> list:
    """Zwraca listę dostępnych dysków (Windows: C:\\, D:\\...; inne systemy: /)."""
    if os.name == "nt":
        drives = []
        # Sprawdź po kolei litery od A: do Z:.
        for letter in string.ascii_uppercase:
            root = f"{letter}:\\"
            if os.path.exists(root):
                drives.append(root)
        return drives or [os.path.splitdrive(os.getcwd())[0] + "\\"]
    mounts = ["/"]
    for base in ("/mnt", "/media", "/Volumes"):
        if os.path.isdir(base):
            try:
                for entry in sorted(os.scandir(base), key=lambda e: e.name.lower()):
                    if entry.is_dir():
                        mounts.append(entry.path)
            except OSError:
                pass
    return mounts


def drive_modal(stdscr, current_path: str):
    """Okno wyboru dysku dla aktywnego panelu (D, klik w 'D Dyski' lub mysz w oknie)."""
    drives = list_drives()
    labels = [format_drive_row(drv) for drv in drives]
    cur_root = os.path.splitdrive(os.path.abspath(current_path))[0].upper() + "\\"
    cursor = drives.index(cur_root) if cur_root in drives else 0
    stdscr.nodelay(False)
    box = curses.color_pair(4)
    sel = curses.color_pair(3) | curses.A_BOLD

    try:
        while True:
            max_y, max_x = stdscr.getmaxyx()
            w = min(52, max(34, max_x - 4))
            h = min(len(drives) + 5, max(7, max_y - 4))
            y = (max_y - h) // 2
            x = (max_x - w) // 2

            for row in range(h):
                try:
                    stdscr.addstr(y + row, x, " " * w, box)
                except curses.error:
                    pass
            stdscr.addstr(y, x, "╔" + "═" * (w - 2) + "╗", box)
            title = " Wybierz dysk "
            stdscr.addstr(y, x + max(1, (w - len(title)) // 2), title[: w - 2], sel)
            for row in range(1, h - 1):
                stdscr.addstr(y + row, x, "║", box)
                stdscr.addstr(y + row, x + w - 1, "║", box)
            try:
                stdscr.addstr(y + h - 1, x, "╚" + "═" * (w - 2) + "╝", box)
            except curses.error:
                pass

            list_h = max(1, h - 4)
            # Pierwszy widoczny dysk, gdy lista nie mieści się w oknie.
            start_idx = max(0, min(cursor - list_h + 1, max(0, len(drives) - list_h)))
            visible_count = min(list_h, len(drives) - start_idx)
            for i in range(visible_count):
                idx = start_idx + i
                stdscr.addstr(
                    y + 2 + i,
                    x + 2,
                    clip(labels[idx], w - 4),
                    sel if idx == cursor else box,
                )

            hint = " ENTER / Klik Wybierz | ESC Zamknij "
            stdscr.addstr(y + h - 2, x + 2, clip(hint.center(w - 4), w - 4), box)
            stdscr.refresh()

            key = stdscr.getch()
            if key == curses.KEY_MOUSE:
                try:
                    _id, mx, my, _z, bstate = curses.getmouse()
                except curses.error:
                    continue
                if not (x <= mx < x + w and y <= my < y + h):
                    if bstate & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED):
                        return None
                    continue
                if bstate & curses.BUTTON4_PRESSED and cursor > 0:
                    cursor -= 1
                elif bstate & getattr(curses, "BUTTON5_PRESSED", 0x00200000) and cursor < len(drives) - 1:
                    cursor += 1
                elif y + 2 <= my < y + 2 + visible_count and x + 1 <= mx < x + w - 1:
                    clicked_idx = start_idx + (my - (y + 2))
                    if bstate & curses.BUTTON1_DOUBLE_CLICKED:
                        return drives[clicked_idx]
                    if bstate & (curses.BUTTON1_CLICKED | curses.BUTTON1_RELEASED):
                        if clicked_idx == cursor:
                            return drives[clicked_idx]
                        cursor = clicked_idx
            elif key in (27, ord("q"), ord("Q")):
                return None
            elif key == curses.KEY_UP and cursor > 0:
                cursor -= 1
            elif key == curses.KEY_DOWN and cursor < len(drives) - 1:
                cursor += 1
            elif key in (10, 13, curses.KEY_ENTER):
                return drives[cursor]
    finally:
        stdscr.nodelay(True)
