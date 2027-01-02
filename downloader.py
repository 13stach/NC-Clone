# threading pozwala pobierać w tle, a urllib obsługuje HTTP bez dodatkowych pakietów.
import json
import os
import threading
import time
import urllib.error
import urllib.request

# Ścieżka do pliku JSON przechowującego kolejkę pobrań w katalogu domowym użytkownika
QUEUE_FILE = os.path.join(os.path.expanduser("~"), ".nc_clone_queue.json")


def load_queue() -> list:
    # Jeśli plik kolejki nie istnieje, zwróć pustą listę
    if not os.path.exists(QUEUE_FILE):
        return []
    try:
        with open(QUEUE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Upewnij się, że odczytana zawartość jest listą
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        # W razie błędu odczytu lub uszkodzonego pliku JSON zacznij od pustej kolejki
        return []


def save_queue(items: list):
    try:
        with open(QUEUE_FILE, "w", encoding="utf-8") as f:
            # Zapisz listę z polskimi znakami (ensure_ascii=False) i wcięciami
            json.dump(items, f, ensure_ascii=False, indent=2)
    except OSError:
        # Cicho ignoruj błędy zapisu na dysk
        pass


def upsert_queue_entry(url: str, dest_dir: str, filename: str):
    """Aktualizuje istniejący wpis w kolejce albo dodaje nowy."""
    items = load_queue()
    for entry in items:
        if entry.get("url") == url and entry.get("dest_dir") == dest_dir:
            entry["filename"] = filename
            save_queue(items)
            return
    items.append({"url": url, "dest_dir": dest_dir, "filename": filename})
    save_queue(items)


def remove_queue_entry(url: str, dest_dir: str):
    """Usuwa z kolejki wpis pasujący do adresu URL i katalogu docelowego."""
    items = [
        e
        for e in load_queue()
        if not (e.get("url") == url and e.get("dest_dir") == dest_dir)
    ]
    save_queue(items)


class DownloadTask:
    def __init__(self, url: str, dest_dir: str, filename: str = ""):
        self.url = url.strip()
        self.dest_dir = os.path.abspath(dest_dir)
        # Wyznacz nazwę pliku z parametru, ze ścieżki URL (bez query string) albo użyj domyślnej
        self.filename = (
            filename
            or os.path.basename(self.url.split("?")[0])
            or "plik.bin"
        )
        self.dest_path = os.path.join(self.dest_dir, self.filename)
        # Tymczasowy plik częściowy używany do wznawiania pobierania
        self.part_path = self.dest_path + ".part"

        # Sprawdź, ile bajtów pobrano już wcześniej
        self.downloaded = (
            os.path.getsize(self.part_path)
            if os.path.exists(self.part_path)
            else 0
        )
        self.resumed_from = self.downloaded
        self.total = 0
        self.speed = 0.0  # Prędkość w bajtach na sekundę

        # Flagi sterujące stanem zadania
        self.paused = False
        self.cancelled = False
        self.done = False
        self.error = None

        # Wątek roboczy w trybie daemon (zamknie się razem z głównym programem)
        # target to funkcja, którą wątek wykona po wywołaniu start().
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        """Tworzy katalog docelowy, zapisuje zadanie w kolejce i uruchamia wątek."""
        os.makedirs(self.dest_dir, exist_ok=True)
        upsert_queue_entry(self.url, self.dest_dir, self.filename)
        self._thread.start()

    def _run(self):
        # Liczniki używane wyłącznie w bieżącej sesji do obliczania średniej prędkości
        session_bytes = 0
        active_time = 0.0

        try:
            headers = {"User-Agent": "NCClone/8.0"}
            existing = (
                os.path.getsize(self.part_path)
                if os.path.exists(self.part_path)
                else 0
            )
            # Jeśli istnieje plik .part, poproś serwer o brakującą część pliku
            if existing > 0:
                headers["Range"] = f"bytes={existing}-"

            # Przygotuj zapytanie HTTP z nagłówkami.
            req = urllib.request.Request(self.url, headers=headers)
            try:
                # Wyślij zapytanie; po 20 s bez odpowiedzi zgłoś błąd.
                resp = urllib.request.urlopen(req, timeout=20)
            except urllib.error.HTTPError as exc:
                # Kod 416 (Range Not Satisfiable) przy istniejącym pliku .part oznacza,
                # że cały plik został już wcześniej pobrany
                if exc.code == 416 and existing > 0:
                    # os.replace zmienia nazwę i nadpisuje istniejący plik docelowy.
                    os.replace(self.part_path, self.dest_path)
                    remove_queue_entry(self.url, self.dest_dir)
                    self.downloaded = existing
                    self.total = existing
                    self.done = True
                    return
                raise

            with resp:
                status = getattr(resp, "status", 200)
                content_len = int(resp.headers.get("Content-Length") or 0)

                # Kod 206 (Partial Content) potwierdza, że serwer obsługuje wznawianie
                if status == 206 and existing > 0:
                    mode = "ab"  # Dopisywanie do istniejącego pliku .part
                    self.downloaded = existing
                    self.resumed_from = existing
                    # Odczytaj pełny rozmiar z nagłówka Content-Range (np. "bytes 100-199/500")
                    content_range = resp.headers.get("Content-Range", "")
                    if (
                        "/" in content_range
                        and content_range.rsplit("/", 1)[1].isdigit()
                    ):
                        self.total = int(content_range.rsplit("/", 1)[1])
                    else:
                        self.total = existing + content_len
                else:
                    # Serwer wysyła plik od początku — nadpisz plik .part
                    mode = "wb"
                    self.downloaded = 0
                    self.resumed_from = 0
                    self.total = content_len

                # Zegar monotoniczny jest odporny na zmiany czasu systemowego
                last_tick = time.monotonic()
                with open(self.part_path, mode) as out:
                    while not self.cancelled:
                        if self.paused:
                            time.sleep(0.1)
                            # Resetuj punkt odniesienia, aby czas pauzy nie zaniżał prędkości
                            last_tick = time.monotonic()
                            continue

                        # Czytaj dane porcjami po 64 KiB
                        chunk = resp.read(65536)
                        now = time.monotonic()
                        active_time += max(0.0, now - last_tick)
                        last_tick = now

                        if not chunk:
                            break

                        out.write(chunk)
                        out.flush()
                        self.downloaded += len(chunk)
                        session_bytes += len(chunk)

                        # Aktualizuj prędkość po krótkim rozruchu, aby uniknąć skoków na starcie
                        if active_time > 0.05:
                            self.speed = session_bytes / active_time

            # Serwer mógł zerwać połączenie przed końcem: plik .part i wpis w kolejce zostają
            if not self.cancelled and self.total > 0 and self.downloaded < self.total:
                raise OSError(f"Połączenie przerwane ({self.downloaded} z {self.total} B)")

            # Po poprawnym zakończeniu zmień nazwę z .part na docelową i usuń wpis z kolejki
            if not self.cancelled:
                os.replace(self.part_path, self.dest_path)
                remove_queue_entry(self.url, self.dest_dir)
        except Exception as exc:
            self.error = str(exc)
        finally:
            # Wątek zawsze zgłasza koniec pracy (sukces, błąd lub przerwanie)
            self.done = True
