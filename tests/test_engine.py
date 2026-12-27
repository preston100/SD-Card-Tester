"""Runs the engine against a mounted scratch disk, including simulated faults,
then formats it.

Usage: python tests/test_engine.py CARDNAME     (a disk image or VHD, never a real card)
"""
import faulthandler, os, sys, threading
faulthandler.dump_traceback_later(180, exit=True)     # say where it is if it ever hangs
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import sdtest

card = next(c for c in sdtest.disks.list_cards(include_images=True) if c["name"].startswith(sys.argv[1]))
print(card)
mine = os.path.join(card["path"], "mine.txt")
data = os.urandom(20_000_000)
with open(mine, "wb") as f:
    f.write(data)
RawFile = sdtest.disks.RawFile


def run(label, mode, health, raw=RawFile, cancel_after=None, status="done"):
    sdtest.disks.RawFile = raw
    t = sdtest.Test(card, mode)
    if cancel_after:
        threading.Timer(cancel_after, t.cancel.set).start()
    t.run()
    sdtest.disks.RawFile = RawFile
    r = t.state["result"]
    print(label, t.state["status"], t.state["error"], r and (r["health"], r["errors"], r["metrics"], r["good"]))
    assert t.state["status"] == status, label
    assert (r and r["health"]) == health, label
    assert open(mine, "rb").read() == data, label
    assert not [n for n in os.listdir(card["path"]) if n.startswith(sdtest.PREFIX)], label
    return r


class Fake(RawFile):            # silently loses everything past 600 MiB
    total = 0

    def write(self, buf):
        Fake.total += len(buf)
        if Fake.total > 600 * 1024 * 1024:
            buf[:] = bytes(len(buf))
        super().write(buf)


class Failing(RawFile):         # write errors after 200 MiB
    total = 0

    def write(self, buf):
        Failing.total += len(buf)
        if Failing.total > 200 * 1024 * 1024:
            raise OSError(5, "Input/output error")
        super().write(buf)


assert run("quick", "quick", "quick")["good"] == sdtest.QUICK_BYTES
run("full", "full", "good")
assert run("fake capacity", "full", "bad", Fake)["good"] == 600 * 1024 * 1024
run("write error", "quick", "bad", Failing)
run("cancel", "full", None, cancel_after=.3, status="cancelled")

# a leftover folder that somehow holds someone's file is never removed
odd = os.path.join(card["path"], sdtest.PREFIX + "0123456789ab")
os.mkdir(odd)
open(os.path.join(odd, "photo.jpg"), "w").close()
sdtest.Test(card, "quick").clean_leftovers(card["path"])
assert os.path.exists(os.path.join(odd, "photo.jpg"))

# format: refuses a swapped card, then erases the right one
fresh = next(c for c in sdtest.disks.list_cards(include_images=True) if c["id"] == card["id"])
try:
    sdtest.format_card({**fresh, "uid": "different"}, include_images=True)
    raise SystemExit("formatted the wrong card")
except RuntimeError as e:
    print("swapped card:", e)
assert os.path.exists(mine)
sdtest.format_card(fresh, include_images=True)
after = next(c for c in sdtest.disks.list_cards(include_images=True) if c["label"] == fresh["label"])
assert not os.path.exists(os.path.join(after["path"], "mine.txt"))
print("formatted:", after)
print("All passed")
