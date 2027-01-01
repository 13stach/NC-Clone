**English** | [Polski](README.md)

# NC Clone

A dual-pane terminal file manager inspired by Norton Commander, written in Python.
This is an **educational** project that shows what the Python language can do.
The program interface and the code comments are in Polish.

![NC Clone - the program with the help window open](docs/images/nc_clone.png)

## Features
- two panes, sorting, filtering, pattern selection and mouse support,
- copying, moving, deleting (also to the Recycle Bin) and creating folders,
- comparing the contents of both panes,
- packing and unpacking ZIP, tar.gz and tar.xz,
- viewing text, HEX, `.pyc` bytecode and archive file lists, plus a simple UTF-8 editor,
- downloading files from a URL with pause, resume and a queue.

## Requirements
- Python 3.8 or newer
- Windows: the `windows-curses` package

## Installation and running
Download the project (**Code → Download ZIP**), unpack it and run in its folder:

```bash
pip install -r requirements.txt
python main.py
```

On Windows you can also run `nc_clone.bat`. On Linux and macOS the command is usually `python3 main.py`.

### Installation in Thonny (Windows)
1. Download and install [Thonny](https://thonny.org/).
2. Open **Tools → Manage packages…**.
3. Search for `windows-curses` and click **Install**.
4. Run `nc_clone.bat`.

## Building an EXE file (optional)
Install `pyinstaller` (the same way as `windows-curses`, or with `pip install pyinstaller`), then open a system shell, go to the project folder and run:

```bat
cd /d "E:\nc_clone"
"%LOCALAPPDATA%\Programs\Thonny\python.exe" -m PyInstaller --onefile --console --name nc_clone --hidden-import _curses --hidden-import _curses_panel main.py
```

Replace `E:\nc_clone` with your own path. The finished file will be at `dist\nc_clone.exe`.

## Main keys
| Key | Action |
|---|---|
| F1 | help |
| Tab | switch pane |
| Space / Insert | select |
| F3 / F4 | view / edit |
| F5 / F6 / F7 | copy / move / new folder |
| Delete / F8 | move to Recycle Bin / delete permanently |
| Z / U | pack / unpack |
| F9 / F10 | download from URL / queue |
| Q | quit |

## Project structure
| File | Contents |
|---|---|
| `main.py` | main loop and file operations |
| `ui.py` | panes and dialog windows |
| `editor.py` | viewer and editor |
| `downloader.py` | downloading in a separate thread |

## Notes
This program is meant for learning, so test it on copies of your files.
- The program asks for confirmation before overwriting existing files.
- Settings and the download queue are saved in your home folder (`.nc_clone_config.json`, `.nc_clone_queue.json`).

## License
MIT - see the [LICENSE](LICENSE) file.
