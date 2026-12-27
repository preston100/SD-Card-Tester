"""The test engine. Standard library only.

Tests write to a temporary hidden folder in the card's FREE space, read it
back, compare it, then delete it. Existing files are never opened or changed.
"""
import errno, hashlib, mmap, os, random, re, secrets, shutil, statistics, sys, threading, time

if sys.platform == "win32":
    import disks_windows as disks
else:
    import disks_mac as disks

MB = 1_000_000                 # SD speeds and sizes are sold in decimal units
CHUNK = 4 * 1024 * 1024
FILE_CHUNKS = 256              # 1 GiB per file, safely under FAT32's 4 GB limit
QUICK_BYTES = 512 * 1024 * 1024
RESERVE = 64 * 1024 * 1024     # always leave a little free space
PREFIX = ".sdcardtester-"


def pattern(seed, index):
    """Unique, incompressible data per block, so a fake card can't pass."""
    return hashlib.shake_128(seed + index.to_bytes(8, "big")).digest(CHUNK)


def remove_test_folder(folder):
    """The only code in a test that deletes anything. It removes the app's own
    test files by exact name; a folder holding anything else is left in place."""
    try:
        for n in os.listdir(folder):
            if re.fullmatch(r"(\._)?test\d{5}\.bin", n):
                try:
                    os.remove(os.path.join(folder, n))
                except FileNotFoundError:
                    pass        # macOS removes a "._" companion along with its file
        os.rmdir(folder)
    except OSError:
        pass


# ---------- the test ----------

class Cancelled(Exception):
    pass


class Test:
    def __init__(self, card, mode):
        self.card, self.mode = card, mode
        self.cancel = threading.Event()
        self.state = {"status": "running", "phase": "Getting ready", "progress": 0, "speed": None,
                      "eta": None, "card": card, "mode": mode, "result": None, "error": None}
        self.errors = []

    def check(self):
        if self.cancel.is_set():
            raise Cancelled()

    def path(self, folder, n):
        return os.path.join(folder, f"test{n:05d}.bin")

    def run(self):
        with disks.keep_awake():
            self._run()

    def _run(self):
        folder = None
        try:
            root = self.card["path"]
            self.clean_leftovers(root)
            free = shutil.disk_usage(root).free
            size = free - RESERVE
            if self.mode == "quick":
                size = min(size, QUICK_BYTES)
            chunks = size // CHUNK
            if chunks < 16:
                raise RuntimeError("There isn't enough free space on this card to test it. "
                                   "Free up at least 130 MB and try again.")
            folder = os.path.join(root, PREFIX + secrets.token_hex(6))
            os.mkdir(folder)
            disks.hide(folder)
            result = self.measure(folder, chunks)
            self.state.update(phase="Cleaning up", speed=None, eta=None)
            remove_test_folder(folder)
            folder = None
            self.state["phase"] = "Checking the file system"
            result["filesystem"] = disks.check_filesystem(self.card)
            self.state.update(status="done", progress=1, result=summarise(self.card, self.mode, result))
        except Cancelled:
            self.state.update(status="cancelled")
        except OSError as e:
            if not disks.present(self.card):
                msg = ("The card disconnected during the test. Reseat it and try again. If it keeps "
                       "happening, the card or the reader is faulty.")
            else:
                msg = disks.explain(e) or (f"The card stopped responding: {e.strerror}. Try another reader "
                                           "to rule that out.")
            self.state.update(status="error", error=msg)
        except Exception as e:
            self.state.update(status="error", error=str(e))
        finally:
            if folder:
                remove_test_folder(folder)

    def clean_leftovers(self, root):
        """Remove test data left behind if the app or Mac/PC was shut down mid-test."""
        for n in os.listdir(root):
            if re.fullmatch(re.escape(PREFIX) + "[0-9a-f]{12}", n):
                remove_test_folder(os.path.join(root, n))

    def tick(self, phase, done, total, start, span, recent):
        elapsed = time.monotonic() - start
        self.state.update(phase=phase, progress=span[0] + (span[1] - span[0]) * done / total,
                          speed=recent, eta=elapsed / done * (total - done) if elapsed > 2 else None)

    def measure(self, folder, chunks):
        seed = secrets.token_bytes(16)
        buf = mmap.mmap(-1, CHUNK)      # page-aligned, needed for uncached I/O
        write_times, read_times = [], []
        written = 0

        # 1. Write
        start, f = time.monotonic(), None
        try:
            for i in range(chunks):
                self.check()
                buf[:] = pattern(seed, i)
                t = time.perf_counter()
                if i % FILE_CHUNKS == 0:
                    f = disks.RawFile(self.path(folder, i // FILE_CHUNKS), create=True)
                    t = time.perf_counter()
                f.write(buf)
                if (i + 1) % FILE_CHUNKS == 0 or i == chunks - 1:
                    f.flush()
                    f.close()
                    f = None
                write_times.append(time.perf_counter() - t)
                written = i + 1
                self.tick("Writing test data", written, chunks, start, (0, .5), rate(write_times[-8:]))
        except OSError as e:
            if not written or not disks.present(self.card) or disks.explain(e):
                raise
            if e.errno != errno.ENOSPC:
                self.errors.append(f"Write error after {written * CHUNK / 1e9:.2f} GB: {e.strerror}")
        finally:
            if f is not None:
                f.close()

        # 2. Read everything back and compare
        good, first_bad, bad_run = 0, None, 0
        start, f = time.monotonic(), None
        try:
            for i in range(written):
                self.check()
                ok = False
                try:
                    if i % FILE_CHUNKS == 0 or f is None:
                        if f is not None:
                            f.close()
                            f = None
                        f = disks.RawFile(self.path(folder, i // FILE_CHUNKS))
                    f.seek(i % FILE_CHUNKS * CHUNK)
                    t = time.perf_counter()
                    got = f.read(buf)
                    read_times.append(time.perf_counter() - t)
                    ok = got == CHUNK and buf[:] == pattern(seed, i)
                except OSError:
                    if not disks.present(self.card):
                        raise
                if ok:
                    good, bad_run = good + 1, 0
                else:
                    first_bad = i if first_bad is None else first_bad
                    bad_run += 1
                if bad_run >= 250:      # about 1 GB of solid failures: no need to go on
                    break
                self.tick("Reading it back and checking every byte", i + 1, written, start, (.5, .92),
                          rate(read_times[-8:]))
        finally:
            if f is not None:
                f.close()
        if first_bad is not None:
            self.errors.append(f"Data came back wrong or unreadable, starting {first_bad * CHUNK / 1e9:.2f} GB "
                               "into the test")

        # 3. Small random reads and writes (apps, Raspberry Pi)
        r_iops = w_iops = None
        if not self.errors:
            try:
                r_iops, w_iops = self.random_io(self.path(folder, 0), min(written, FILE_CHUNKS) * CHUNK)
            except OSError as e:
                if not disks.present(self.card):
                    raise
                self.errors.append(f"Error during small random reads and writes: {e.strerror}")
        return {"write": write_times, "read": read_times, "tested": written * CHUNK, "good": good * CHUNK,
                "planned": chunks * CHUNK, "r_iops": r_iops, "w_iops": w_iops, "errors": self.errors}

    def random_io(self, path, size):
        out = []
        page = mmap.mmap(-1, 4096)
        page[:] = os.urandom(4096)
        f = disks.RawFile(path, write=True)
        try:
            for n, label in enumerate(("Testing small random reads", "Testing small random writes")):
                self.state.update(phase=label, speed=None, eta=None, progress=.92 + n * .03)
                count, start = 0, time.perf_counter()
                while time.perf_counter() - start < 4:
                    self.check()
                    f.seek(random.randrange(size // 4096) * 4096)
                    if n == 0:
                        f.read(page)
                    else:
                        f.write(page)
                    count += 1
                if n:
                    f.flush()
                out.append(count / (time.perf_counter() - start))
        finally:
            f.close()
        return out


# ---------- turning numbers into answers ----------

def rate(times):
    total = sum(times)
    return len(times) * CHUNK / total / MB if total else 0


def sustained(times):
    """Speed the card holds in its slow moments: 10th percentile of ~32 MB windows."""
    w = [rate(times[i:i + 8]) for i in range(0, len(times) - 7, 8)]
    return statistics.quantiles(w, n=10, method="inclusive")[0] if len(w) > 1 else rate(times)


# name, needs {metric: minimum}, smallest sensible card in GB, note
USES = [
    ("Documents and file transfer", {"write": 5}, 0, "Not as your only backup"),
    ("Everyday photos (JPEG)", {"write": 10}, 8, ""),
    ("RAW photos and burst shooting", {"sustained": 60}, 32, ""),
    ("Full HD video (1080p)", {"sustained": 10}, 16, ""),
    ("4K video", {"sustained": 30}, 64, ""),
    ("High-bitrate 4K, 60 fps or more", {"sustained": 60}, 128, ""),
    ("8K video", {"sustained": 90}, 256, ""),
    ("Dash cam or security camera", {"sustained": 10}, 32, "Look for a High Endurance label too"),
    ("Drone or action camera", {"sustained": 30}, 64, ""),
    ("Nintendo Switch games", {"read": 60}, 64, "Switch 2 needs microSD Express"),
    ("Raspberry Pi or Android apps", {"write": 10, "r_iops": 1500, "w_iops": 500}, 16, ""),
]
LABEL = {"write": "write", "sustained": "steady write", "read": "read",
         "r_iops": "random reads/s", "w_iops": "random writes/s"}


def rate_uses(m, gb):
    out = []
    for name, needs, min_gb, note in USES:
        ratio, worst = min((m[k] / v if m.get(k) else 0, k) for k, v in needs.items())
        unit = "" if worst.endswith("iops") else " MB/s"
        why = f"Needs {needs[worst]:,}{unit} {LABEL[worst]}, got {m.get(worst) or 0:,.0f}"
        level = "good" if ratio >= 1 else "maybe" if ratio >= .8 else "no"
        if level == "good" and gb < min_gb * .9:
            level, why = "small", f"Fast enough, but {min_gb} GB or more is better"
        out.append({"name": name, "level": level, "why": why, "note": note})
    return out


def summarise(card, mode, r):
    m = {"write": rate(r["write"]), "read": rate(r["read"]), "sustained": sustained(r["write"]),
         "r_iops": r["r_iops"], "w_iops": r["w_iops"]}
    failed = bool(r["errors"])
    fs = r["filesystem"]
    if failed:
        health = "bad"
    elif fs["ok"] is False:
        health = "warn"
    else:
        health = "good" if mode == "full" else "quick"
    gb = card["device_size"] / 1e9
    video = next((v for v in (90, 60, 30, 10, 6) if m["sustained"] >= v), None)
    total = card["total"]
    return {
        "health": health, "errors": r["errors"], "filesystem": fs, "metrics": m, "mode": mode,
        "tested": r["tested"], "good": r["good"], "total": total, "free": card["free"],
        "used": card["used"], "device_size": card["device_size"],
        "kind": "SDSC" if gb <= 2.2 else "SDHC" if gb <= 34 else "SDXC" if gb <= 2200 else "SDUC",
        "video_class": f"V{video}" if video else None,
        "uses": rate_uses(m, gb),
        "holds": [
            {"what": "JPEG photos", "n": total / 8e6, "unit": "", "basis": "8 MB each"},
            {"what": "RAW photos", "n": total / 30e6, "unit": "", "basis": "30 MB each"},
            {"what": "Full HD video", "n": total / 13.5e9, "unit": "hours", "basis": "30 Mbps"},
            {"what": "4K video", "n": total / 45e9, "unit": "hours", "basis": "100 Mbps"},
        ],
    }


# ---------- formatting (separate from testing; erases the card) ----------

def format_card(shown, include_images=False):
    """Erase the card the person confirmed, but only if it is still exactly that card."""
    now = next((c for c in disks.list_cards(include_images) if c["id"] == shown["id"]), None)
    if not now or any(now[k] != shown[k] for k in ("uid", "name", "device_size")):
        raise RuntimeError("The card changed since you chose it, so nothing was erased. Choose it again.")
    if not now["can_format"]:
        raise RuntimeError("This drive can't be formatted here. Only removable cards and sticks can.")
    if not now["writable"]:
        raise RuntimeError("This card is read-only. Check the small lock switch on its side.")
    # What cameras expect: FAT32 up to 32 GB, exFAT above that
    disks.erase(now, "FAT32" if now["device_size"] <= 32 * 1024 ** 3 else "exFAT", now["label"])
