"""Entry point for the packaged macOS application and its command line.

Imports stay light: tkinter is only imported when a window is actually needed,
so the pure helpers can be tested without Tk or a display, and the workers can
run before any Tk import.
"""

import contextlib
import importlib
import io
import os
import queue
import sys
import threading
from datetime import datetime
from pathlib import Path


PROJECT_TYPES = {'.flp', '.fst', '.zip'}

# Tk defers a launch-time OpenDocument AppleEvent by ~900 ms (500 ms timer plus
# retries); the review window waits a little longer so a cold drop stays silent.
IDLE_MS = 1100

WORKERS = {
    '--vst3-worker': 'vst3',
    '--clap-worker': 'clap',
    '--au-worker': 'au',
}

WORKER_FUNCTIONS = {
    'vst3': ('preset_transfer', 'worker'),
    'clap': ('clap_probe', 'clap_worker'),
    'au': ('au_probe', 'au_worker'),
}

CLI_COMMANDS = {
    'inspect', 'inventory', 'scan', 'coverage', 'plan', 'relink', 'convert',
    'export-saturn', 'export-vst3',
}

SINGLE_FLAGS = {
    '--version': 'version',
    '--licenses': 'licenses',
    '--help': 'help',
    '-h': 'help',
    '--self-test': 'self_test',
    '--menu': 'menu',
}


def _version():
    from pluginconverter import VERSION

    return VERSION


def window_title():
    return f'pluginconverter {_version()}'


def save_label(kinds=()):
    """Button label for the ticked row kinds (convert, relink, linked, blocked)."""
    selected = {str(kind) for kind in (kinds or ())}
    if not selected or 'convert' in selected:
        return 'Convert and save copy'
    if 'relink' in selected:
        return 'Repair paths and save copy'
    return 'Save copy'


def folder_command(folder):
    """Command that opens a folder, or None when the platform uses os.startfile."""
    folder = str(folder)
    if sys.platform == 'darwin':
        return ['/usr/bin/open', folder]
    if sys.platform == 'win32':
        return None
    return ['xdg-open', folder]


def drop_log_path():
    """Per-user drop log; never a file beside the project."""
    if sys.platform == 'darwin':
        return Path.home() / 'Library' / 'Logs' / 'pluginconverter' / 'drop.log'
    return Path.home() / '.pluginconverter' / 'drop.log'


def resource_path(name):
    """Locate a bundled data file (sys._MEIPASS first, then near the executable)."""
    candidates = []
    meipass = getattr(sys, '_MEIPASS', None)
    if meipass:
        candidates.append(Path(meipass) / name)
    if getattr(sys, 'frozen', False):
        executable = Path(sys.executable).resolve().parent
        candidates.extend((
            executable / name,
            executable.parent / 'Resources' / name,
            executable.parent / 'Frameworks' / name,
        ))
    candidates.append(Path(__file__).resolve().parent / name)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:
            continue
    return candidates[0]


def drop_arguments(argv):
    """Project paths from argv, ignoring Finder's -psn_* process serial number."""
    return [Path(str(arg)) for arg in argv if arg and not str(arg).startswith('-')]


def classify_paths(paths):
    """Split dropped paths into FLP/FST/ZIP projects and rejections with reasons.

    Returns ``(valid, rejected)`` where ``rejected`` items are
    ``{'path': Path, 'reason': 'missing' | 'folder' | 'unsupported'}``.
    Duplicate valid paths are collapsed.
    """
    valid, rejected = [], []
    seen = set()
    for item in paths:
        try:
            path = Path(item).expanduser()
            if path.is_dir():
                reason = 'folder'
            elif path.suffix.lower() not in PROJECT_TYPES:
                reason = 'unsupported'
            elif not path.is_file():
                reason = 'missing'
            else:
                reason = None
            key = os.path.normcase(os.path.abspath(str(path)))
        except (OSError, ValueError, TypeError):
            path, reason, key = item, 'unsupported', None
        if reason is not None:
            rejected.append({'path': path, 'reason': reason})
        elif key not in seen:
            seen.add(key)
            valid.append(path)
    return valid, rejected


def classify_argv(argv):
    """Decide what a command line or AppleEvent means without touching Tk."""
    args = [str(arg) for arg in argv if not str(arg).startswith('-psn_')]
    if not args:
        return {'action': 'idle', 'payload': None}
    if len(args) == 1 and args[0] in WORKERS:
        return {'action': 'worker', 'payload': WORKERS[args[0]]}
    if len(args) == 1 and args[0] in SINGLE_FLAGS:
        return {'action': SINGLE_FLAGS[args[0]], 'payload': None}
    if args[0] in WORKERS or args[0] in SINGLE_FLAGS:
        return {'action': 'error', 'payload': f'{args[0]} does not take arguments.'}
    if args[0] == '--gui':
        rest = args[1:]
        if not rest:
            return {'action': 'gui', 'payload': None}
        if len(rest) == 1 and not rest[0].startswith('-'):
            return {'action': 'gui', 'payload': Path(rest[0])}
        return {'action': 'error', 'payload': f'Unexpected arguments for --gui: {" ".join(rest)}'}
    if args[0] in CLI_COMMANDS:
        return {'action': 'cli', 'payload': args}
    flags = [arg for arg in args if arg.startswith('-')]
    if flags:
        return {'action': 'error', 'payload': f'Unknown option: {flags[0]}'}
    return {'action': 'drop', 'payload': [Path(arg) for arg in args]}


class QueueState:
    """Dropped projects waiting to be converted, deduplicated by absolute path.

    A path stays registered while it is pending or current, so the same project
    dropped twice is converted once; once finished it can be dropped again.
    """

    def __init__(self):
        self._pending = []
        self._keys = set()
        self.current = None
        self._current_key = None

    @staticmethod
    def _key(path):
        return os.path.normcase(os.path.abspath(str(path)))

    def add(self, path):
        path = Path(path)
        key = self._key(path)
        if key in self._keys:
            return False
        self._keys.add(key)
        self._pending.append(path)
        return True

    def next(self):
        if not self._pending:
            self.current = None
            self._current_key = None
            return None
        path = self._pending.pop(0)
        self.current = path
        self._current_key = self._key(path)
        return path

    def finish(self, path=None):
        """Release the current project (optionally only when it matches path)."""
        if self.current is None:
            return False
        if path is not None and self._key(path) != self._current_key:
            return False
        self._keys.discard(self._current_key)
        self.current = None
        self._current_key = None
        return True

    def pending(self):
        return list(self._pending)

    def __len__(self):
        return len(self._pending)

    def __bool__(self):
        return bool(self._pending)


class DropMode:
    """Decide what an OpenDocument drop does relative to the review window.

    The flags (window_exists, project_loaded, window_touched) are updated by the
    Tk layer; the decisions themselves are pure so they can be unit tested.
    Repeated drops of the same project while it is active are duplicates.
    """

    def __init__(self):
        self.window_exists = False
        self.project_loaded = False
        self.window_touched = False
        self.drop_seen = False
        self._active = set()

    @staticmethod
    def _key(path):
        return os.path.normcase(os.path.abspath(str(path)))

    def finish_drop(self, path):
        """Allow the same path to be dropped again after its conversion ended."""
        self._active.discard(self._key(path))

    def on_open_document(self, path=None):
        self.drop_seen = True
        if path is not None:
            key = self._key(path)
            if key in self._active:
                return 'duplicate'
            self._active.add(key)
        if not self.window_exists:
            return 'silent_no_window'
        if self.project_loaded:
            return 'background_silent'
        if not self.window_touched:
            return 'close_window_and_silent'
        return 'background_silent'

    def show_if_idle(self):
        """'silent' when a drop already arrived, otherwise 'window'."""
        return 'silent' if self.drop_seen else 'window'

    def reset_window(self):
        self.window_exists = False
        self.project_loaded = False
        self.window_touched = False


def self_test_text():
    return f'self-test ok {_version()}'


def self_test():
    """Import Tk without creating a root or window; return the report line."""
    import tkinter  # noqa: F401  (module import only)

    return self_test_text()


def _timestamp():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _missing_lines(receipt):
    names = []
    groups = receipt.get('missing')
    if isinstance(groups, list):
        for item in groups:
            if isinstance(item, dict):
                name = item.get('name') or item.get('source_plugin')
                if name:
                    names.append(str(name))
            elif item:
                names.append(str(item))
    if not names:
        for item in receipt.get('instances') or ():
            if not isinstance(item, dict):
                continue
            if item.get('outcome') not in ('unresolved', 'skipped'):
                continue
            if item.get('installed_formats'):
                continue
            name = item.get('source_plugin') or item.get('name')
            if name:
                names.append(str(name))
    names = list(dict.fromkeys(names))
    count = receipt.get('missing_count')
    if not isinstance(count, int):
        count = len(names)
    if not count and not names:
        return []
    lines = [f'Missing plugins: {count}']
    lines.extend(f'  {name}' for name in names[:20])
    if len(names) > 20:
        lines.append(f'  ... and {len(names) - 20} more')
    return lines


def _skipped_lines(receipt):
    lines = []
    for skip in receipt.get('skipped') or ():
        if not isinstance(skip, dict):
            continue
        name = skip.get('name') or skip.get('source_plugin') or 'Unknown plugin'
        fmt = skip.get('format') or skip.get('source_format') or ''
        reason = skip.get('reason') or 'not converted'
        label = f'{name} ({fmt})' if fmt else f'{name}'
        lines.append(f'  Skipped: {label} unchanged. {reason}')
    return lines


class DropRunner:
    """Convert dropped projects without dialogs, appending a block to the drop log."""

    def __init__(self, log_path=None, port_module=None, clock=None):
        self.log_path = Path(log_path) if log_path is not None else drop_log_path()
        self._port = port_module
        self._clock = clock or _timestamp
        self._lock = threading.Lock()

    def _module(self):
        if self._port is None:
            import pluginconverter

            self._port = pluginconverter
        return self._port

    def _append(self, lines):
        text = '\n'.join(str(line) for line in lines).rstrip('\n') + '\n'
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self._lock:
                with self.log_path.open('a', encoding='utf-8') as stream:
                    stream.write(text)
        except OSError:
            pass

    def note(self, text):
        """Append a timestamped one-line note (unsupported or missing files)."""
        self._append([f'[{self._clock()}] {text}'])

    def convert(self, path):
        """Convert one project silently. Returns (ok, status_message); never raises."""
        path = Path(path)
        captured = io.StringIO()
        copy = None
        missing, skipped = [], []
        try:
            with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
                print(f'{path.name}  |  Scanning this PC for installed plugins...', flush=True)
                port = self._module()
                catalog = port.scan_local()
                receipt = port.relink_project(
                    path, catalog, None, convert=True, try_installed=True,
                    repair_paths=True, target_format='auto', output_auto=True)
            copy = receipt.get('copy') or receipt.get('output')
            missing = _missing_lines(receipt)
            skipped = _skipped_lines(receipt)
            if copy:
                ok = True
                message = f'Saved {Path(copy).name}'
            else:
                ok = True
                message = 'No compatible changes. No copy created.'
        except Exception as error:  # logged only; never a dialog
            ok = False
            message = f'FAILED: {error}'
        lines = [f'[{self._clock()}] {path}']
        body = captured.getvalue().rstrip('\n')
        if body:
            lines.append(body)
        lines.extend(missing)
        lines.extend(skipped)
        if ok:
            if copy:
                lines.append(f'Saved {copy}')
            else:
                lines.append('No compatible changes. No copy created.')
            lines.append('OK')
        else:
            lines.append(message)
        self._append(lines)
        return ok, message

    def run(self, paths):
        """Convert paths in order; True only when every conversion succeeded."""
        ok = True
        for path in paths:
            result = self.convert(path)[0]
            ok = ok and result
        return ok


def _emit(text, *, error=False):
    """Write a line safely: stdout/stderr may be None in a windowed app."""
    stream = sys.stderr if error else sys.stdout
    if stream is None:
        return
    text = str(text)
    if not text.endswith('\n'):
        text += '\n'
    try:
        stream.write(text)
        try:
            stream.flush()
        except (OSError, ValueError):
            pass
    except UnicodeEncodeError:
        encoding = getattr(stream, 'encoding', None) or 'utf-8'
        try:
            stream.write(text.encode(encoding, 'backslashreplace').decode(encoding, 'replace'))
        except (OSError, ValueError):
            pass
    except (OSError, ValueError):
        pass


@contextlib.contextmanager
def _streams():
    """Give subprocess-free code real streams when a windowed app has none."""
    saved = (sys.stdout, sys.stderr)
    fallback = None
    if sys.stdout is None or sys.stderr is None:
        try:
            fallback = open(os.devnull, 'w', encoding='utf-8')
        except OSError:
            fallback = None
        if fallback is not None:
            if sys.stdout is None:
                sys.stdout = fallback
            if sys.stderr is None:
                sys.stderr = fallback
    try:
        yield
    finally:
        sys.stdout, sys.stderr = saved
        if fallback is not None:
            try:
                fallback.close()
            except OSError:
                pass


def app_help_lines():
    return [
        'pluginconverter desktop app',
        'macOS app: drop .flp, .fst or .zip on the app icon or pass paths; --gui [project] opens '
        'the review window; --menu opens the text menu.',
        '  pluginconverter --gui [PROJECT]   Open the review window, optionally with a project',
        '  pluginconverter PROJECT ...       Convert dropped FLP, FST or ZIP projects silently, then exit',
        '  pluginconverter --menu            Text menu in a terminal',
        '  pluginconverter --version         Print the version',
        '  pluginconverter --licenses        Print the bundled third-party notices',
        '  pluginconverter --self-test       Check that Tk can be imported without opening a window',
        '  Drop a project on the app icon to convert it silently. The log is at',
        f'  {drop_log_path()}',
        '',
        'CLI commands:',
    ]


def license_text():
    """Bundled THIRD-PARTY.txt contents, or a freshly assembled copy in a source checkout."""
    path = resource_path('THIRD-PARTY.txt')
    try:
        if path.is_file():
            return path.read_text(encoding='utf-8')
    except (OSError, UnicodeDecodeError):
        pass
    if not getattr(sys, 'frozen', False):
        try:
            from build_macos import notices_text

            return notices_text()
        except Exception:
            return None
    return None


def _run_worker(kind):
    module_name, function_name = WORKER_FUNCTIONS[kind]
    try:
        module = importlib.import_module(module_name)
        function = getattr(module, function_name)
    except (ImportError, AttributeError) as error:
        _emit(f'pluginconverter: the {kind} worker is unavailable: {error}', error=True)
        return 2
    try:
        result = function()
    except KeyboardInterrupt:
        return 1
    except Exception as error:
        _emit(f'pluginconverter: {error}', error=True)
        return 2
    return int(result or 0) if isinstance(result, int) else 0


def _run_port(argv):
    import pluginconverter as port

    with _streams():
        try:
            result = port.main(list(argv))
        except SystemExit as exit_error:
            code = exit_error.code
            if code is None:
                return 0
            if isinstance(code, int):
                return code
            _emit(str(code), error=True)
            return 1
        except KeyboardInterrupt:
            _emit('\nCancelled.', error=True)
            return 1
        except EOFError:
            return 0
        except (OSError, ValueError, RuntimeError, ImportError) as error:
            _emit(f'pluginconverter: {error}', error=True)
            return 2
    return int(result or 0) if isinstance(result, int) else 0


def _help():
    result = 0
    with _streams():
        try:
            import pluginconverter as port
        except ImportError as error:
            _emit(f'pluginconverter: {error}', error=True)
            return 2
        try:
            port.main(['--help'])
        except SystemExit as exit_error:
            code = exit_error.code
            if code is None:
                code = 0
            result = code if isinstance(code, int) else 1
        except (EOFError, KeyboardInterrupt):
            result = 0
    for line in app_help_lines():
        _emit(line)
    return int(result or 0)


def _run_menu():
    try:
        import windows_console
    except ImportError as error:
        _emit(f'pluginconverter: the text menu is unavailable: {error}', error=True)
        return 2
    with _streams():
        try:
            return int(windows_console.menu() or 0)
        except EOFError:
            return 0
        except KeyboardInterrupt:
            _emit('\nCancelled.', error=True)
            return 1
        except Exception as error:
            _emit(f'pluginconverter: {error}', error=True)
            return 2


def _drop_argv(paths):
    valid, rejected = classify_paths(paths)
    runner = DropRunner()
    ok = True
    for entry in rejected:
        runner.note(f"Unsupported or missing file ({entry['reason']}): {entry['path']}")
        ok = False
    for path in valid:
        converted = runner.convert(path)[0]
        ok = converted and ok
    return 0 if ok else 2


class _TkSession:
    """Hidden-root Tk controller: AppleEvents, silent drops and the review window."""

    def __init__(self, root, tk):
        self.root = root
        self.tk = tk
        self.mode = DropMode()
        self.pending_drops = QueueState()
        self.buffer = []
        self.drain_scheduled = False
        self.window = None
        self.app = None
        self.gui = None
        self.gui_theme = None
        self.touched = False
        self.runner = DropRunner()
        self.results = queue.Queue()
        self.worker = None
        self.closed = False

    # -- AppleEvents ------------------------------------------------------

    def install_apple_events(self):
        root = self.root
        root.createcommand('::pc_odoc', self._on_open_document)
        root.createcommand('::pc_reopen', self._on_reopen)
        root.createcommand('::pc_quit', self._on_quit)
        root.tk.eval('proc ::tk::mac::OpenDocument {args} {::pc_odoc {*}$args}')
        root.tk.eval('proc ::tk::mac::OpenDocuments {args} {::pc_odoc {*}$args}')
        root.tk.eval('proc ::tk::mac::ReopenApplication {args} {::pc_reopen}')
        root.tk.eval('proc ::tk::mac::Quit {args} {::pc_quit}')

    def _on_open_document(self, *paths):
        self.buffer.extend(str(path) for path in paths if str(path))
        self.mode.drop_seen = True
        if not self.drain_scheduled:
            self.drain_scheduled = True
            try:
                self.root.after(0, self._drain)
            except self.tk.TclError:
                self.drain_scheduled = False

    def _on_reopen(self, *_args):
        if self.window is not None:
            self._present()
        elif not self.mode.drop_seen and not self.closed:
            self.show_window(None)

    def _on_quit(self, *_args):
        self.request_quit()

    # -- review window ----------------------------------------------------

    def show_if_idle(self):
        if self.mode.drop_seen or self.window is not None or self.closed:
            return
        self.show_window(None)

    def show_window(self, project):
        if self.closed or self.window is not None:
            if self.window is not None:
                self._present()
            return
        window = self.tk.Toplevel(self.root)
        try:
            window.withdraw()
        except self.tk.TclError:
            pass
        self.window = window
        self.touched = False
        self.mode.window_exists = True
        self.mode.window_touched = False
        if project is not None:
            self.mode.project_loaded = True
        try:
            if self.gui_theme is not None:
                self.gui_theme.apply(window)
        except Exception:
            pass
        try:
            app = self.gui.App(window, project=project)
        except Exception as error:
            self._drop_window()
            _emit(f'pluginconverter: the review window failed to start: {error}', error=True)
            self.request_quit(force=True)
            return
        self.app = app
        try:
            window.protocol('WM_DELETE_WINDOW', self._window_close)
        except self.tk.TclError:
            pass
        for sequence in ('<ButtonPress>', '<KeyPress>', '<KeyRelease>', '<MouseWheel>',
                         '<Button-4>', '<Button-5>'):
            try:
                window.bind(sequence, self._on_window_activity, add='+')
            except self.tk.TclError:
                pass
        self._present()

    def _present(self):
        window = self.window
        if window is None:
            return
        try:
            window.deiconify()
            window.lift()
            window.focus_force()
        except self.tk.TclError:
            pass

    def _on_window_activity(self, _event=None):
        self.touched = True
        self.mode.window_touched = True

    def _drop_window(self):
        window, app = self.window, self.app
        self.window = None
        self.app = None
        self.touched = False
        self.mode.window_exists = False
        self.mode.project_loaded = False
        self.mode.window_touched = False
        if app is not None:
            try:
                app.closed = True
                app.busy = False
            except Exception:
                pass
        if window is not None:
            try:
                window.destroy()
            except self.tk.TclError:
                pass

    # -- drops ------------------------------------------------------------

    def _sync_mode(self):
        self.mode.window_exists = self.window is not None
        if self.window is None:
            self.mode.project_loaded = False
            self.mode.window_touched = False
        else:
            self.mode.project_loaded = self.mode.project_loaded or bool(getattr(self.app, 'project', None))
            self.mode.window_touched = bool(self.touched)

    def _drain(self):
        self.drain_scheduled = False
        batch, self.buffer = self.buffer, []
        if not batch or self.closed:
            return
        valid, rejected = classify_paths(batch)
        for entry in rejected:
            self.runner.note(f"Unsupported or missing file ({entry['reason']}): {entry['path']}")
        if not valid:
            return
        self._sync_mode()
        action = None
        for path in valid:
            verdict = self.mode.on_open_document(path)
            if verdict == 'duplicate':
                continue
            if action is None:
                action = verdict
            self.pending_drops.add(path)
        if action is None:
            return
        if action == 'close_window_and_silent' and self.window is not None:
            self._drop_window()
        self._start_worker()

    def _start_worker(self):
        if self.worker is not None or self.closed:
            return
        self.worker = threading.Thread(target=self._work, name='pluginconverter-drop', daemon=True)
        self.worker.start()
        try:
            self.root.after(120, self._poll)
        except self.tk.TclError:
            pass

    def _work(self):
        while True:
            path = self.pending_drops.next()
            if path is None:
                break
            try:
                ok, message = self.runner.convert(path)
            except Exception as error:
                ok, message = False, f'FAILED: {error}'
            finally:
                self.pending_drops.finish(path)
            self.results.put((path, ok, message))
        self.results.put((None, True, ''))

    def _poll(self):
        if self.closed:
            return
        try:
            path, ok, message = self.results.get_nowait()
        except queue.Empty:
            self._schedule_poll()
            return
        if path is None:
            self.worker = None
            if len(self.pending_drops):
                self._start_worker()
            elif self.window is None:
                self._finish_silent()
            return
        self.mode.finish_drop(path)
        self._report(path, ok, message)
        self._schedule_poll()

    def _schedule_poll(self):
        if self.worker is None or self.closed:
            return
        try:
            self.root.after(120, self._poll)
        except self.tk.TclError:
            pass

    def _report(self, path, ok, message):
        if self.app is None:
            return
        try:
            self.app.status_var.set(f'{Path(path).name}: {message}')
        except Exception:
            pass

    def _finish_silent(self):
        if self.window is None and not self.buffer and len(self.pending_drops) == 0:
            self.request_quit(force=True)

    # -- quitting ---------------------------------------------------------

    def _busy(self):
        return bool((self.app is not None and getattr(self.app, 'busy', False))
                    or self.worker is not None or len(self.pending_drops))

    def request_quit(self, *, force=False):
        if self.closed:
            return
        if not force and self._busy():
            from tkinter import messagebox

            parent = self.window if self.window is not None else self.root
            try:
                if not messagebox.askokcancel(
                        'Quit while busy',
                        'A new copy is still being written. Quit anyway? The original project is never modified.',
                        parent=parent):
                    return
            except Exception:
                pass
        self._quit_now()

    def _window_close(self):
        self.request_quit()

    def _quit_now(self):
        if self.closed:
            return
        self.closed = True
        self.mode.window_exists = False
        try:
            self.root.destroy()
        except Exception:
            pass


def _tk_session(initial_project=None):
    """Run the Tk review window. Returns an exit code, or None when Tk cannot start."""
    try:
        import tkinter as tk
    except ImportError:
        return None
    try:
        root = tk.Tk()
    except tk.TclError:
        return None
    root.withdraw()
    session = _TkSession(root, tk)
    try:
        session.install_apple_events()
    except tk.TclError as error:
        try:
            root.destroy()
        except Exception:
            pass
        _emit(f'pluginconverter: AppleEvent setup failed: {error}', error=True)
        return 2
    try:
        import gui
    except ImportError as error:
        try:
            root.destroy()
        except Exception:
            pass
        _emit(f'pluginconverter: the desktop interface is unavailable: {error}', error=True)
        return 2
    try:
        import gui_theme
    except ImportError:
        gui_theme = None
    session.gui = gui
    session.gui_theme = gui_theme
    try:
        if initial_project is not None:
            root.after(0, lambda: session.show_window(initial_project))
        else:
            root.after(IDLE_MS, session.show_if_idle)
    except tk.TclError:
        pass
    try:
        root.mainloop()
    except KeyboardInterrupt:
        session._quit_now()
    except EOFError:
        pass
    finally:
        session.closed = True
    return 0


def run(argv=None):
    raw = list(sys.argv[1:] if argv is None else argv)
    decision = classify_argv(raw)
    action, payload = decision['action'], decision['payload']

    if action == 'worker':
        return _run_worker(payload)
    if action == 'version':
        _emit(f'pluginconverter {_version()}')
        return 0
    if action == 'licenses':
        text = license_text()
        if text is None:
            _emit('pluginconverter: bundled license notices were not found.', error=True)
            return 2
        _emit(text)
        return 0
    if action == 'help':
        return _help()
    if action == 'self_test':
        try:
            _emit(self_test())
        except ImportError as error:
            _emit(f'pluginconverter: Tk is unavailable: {error}', error=True)
            return 2
        return 0
    if action == 'menu':
        return _run_menu()
    if action == 'error':
        _emit(f'pluginconverter: {payload}', error=True)
        _emit('Try pluginconverter --help for usage.', error=True)
        return 2
    if action == 'cli':
        return _run_port(payload)
    if action == 'drop':
        return _drop_argv(payload)
    if action == 'gui':
        if sys.platform == 'darwin':
            result = _tk_session(payload)
            if result is None:
                _emit('pluginconverter: the desktop interface is unavailable (Tk could not start).', error=True)
                return 2
            return result
        try:
            import gui
        except ImportError as error:
            _emit(f'pluginconverter: the desktop interface is unavailable: {error}', error=True)
            return 2
        try:
            result = gui.run(payload)
        except Exception as error:
            _emit(f'pluginconverter: {error}', error=True)
            return 2
        if result is None:
            _emit('pluginconverter: the desktop interface is unavailable (Tk could not start).', error=True)
            return 2
        return int(result or 0)
    if action == 'idle':
        if sys.platform == 'darwin':
            result = _tk_session(None)
            if result is None:
                _emit('pluginconverter: the desktop interface is unavailable (Tk could not start).', error=True)
                return 2
            return result
        return _help()
    _emit(f'pluginconverter: unknown action {action!r}', error=True)
    return 2


def main(argv=None):
    return run(argv)


if __name__ == '__main__':
    raise SystemExit(main())
