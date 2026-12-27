"""SD Card Tester: the app window. Runs offline; it never uses the network."""
import json, os, sys, threading, time
import webview
import sdtest

TITLE = "SD Card Tester"
VERSION = "1.0.0"
HERE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
SELF_TEST = sys.argv[sys.argv.index("--self-test") + 1:][:2] if "--self-test" in sys.argv else None


class Api:
    """What the page can ask for."""

    def __init__(self):
        self._test = self._thread = None
        self._lock = threading.Lock()       # held while starting a test or formatting

    def call(self, name, arg=None):
        try:
            return {"ok": {"cards": self._cards, "state": self._state, "start": self._start,
                           "cancel": self._cancel, "format": self._format}[name](arg)}
        except Exception as e:
            return {"error": str(e)}

    def _cards(self, _=None):
        return sdtest.disks.list_cards(include_images=bool(SELF_TEST))

    def _state(self, _=None):
        return self._test.state if self._test else {"status": "idle"}

    def _start(self, arg):
        card = next((c for c in self._cards() if c["id"] == arg["id"]), None)
        if not card or arg["mode"] not in ("quick", "full"):
            raise RuntimeError("That card is no longer connected.")
        if not card["writable"]:
            raise RuntimeError("This card is read-only. Check the small lock switch on its side.")
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError("A test is already running.")
            self._test = sdtest.Test(card, arg["mode"])
            self._thread = threading.Thread(target=self._test.run)
            self._thread.start()
        return True

    def _cancel(self, _=None):
        if self._test:
            self._test.cancel.set()
        return True

    def _format(self, shown):
        with self._lock:
            if self._thread and self._thread.is_alive():
                raise RuntimeError("Wait for the test to finish first.")
            sdtest.format_card(shown, include_images=bool(SELF_TEST))
        return True

    def _finish(self):
        """Closing the window mid-test: stop and delete the test data first."""
        self._cancel()
        if self._thread:
            self._thread.join(30)
        if self._lock.acquire(timeout=120):     # let a format finish
            self._lock.release()


def self_test(window):
    """Build check: --self-test CARDNAME RESULT.json clicks through a quick test, then a
    format, on that card only."""
    name, out = SELF_TEST
    report = {"ok": False}
    import faulthandler
    trace = open(out + ".trace", "w")
    faulthandler.dump_traceback_later(200, exit=True, file=trace)
    try:
        js, end = window.evaluate_js, time.time() + 180
        find = ("(()=>{const l=[...document.querySelectorAll('#cards label')].find(l=>"
                "l.querySelector('b').textContent.startsWith(%s));if(!l)return false;l.click();"
                "return l.querySelector('input').checked})()" % json.dumps(name))
        while not js(find):
            if time.time() > end:
                raise RuntimeError("Card never listed: " + str(js("document.body.innerText")))
            time.sleep(1)
        js("document.getElementById('go').click()")
        while js("document.getElementById('result').hidden"):
            if time.time() > end or js("document.getElementById('msg').textContent"):
                raise RuntimeError("No result: " + str(js("document.body.innerText")))
            time.sleep(1)
        text = js("document.getElementById('result').innerText")
        js("document.getElementById('again').click()")
        while not js(find):
            time.sleep(1)
        js("document.getElementById('format').click()")
        ask = js("document.getElementById('confirm').innerText")
        if name not in ask:
            raise RuntimeError("Wrong card in the confirmation: " + ask)
        js("document.getElementById('erase').click()")
        while js("view") != "setup":
            if time.time() > end:
                raise RuntimeError("Format never finished")
            time.sleep(1)
        report = {"text": text, "confirm": ask, "after": js("document.getElementById('msg').textContent")}
        report["ok"] = "formatted" in report["after"]
    except Exception as e:
        report["error"] = str(e)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=1)
    window.destroy()


def main():
    api = Api()
    with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
        page = f.read()
    window = webview.create_window(TITLE, html=page, js_api=api, width=780, height=800, min_size=(420, 500))
    window.events.closing += api._finish
    try:
        webview.start(self_test if SELF_TEST else None, window if SELF_TEST else None,
                      gui="edgechromium" if sys.platform == "win32" else None)
    except Exception as e:
        if sys.platform != "win32" or SELF_TEST:
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, "SD Card Tester couldn't open its window. It needs Microsoft Edge "
                                         f"WebView2, which is built into Windows 11.\n\n{e}", TITLE, 0x10)
    api._finish()


if __name__ == "__main__":
    main()
