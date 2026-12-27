"""Windows: find cards, and read and write them without the memory cache.

Everything here works without administrator rights.
"""
import ctypes, os, re, shutil, struct
from ctypes import wintypes as w

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
k.CreateFileW.restype = w.HANDLE
k.CloseHandle.argtypes = [w.HANDLE]
k.DeviceIoControl.argtypes = [w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, w.LPVOID, w.DWORD,
                              ctypes.POINTER(w.DWORD), w.LPVOID]
k.ReadFile.argtypes = k.WriteFile.argtypes = [w.HANDLE, w.LPVOID, w.DWORD, ctypes.POINTER(w.DWORD), w.LPVOID]
k.SetFilePointerEx.argtypes = [w.HANDLE, ctypes.c_longlong, w.LPVOID, w.DWORD]
k.FlushFileBuffers.argtypes = [w.HANDLE]
k.GetDriveTypeW.argtypes = [w.LPCWSTR]
k.SetFileAttributesW.argtypes = [w.LPCWSTR, w.DWORD]
k.GetVolumeInformationW.argtypes = [w.LPCWSTR, w.LPWSTR, w.DWORD, w.LPVOID, w.LPVOID,
                                    ctypes.POINTER(w.DWORD), w.LPWSTR, w.DWORD]
k.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
k.SetThreadExecutionState.argtypes = [w.DWORD]
k.SetErrorMode(1)               # no "please insert a disk" pop-ups for empty readers

INVALID = w.HANDLE(-1).value
READ, WRITE = 0x80000000, 0x40000000
NO_BUFFERING, WRITE_THROUGH = 0x20000000, 0x80000000
REMOVABLE, FIXED = 2, 3
USB, SD, MMC, VIRTUAL, FILE_BACKED = 7, 12, 13, 14, 15
WRITE_PROTECT, ACCESS_DENIED = 19, 5


def fail():
    raise ctypes.WinError(ctypes.get_last_error())


def ioctl(handle, code, data=b"", size=1024):
    """Returns the reply, or None with the reason in get_last_error()."""
    out, n = ctypes.create_string_buffer(size), w.DWORD()
    ok = k.DeviceIoControl(handle, code, data or None, len(data), out, size, ctypes.byref(n), None)
    return out.raw[:n.value] if ok else None


def device(letter):
    """(bus type, size in bytes, writable) of the disk behind a drive letter."""
    h = k.CreateFileW(rf"\\.\{letter}:", 0, 3, None, 3, 0, None)
    if h == INVALID:
        return None, 0, True
    try:
        d = ioctl(h, 0x2D1400, bytes(12))       # IOCTL_STORAGE_QUERY_PROPERTY
        g = ioctl(h, 0x700A0)                   # IOCTL_DISK_GET_DRIVE_GEOMETRY_EX
        locked = ioctl(h, 0x70024) is None and ctypes.get_last_error() == WRITE_PROTECT
        return (struct.unpack_from("<I", d, 28)[0] if d and len(d) >= 32 else None,
                struct.unpack_from("<q", g, 24)[0] if g and len(g) >= 32 else 0, not locked)
    finally:
        k.CloseHandle(h)


def list_cards(include_images=False):
    cards, mask = [], k.GetLogicalDrives()
    system = os.environ.get("SystemDrive", "C:")[0].upper()
    for n in range(26):
        letter = chr(65 + n)
        root = letter + ":\\"
        if not mask >> n & 1 or letter == system:
            continue
        kind = k.GetDriveTypeW(root)
        if kind not in (REMOVABLE, FIXED):
            continue
        bus, size, writable = device(letter)
        image = bus in (VIRTUAL, FILE_BACKED)
        if image and not include_images:
            continue
        if not image and kind != REMOVABLE and bus not in (USB, SD, MMC):
            continue
        name, fs, flags = ctypes.create_unicode_buffer(261), ctypes.create_unicode_buffer(261), w.DWORD()
        serial = w.DWORD()
        if not k.GetVolumeInformationW(root, name, 261, ctypes.byref(serial), None, ctypes.byref(flags), fs, 261):
            continue                            # empty reader or unformatted card
        try:
            u = shutil.disk_usage(root)
        except OSError:
            continue
        cards.append({
            "id": letter, "name": f"{name.value or 'Removable disk'} ({letter}:)", "path": root,
            "total": u.total, "free": u.free, "used": u.used, "device_size": size or u.total,
            "fs": fs.value or "Unknown", "is_sd": bus in (SD, MMC),
            "bus": "USB" if bus == USB else "Removable", "writable": writable and not flags.value & 0x80000,
            "label": name.value, "uid": f"{serial.value:08X}",
            # removable media only, so an external hard drive or SSD can never be erased here
            "can_format": kind == REMOVABLE or bus in (SD, MMC) or image,
        })
    return cards


def present(card):
    return bool(k.GetVolumeInformationW(card["path"], None, 0, None, None, None, None, 0))


def hide(path):
    k.SetFileAttributesW(path, 2)


def explain(e):
    code = getattr(e, "winerror", None)
    if code == WRITE_PROTECT:
        return "This card is read-only. Check the small lock switch on its side, then try again."
    if code == ACCESS_DENIED:
        return ("Windows blocked writing to the card. If Controlled folder access is on in Windows Security, "
                "allow SD Card Tester there, then try again.")
    return None


class keep_awake:
    def __enter__(self):
        k.SetThreadExecutionState(0x80000001)

    def __exit__(self, *a):
        k.SetThreadExecutionState(0x80000000)


class RawFile:
    """An uncached file. Buffers must be page-aligned (mmap) and whole sectors long."""

    def __init__(self, path, create=False, write=False):
        self.h = k.CreateFileW(path, READ | WRITE if create or write else READ, 1, None, 1 if create else 3,
                               NO_BUFFERING | WRITE_THROUGH, None)
        if self.h == INVALID:
            self.h = None
            fail()

    def seek(self, offset):
        if not k.SetFilePointerEx(self.h, offset, None, 0):
            fail()

    def _move(self, fn, buf):
        c, n = (ctypes.c_char * len(buf)).from_buffer(buf), w.DWORD()
        if not fn(self.h, ctypes.addressof(c), len(buf), ctypes.byref(n), None):
            fail()
        return n.value

    def write(self, buf):
        if self._move(k.WriteFile, buf) != len(buf):
            raise OSError(5, "The card accepted only part of the data")

    def read(self, buf):
        return self._move(k.ReadFile, buf)

    def flush(self):
        if not k.FlushFileBuffers(self.h):
            fail()

    def close(self):
        if self.h is not None:
            h, self.h = self.h, None
            k.CloseHandle(h)


def check_filesystem(card):
    return {"ok": None, "detail": "To check the file system too, right-click the card in File Explorer, "
                                  "then choose Properties, Tools, Check."}


class ShellExecuteInfo(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("fMask", w.ULONG), ("hwnd", w.HWND), ("lpVerb", w.LPCWSTR),
                ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR), ("lpDirectory", w.LPCWSTR),
                ("nShow", ctypes.c_int), ("hInstApp", w.HINSTANCE), ("lpIDList", w.LPVOID),
                ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY), ("dwHotKey", w.DWORD),
                ("hIcon", w.HANDLE), ("hProcess", w.HANDLE)]


def erase(card, fs, label):
    """Runs Windows' own quick format, after Windows asks for permission."""
    label = re.sub(r"[^A-Z0-9 _-]", "", label.upper())[:11].strip() or "SD CARD"
    tool = os.path.join(os.environ["SystemRoot"], "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    script = (f"try {{ Format-Volume -DriveLetter {card['id']} -FileSystem {fs} -NewFileSystemLabel '{label}' "
              "-Force -Confirm:$false -ErrorAction Stop; exit 0 } catch { exit 1 }")
    info = ShellExecuteInfo(lpVerb="runas", lpFile=tool, nShow=0, fMask=0x40,
                            lpParameters=f'-NoProfile -NonInteractive -Command "{script}"')
    info.cbSize = ctypes.sizeof(info)
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        if ctypes.get_last_error() == 1223:
            raise RuntimeError("Permission wasn't given, so nothing was erased.")
        fail()
    code = w.DWORD()
    if k.WaitForSingleObject(info.hProcess, 90_000):
        k.CloseHandle(info.hProcess)
        raise RuntimeError("Windows is taking too long to format the card. Unplug it, plug it back in and check it "
                           "in File Explorer before using it.")
    k.GetExitCodeProcess(info.hProcess, ctypes.byref(code))
    k.CloseHandle(info.hProcess)
    if code.value:
        raise RuntimeError("Windows couldn't format the card. Close any windows or apps "
                           "using it, then try again.")
