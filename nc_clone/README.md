# NC Clone

Dwupanelowy menedżer plików w terminalu, wzorowany na programie Norton Commander, napisany w Pythonie.
Czynnie wspomagała ten proces AI;)
Projekt ma charakter **edukacyjny**: pokazuje możliwości języka Python. Kod zawiera komentarze po polsku.

![NC Clone - widok programu z oknem pomocy](docs/images/nc_clone.png)

## Funkcje
- dwa panele, sortowanie, filtrowanie i zaznaczanie wzorcem, obsługa myszy,
- kopiowanie, przenoszenie, usuwanie (także do Kosza), tworzenie katalogów,
- porównywanie zawartości paneli,
- pakowanie i rozpakowywanie ZIP, tar.gz i tar.xz,
- podgląd tekstu, HEX, bajtkodu `.pyc` i listy plików w archiwum, prosty edytor UTF-8,
- pobieranie plików z adresu URL z pauzą, wznawianiem i kolejką.

## Wymagania
- Python 3.3 lub nowszy
- Windows: pakiet `windows-curses`

## Instalacja i uruchomienie
Pobierz projekt (**Code → Download ZIP**), rozpakuj go, w folderze wpisz:

```bash
pip install -r requirements.txt
python main.py
```
lub wypakuj w Windows np. na dysk E:/nc_clone.
W systemie Windows można też uruchomić z `nc_clone.bat`. W Linuksie i macOS zwykle używa się polecenia `python3 main.py`.

### Instalacja Thonny (Windows)
1. Pobierz i zainstaluj [Thonny](https://thonny.org/).
2. Otwórz **Narzędzia → Zarządzaj pakietami…** (*Tools → Manage packages…*).
3. Wyszukaj `windows-curses` i kliknij **Zainstaluj**.
4. Uruchom `nc_clone.bat` i możesz podziwiać co potrafi Python.

## Budowanie pliku EXE (opcjonalnie)
Zainstaluj `pyinstaller` (tak jak `windows-curses` lub poleceniem `pip install pyinstaller`), a następnie w oknie powłoki systemowej przejdź do folderu projektu:

cd /d "E:\nc_clone"  

i uruchom:

"%LOCALAPPDATA%\Programs\Thonny\python.exe" -m PyInstaller --onefile --console --name nc_clone --hidden-import _curses --hidden-import _curses_panel main.py
```
Gotowy plik znajdziesz w `dist\nc_clone.exe`, będzie się uruchamiał w Terminalu.

## Najważniejsze klawisze
| Klawisz | Działanie |
|---|---|
| F1 | pomoc |
| Tab | zmiana panelu |
| Spacja / Insert | zaznaczanie |
| F3 / F4 | podgląd / edycja |
| F5 / F6 / F7 | kopiuj / przenieś / nowy katalog |
| Delete / F8 | do Kosza / usuń trwale |
| Z / U | pakuj / rozpakuj |
| F9 / F10 | pobierz z URL / kolejka |
| Q | wyjście |

## Budowa projektu
| Plik | Zawartość |
|---|---|
| `main.py` | pętla główna i operacje na plikach |
| `ui.py` | panele i okna dialogowe |
| `editor.py` | podgląd i edytor |
| `downloader.py` | pobieranie w osobnym wątku |

## Uwagi
To program do nauki, więc testuj go na kopiach plików, dokłądaj własne polecenia, baw się do znudzenia;)
- Przed nadpisaniem istniejących plików program prosi o potwierdzenie.
- Ustawienia i kolejka są zapisywane w katalogu domowym (`.nc_clone_config.json`, `.nc_clone_queue.json`).

## Licencja
MIT - szczegóły w pliku [LICENSE](LICENSE).
