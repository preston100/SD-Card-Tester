"""macOS: find cards, and read and write them without the memory cache."""
import errno, fcntl, os, plistlib, re, shutil, subprocess

F_NOCACHE, F_FULLFSYNC = 48, 51
BLOCKED = ("macOS blocked access to the card. Open System Settings › Privacy & Security › Files and Folders, "
           "turn on Removable Volumes for SD Card Tester, then try again.")


def disk_info(target):
    r = subprocess.run(["/usr/sbin/diskutil", "info", "-plist", target], capture_output=True)
    try:
        return plistlib.loads(r.stdout)
    except Exception:
        return {}


def list_cards(include_images=False):
    cards = []
    for name in sorted(os.listdir("/Volumes")):
        path = os.path.join("/Volumes", name)
        if os.path.islink(path) or not os.path.ismount(path):
            continue
        i = disk_info(path)
        bus = i.get("BusProtocol", "")
        is_sd = bus == "Secure Digital"
        removable = bool(i.get("RemovableMedia") or i.get("RemovableMediaOrExternalDevice"))
        if bus == "Disk Image":
            if not include_images:
                continue
        elif not is_sd and (i.get("Internal") or not removable):
            continue
        if not i.get("DeviceIdentifier"):
            continue
        try:
            u = shutil.disk_usage(path)
        except OSError:
            continue
        whole = disk_info(i.get("ParentWholeDisk") or i["DeviceIdentifier"])
        cards.append({
            "id": i["DeviceIdentifier"], "name": i.get("VolumeName") or name, "path": path,
            "total": u.total, "free": u.free, "used": u.used,
            "device_size": whole.get("TotalSize") or whole.get("Size") or u.total,
            "fs": i.get("FilesystemUserVisibleName") or i.get("FilesystemType") or "Unknown",
            "bus": bus or "External", "is_sd": is_sd,
            "writable": bool(i.get("WritableVolume", i.get("Writable", True))),
            "label": i.get("VolumeName") or "", "uid": i.get("VolumeUUID") or "",
            "whole": i.get("ParentWholeDisk") or i["DeviceIdentifier"],
            # removable media only, so an external hard drive or SSD can never be erased here
            "can_format": is_sd or bool(i.get("RemovableMedia")) or bus == "Disk Image",
        })
    return cards


def present(card):
    return os.path.ismount(card["path"])


def hide(path):
    pass    # the leading dot already hides it


def explain(e):
    """A plain message for errors with a known cause, or None."""
    if e.errno == errno.EROFS:
        return "This card is read-only. Check the small lock switch on its side, then try again."
    if e.errno in (errno.EPERM, errno.EACCES):
        return BLOCKED
    return None


class keep_awake:
    def __enter__(self):
        self.p = subprocess.Popen(["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])

    def __exit__(self, *a):
        self.p.terminate()
        self.p.wait()


class RawFile:
    """An uncached file. Buffers must be page-aligned (mmap)."""

    def __init__(self, path, create=False, write=False):
        flags = os.O_RDWR | os.O_CREAT | os.O_EXCL if create else os.O_RDWR if write else os.O_RDONLY
        self.fd = os.open(path, flags, 0o600)
        fcntl.fcntl(self.fd, F_NOCACHE, 1)

    def seek(self, offset):
        os.lseek(self.fd, offset, os.SEEK_SET)

    def write(self, buf):
        with memoryview(buf) as view:
            done = 0
            while done < len(view):
                done += os.write(self.fd, view[done:])

    def read(self, buf):
        with memoryview(buf) as view:
            got = 0
            while got < len(view):
                n = os.readv(self.fd, [view[got:]])
                if n == 0:
                    break
                got += n
        return got

    def flush(self):
        try:
            fcntl.fcntl(self.fd, F_FULLFSYNC)
        except OSError as e:
            if e.errno not in (errno.ENOTSUP, errno.EINVAL, errno.ENOTTY):
                raise
            os.fsync(self.fd)

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            os.close(fd)


def check_filesystem(card):
    try:
        r = subprocess.run(["/usr/sbin/diskutil", "verifyVolume", card["id"]], capture_output=True,
                           text=True, timeout=600)
    except subprocess.TimeoutExpired:
        return {"ok": None, "detail": "The file system check took too long, so it was skipped."}
    if r.returncode == 0:
        return {"ok": True, "detail": "No file system errors."}
    low = (r.stdout + r.stderr).lower()
    if "corrupt" in low or "needs to be repaired" in low or "was found to be" in low:
        return {"ok": False, "detail": "File system errors found. Open Disk Utility and run First Aid."}
    return {"ok": None, "detail": "macOS couldn't run its file system check on this card."}


def erase(card, fs, label):
    """Erases the whole card, including any other partitions on it."""
    label = re.sub(r"[^A-Z0-9 _-]", "", label.upper())[:11].strip() or "SD CARD"
    r = subprocess.run(["/usr/sbin/diskutil", "eraseDisk", "ExFAT" if fs == "exFAT" else fs, label, "MBR",
                        card["whole"]], capture_output=True, text=True)
    if r.returncode:
        lines = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError("macOS couldn't format the card: " + (lines[-1] if lines else "unknown error"))
