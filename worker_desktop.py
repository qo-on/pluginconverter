"""Run a worker process on a private Windows desktop so plugin windows stay off screen.

On Windows, frozen builds create a private desktop and start the worker there with
STARTUPINFO.lpDesktop, inheritable stdio handles, CREATE_NO_WINDOW and an explicit
UTF-16LE environment block. The child is killed after the timeout.

This is a display convenience, not a security boundary: the worker runs with the same
user token as the converter. Failures raise so callers skip the plugin instance; there
is no visible-window fallback. Non-Windows and non-frozen Windows builds fall back to
subprocess.run (with CREATE_NO_WINDOW on Windows).
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import uuid


CREATE_NO_WINDOW = 0x08000000
CREATE_UNICODE_ENVIRONMENT = 0x00000400
STARTF_USESHOWWINDOW = 0x00000001
STARTF_USESTDHANDLES = 0x00000100
SW_HIDE = 0
DESKTOP_ALL_ACCESS = 0x000F01FF
WAIT_OBJECT_0 = 0x00000000
WAIT_TIMEOUT = 0x00000102


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [
        ('cb', ctypes.c_ulong),
        ('lpReserved', ctypes.c_wchar_p),
        ('lpDesktop', ctypes.c_wchar_p),
        ('lpTitle', ctypes.c_wchar_p),
        ('dwX', ctypes.c_ulong),
        ('dwY', ctypes.c_ulong),
        ('dwXSize', ctypes.c_ulong),
        ('dwYSize', ctypes.c_ulong),
        ('dwXCountChars', ctypes.c_ulong),
        ('dwYCountChars', ctypes.c_ulong),
        ('dwFillAttribute', ctypes.c_ulong),
        ('dwFlags', ctypes.c_ulong),
        ('wShowWindow', ctypes.c_ushort),
        ('cbReserved2', ctypes.c_ushort),
        ('lpReserved2', ctypes.c_void_p),
        ('hStdInput', ctypes.c_void_p),
        ('hStdOutput', ctypes.c_void_p),
        ('hStdError', ctypes.c_void_p),
    ]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [
        ('hProcess', ctypes.c_void_p),
        ('hThread', ctypes.c_void_p),
        ('dwProcessId', ctypes.c_ulong),
        ('dwThreadId', ctypes.c_ulong),
    ]


def desktop_name():
    """Return a unique ASCII desktop name for one worker process."""
    return f'pluginconverter-worker-{os.getpid()}-{uuid.uuid4().hex[:12]}'


def environment_block(env=None):
    """Encode an environment mapping as a NUL-terminated UTF-16LE block."""
    values = os.environ if env is None else env
    entries = []
    for key, value in values.items():
        key = str(key)
        value = str(value)
        if not key or '=' in key or '\0' in key or '\0' in value:
            raise ValueError('Invalid environment variable name or value')
        entries.append(f'{key}={value}')
    entries.sort(key=lambda entry: entry.split('=', 1)[0].casefold())
    block = ''.join(entry + '\0' for entry in entries) + '\0'
    return block.encode('utf-16-le')


def split_env_block(block):
    """Decode a UTF-16LE environment block into a name-to-value mapping."""
    text = block if isinstance(block, str) else bytes(block).decode('utf-16-le')
    result = {}
    for entry in text.split('\0'):
        if not entry:
            continue
        key, separator, value = entry.partition('=')
        if separator and key:
            result[key] = value
    return result


def launch_parameters(command, *, env=None, cwd=None, timeout=20, desktop=None):
    """Build the CreateProcessW parameters without calling any Windows API."""
    if isinstance(command, (str, os.PathLike)):
        args = [os.fspath(command)]
    else:
        args = [os.fspath(part) for part in command]
    if not args or any(not part or '\0' in part for part in args):
        raise ValueError('command must contain at least one non-empty argument without NUL characters')
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0:
        raise ValueError('timeout must be a positive number of seconds')
    timeout_ms = int(timeout * 1000)
    if timeout_ms <= 0:
        raise ValueError('timeout must be at least one millisecond')
    name = desktop_name() if desktop is None else str(desktop)
    if not name or '\\' in name or any(ord(char) < 32 for char in name):
        raise ValueError('desktop must be a non-empty desktop name without backslashes')
    return {
        'application_name': args[0],
        'command_line': subprocess.list2cmdline(args),
        'desktop': name,
        'desktop_name': 'WinSta0\\' + name,
        'creation_flags': CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT,
        'startup_flags': STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW,
        'show_window': SW_HIDE,
        'env_block': environment_block(env),
        'cwd': None if cwd is None else os.fspath(cwd),
        'timeout_ms': timeout_ms,
    }


def _win_error(action, code):
    try:
        detail = ctypes.FormatError(code).strip()
    except Exception:
        detail = ''
    return RuntimeError(f'{action} failed (WinError {code})' + (f': {detail}' if detail else ''))


def _run_isolated_windows(command, *, stdin, stdout, stderr, env, cwd, timeout):
    import msvcrt

    desktop = desktop_name()
    params = launch_parameters(command, env=env, cwd=cwd, timeout=timeout, desktop=desktop)
    user32 = ctypes.WinDLL('user32', use_last_error=True)
    kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
    user32.CreateDesktopW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                                      ctypes.c_ulong, ctypes.c_ulong, ctypes.c_void_p]
    user32.CreateDesktopW.restype = ctypes.c_void_p
    user32.CloseDesktop.argtypes = [ctypes.c_void_p]
    user32.CloseDesktop.restype = ctypes.c_int
    kernel32.CreateProcessW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p,
                                        ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p, ctypes.c_wchar_p,
                                        ctypes.POINTER(STARTUPINFOW), ctypes.POINTER(PROCESS_INFORMATION)]
    kernel32.CreateProcessW.restype = ctypes.c_int
    kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    kernel32.WaitForSingleObject.restype = ctypes.c_ulong
    kernel32.GetExitCodeProcess.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
    kernel32.GetExitCodeProcess.restype = ctypes.c_int
    kernel32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint]
    kernel32.TerminateProcess.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    handles = []
    opened = []
    pi = PROCESS_INFORMATION()
    desktop_handle = None
    try:
        desktop_handle = user32.CreateDesktopW(desktop, None, None, 0, DESKTOP_ALL_ACCESS, None)
        if not desktop_handle:
            raise _win_error('CreateDesktopW', ctypes.get_last_error())

        def prepare(stream, mode):
            if stream is None:
                return None
            if stream == subprocess.DEVNULL:
                stream = open(os.devnull, mode, buffering=0)
                opened.append(stream)
            elif not isinstance(stream, int) and not hasattr(stream, 'fileno'):
                raise ValueError('Worker stdio must be file objects, subprocess.DEVNULL or None')
            handle = stream if isinstance(stream, int) else msvcrt.get_osfhandle(stream.fileno())
            if handle is None or handle < 0:
                raise ValueError('Worker stdio handle is unavailable')
            if not any(existing == handle for existing, _ in handles):
                previous = os.get_handle_inheritable(handle)
                handles.append((handle, previous))
                os.set_handle_inheritable(handle, True)
            return handle

        startup = STARTUPINFOW()
        startup.cb = ctypes.sizeof(STARTUPINFOW)
        startup.lpDesktop = params['desktop_name']
        startup.dwFlags = params['startup_flags']
        startup.wShowWindow = params['show_window']
        startup.hStdInput = prepare(stdin, 'rb')
        startup.hStdOutput = prepare(stdout, 'wb')
        startup.hStdError = prepare(stderr, 'wb')

        env_data = params['env_block']
        env_buffer = ctypes.create_string_buffer(env_data, len(env_data))
        command_buffer = ctypes.create_unicode_buffer(params['command_line'])
        created = kernel32.CreateProcessW(
            params['application_name'], command_buffer, None, None, True,
            params['creation_flags'], ctypes.cast(env_buffer, ctypes.c_void_p),
            params['cwd'], ctypes.byref(startup), ctypes.byref(pi))
        if not created:
            raise _win_error('CreateProcessW', ctypes.get_last_error())

        waited = kernel32.WaitForSingleObject(pi.hProcess, params['timeout_ms'])
        if waited == WAIT_TIMEOUT:
            kernel32.TerminateProcess(pi.hProcess, 1)
            kernel32.WaitForSingleObject(pi.hProcess, 5000)
            raise subprocess.TimeoutExpired(command, timeout)
        if waited != WAIT_OBJECT_0:
            code = ctypes.get_last_error()
            kernel32.TerminateProcess(pi.hProcess, 1)
            kernel32.WaitForSingleObject(pi.hProcess, 5000)
            raise _win_error('WaitForSingleObject', code)
        exit_code = ctypes.c_ulong()
        if not kernel32.GetExitCodeProcess(pi.hProcess, ctypes.byref(exit_code)):
            raise _win_error('GetExitCodeProcess', ctypes.get_last_error())
        return int(exit_code.value)
    finally:
        for handle, previous in handles:
            try:
                os.set_handle_inheritable(handle, previous)
            except OSError:
                continue
        for stream in opened:
            try:
                stream.close()
            except OSError:
                pass
        if pi.hThread:
            kernel32.CloseHandle(pi.hThread)
        if pi.hProcess:
            kernel32.CloseHandle(pi.hProcess)
        if desktop_handle:
            user32.CloseDesktop(desktop_handle)


def run_isolated(command, *, stdin=None, stdout=None, stderr=subprocess.DEVNULL, env=None, cwd=None, timeout=20):
    """Run a worker without showing its windows and return its exit code.

    Raises subprocess.TimeoutExpired after killing the worker, and OSError or
    RuntimeError when the worker cannot be launched or waited on. Callers skip the
    plugin instance on such a failure; never retry in a visible window.
    """
    if sys.platform == 'win32' and getattr(sys, 'frozen', False):
        return _run_isolated_windows(command, stdin=stdin, stdout=stdout, stderr=stderr,
                                     env=env, cwd=cwd, timeout=timeout)
    options = dict(stdin=stdin, stdout=stdout, stderr=stderr, env=env, cwd=cwd, timeout=timeout)
    if sys.platform == 'win32':
        options['creationflags'] = CREATE_NO_WINDOW
    return subprocess.run(command, **options).returncode