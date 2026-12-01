"""Everything that differs between Windows, macOS and Linux lives here."""

from __future__ import annotations

import os
import pathlib
import subprocess
import sys
from typing import List, Optional

from . import PLUGIN_NAME

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def platform_name() -> str:
    if IS_WINDOWS:
        return "windows"
    if IS_MAC:
        return "macos"
    return "linux"


# ---------------------------------------------------------------- file lock


class FileLock:
    """Non-blocking exclusive lock on a file (msvcrt on Windows, fcntl elsewhere)."""

    def __init__(self, path: pathlib.Path) -> None:
        self.path = path
        self._fh = None

    def try_acquire(self) -> bool:
        fh = open(self.path, "a+")
        try:
            if IS_WINDOWS:
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.close()
            return False
        self._fh = fh
        return True

    def release(self) -> None:
        fh, self._fh = self._fh, None
        if fh is None:
            return
        try:
            if IS_WINDOWS:
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            fh.close()


# ---------------------------------------------------------------- secrets


def _win_target(name: str) -> str:
    return f"{PLUGIN_NAME}:{name}"


if IS_WINDOWS:
    import ctypes
    from ctypes import wintypes

    class _CREDENTIALW(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", wintypes.FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi32.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), wintypes.DWORD]
    _advapi32.CredWriteW.restype = wintypes.BOOL
    _advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    _advapi32.CredReadW.restype = wintypes.BOOL
    _advapi32.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    _advapi32.CredDeleteW.restype = wintypes.BOOL
    _advapi32.CredFree.argtypes = [ctypes.c_void_p]
    _CRED_TYPE_GENERIC = 1
    _CRED_PERSIST_LOCAL_MACHINE = 2
    _ERROR_NOT_FOUND = 1168


def _file_backend() -> bool:
    """FUT_SECRET_BACKEND=file keeps tests away from the real keychain."""
    return os.environ.get("FUT_SECRET_BACKEND") == "file"


def set_secret(name: str, value: str) -> None:
    if _file_backend():
        path = _secret_file(name)
        path.write_text(value, encoding="utf-8")
        return
    if IS_WINDOWS:
        blob = value.encode("utf-8")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = _CREDENTIALW()
        cred.Type = _CRED_TYPE_GENERIC
        cred.TargetName = _win_target(name)
        cred.CredentialBlobSize = len(blob)
        cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
        cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = PLUGIN_NAME
        if not _advapi32.CredWriteW(ctypes.byref(cred), 0):
            raise OSError(ctypes.get_last_error(), "CredWriteW failed")
        return
    if IS_MAC:
        subprocess.run(
            ["security", "add-generic-password", "-U", "-s", PLUGIN_NAME, "-a", name, "-w", value],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
        )
        return
    path = _secret_file(name)
    path.write_text(value, encoding="utf-8")
    os.chmod(str(path), 0o600)


def get_secret(name: str) -> Optional[str]:
    if _file_backend():
        path = _secret_file(name)
        return path.read_text(encoding="utf-8").strip() if path.is_file() else None
    if IS_WINDOWS:
        pcred = ctypes.POINTER(_CREDENTIALW)()
        if not _advapi32.CredReadW(_win_target(name), _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
            return None
        try:
            cred = pcred.contents
            size = int(cred.CredentialBlobSize)
            raw = bytes(bytearray(cred.CredentialBlob[i] for i in range(size)))
            return raw.decode("utf-8")
        finally:
            _advapi32.CredFree(pcred)
    if IS_MAC:
        proc = subprocess.run(
            ["security", "find-generic-password", "-s", PLUGIN_NAME, "-a", name, "-w"],
            capture_output=True,
            text=True,
        )
        return proc.stdout.strip() if proc.returncode == 0 else None
    path = _secret_file(name)
    return path.read_text(encoding="utf-8").strip() if path.is_file() else None


def delete_secret(name: str) -> None:
    if _file_backend():
        path = _secret_file(name)
        if path.is_file():
            path.unlink()
        return
    if IS_WINDOWS:
        _advapi32.CredDeleteW(_win_target(name), _CRED_TYPE_GENERIC, 0)
        return
    if IS_MAC:
        subprocess.run(
            ["security", "delete-generic-password", "-s", PLUGIN_NAME, "-a", name],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return
    path = _secret_file(name)
    if path.is_file():
        path.unlink()


def _secret_file(name: str) -> pathlib.Path:
    from .config import data_dir

    return data_dir() / f"secret_{name}.txt"


# ---------------------------------------------------------------- processes


def spawn_detached(args: List[str], env: Optional[dict] = None) -> None:
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
        "env": env,
    }
    if IS_WINDOWS:
        detached_process = 0x00000008
        new_process_group = 0x00000200
        no_window = 0x08000000
        kwargs["creationflags"] = detached_process | new_process_group | no_window
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(args, **kwargs)


def is_store_stub(executable: str) -> bool:
    """True for the Microsoft Store 'python' placeholder under WindowsApps."""
    return IS_WINDOWS and "\\windowsapps\\" in executable.lower()


def windowless_python(executable: str) -> str:
    """pythonw.exe next to python.exe, so scheduled runs never flash a console."""
    if IS_WINDOWS:
        candidate = pathlib.Path(executable).with_name("pythonw.exe")
        if candidate.is_file():
            return str(candidate)
    return executable


# ---------------------------------------------------------------- scheduled sync

TASK_NAME = "FamilyUltraTrackerSync"
LAUNCHD_LABEL = "com.family-ultra-tracker.sync"


def _launchd_plist() -> pathlib.Path:
    return pathlib.Path.home() / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"


def install_schedule(python: str, script: str, hours: int = 2) -> str:
    """Run `sync --quiet` every few hours even when nobody chats (heartbeat + catch-up)."""
    if IS_WINDOWS:
        command = subprocess.list2cmdline([windowless_python(python), script, "sync", "--quiet"])
        subprocess.run(
            ["schtasks", "/Create", "/F", "/SC", "HOURLY", "/MO", str(hours), "/TN", TASK_NAME, "/TR", command],
            check=True,
            capture_output=True,
        )
        return f"Windows 任务计划：{TASK_NAME}（每 {hours} 小时）"
    if IS_MAC:
        plist = _launchd_plist()
        plist.parent.mkdir(parents=True, exist_ok=True)
        args = "".join(f"<string>{_xml(a)}</string>" for a in (python, script, "sync", "--quiet"))
        plist.write_text(
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
            '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
            '<plist version="1.0"><dict>'
            f"<key>Label</key><string>{LAUNCHD_LABEL}</string>"
            f"<key>ProgramArguments</key><array>{args}</array>"
            f"<key>StartInterval</key><integer>{hours * 3600}</integer>"
            "<key>RunAtLoad</key><false/>"
            "</dict></plist>\n",
            encoding="utf-8",
        )
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        subprocess.run(["launchctl", "load", "-w", str(plist)], check=True, capture_output=True)
        return f"launchd：{LAUNCHD_LABEL}（每 {hours} 小时）"
    return f"Linux 未自动设置定时任务，可加 cron：0 */{hours} * * * {python} {script} sync --quiet"


def remove_schedule() -> None:
    if IS_WINDOWS:
        subprocess.run(["schtasks", "/Delete", "/F", "/TN", TASK_NAME], capture_output=True)
    elif IS_MAC:
        plist = _launchd_plist()
        subprocess.run(["launchctl", "unload", str(plist)], capture_output=True)
        if plist.is_file():
            plist.unlink()


def schedule_installed() -> bool:
    if IS_WINDOWS:
        return subprocess.run(["schtasks", "/Query", "/TN", TASK_NAME], capture_output=True).returncode == 0
    if IS_MAC:
        return _launchd_plist().is_file()
    return False


def _xml(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
