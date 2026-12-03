"""Unusual Whales website data, read through a logged-in unusualwhales.com browser tab: DICloak's UW profile, or
Zoey's Google Chrome when DICloak can't (ZZ 2026-11-30: "If dicloak没有开着，就去zoey chrome profile fetch uw").

ZZ 2026-11-22: fetch the dark pool price levels (the centroid input) from both the site and the UW API, compare them,
and when they agree use the site's. The comparison and the choice live in layers.layer_darkpool_levels.

- The site's large-trades page, button "Price Group", loads
  https://phx.unusualwhales.com/api/flow/levels/<T>/volume-price-group: the latest session only (a date parameter is
  ignored). Its stock_price_vol rows {price, dark_pool_volume, regular_volume} are the API's
  /api/darkpool/<T>/price-levels rows: same buckets, equal share for share on 10 names for 2026-11-20.
- The site's stock Dark Pool page (/stock/<T>/darkpool) loads /api/flow/dark/price_levels/<T>?day_range=N: the same
  rows summed over the latest N + 1 sessions (day_range 0 = 1D, 1 = 2D, 2 = 3D, 4 = 1W, 20 = 1M), equal to the API's
  daily tables summed bucket for bucket on 6 names (2026-11-22). It always ends at the latest session (date ignored).
- The tab makes the request itself (Apple Events) with the headers the site sends: Authorization = "Bearer " +
  localStorage["app-session"], UW-SH = localStorage["uw-sh"], UW-Path = the page path. Without them the site answers
  with older data. No credential leaves the browser and what the tab shows does not change. JavaScript from Apple
  Events runs in an isolated world, whose cross-origin fetch works only without credentials:'include'.
- Browsers, in this order; the first with a logged-in unusualwhales.com tab (or one it can open) is used, and `via`
  says which ("dicloak" / "zoey"):
  1. DICloak (workspace-claw-general/dicloak_common/dicloak_browser.py): the UW profile, with View > Developer >
     Allow JavaScript from Apple Events on in its window.
  2. Zoey's Google Chrome (profile "Zoey", dir "Profile 1"; workspace-claw-general/nightwatch/chrome_tabs.py; Chrome
     doesn't say which profile a window belongs to, the profile's session file does). Allow JavaScript from Apple
     Events is on in Chrome for the Nightwatch job. With Chrome not running or no Zoey window, a Zoey window is opened
     on robots.txt (`open -g -n -a "Google Chrome" --args --profile-directory=...`; Chrome adds a tab instead when a Zoey
     window is open) and its tab closed after (ZZ 2026-12-01: "你自己打开不行吗" → "加", same as claw-general's uwsite.py).
  Any unusualwhales.com page works (the login is in localStorage), so an open tab is used as it is, light pages
  before the live large-trades feed. With no unusualwhales.com tab, a light one (OPEN_PATH) is opened in the
  background (DICloak: in the profile remembered in .uwweb_state.json; Chrome: at the end of Zoey's front window) and
  closed again by close() or at exit (ZZ 2026-11-24: "large-trades 这种吃内存的你fetch好就关了，不要一直开着占用内存");
  tabs the person opened are never closed. When neither browser can, WebUnavailable says why for each; the caller
  then uses the API alone.
"""
from __future__ import annotations

import atexit
import dataclasses
import importlib.util
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

SITE = "https://unusualwhales.com/"
PHX = "https://phx.unusualwhales.com"
OPEN_PATH = "robots.txt"   # the page we open ourselves: plain text on the site's origin, next to no memory
HEAVY = ("/large-trades",)  # live-feed pages (ZZ 2026-11-24): used only when nothing lighter is open, never opened
DICLOAK_COMMON = os.environ.get("DICLOAK_COMMON", "/Users/yuwang/.openclaw/workspace-claw-general/dicloak_common")
CHROME_TABS = os.environ.get("UWWEB_CHROME_TABS",
                             "/Users/yuwang/.openclaw/workspace-claw-general/nightwatch/chrome_tabs.py")
CHROME_SUPPORT = os.path.expanduser("~/Library/Application Support/Google/Chrome")
ZOEY = "Zoey"   # the Chrome profile used when DICloak can't (ZZ 2026-11-30)
BROWSERS = ("dicloak", "zoey")   # tried in this order
# ZZ 2026-12-02 "用uw api啊" (the Zoey Chrome site had been answering 2 sessions late since 12-01): the site is off.
# fetch.py takes dark pool price levels from the UW API alone and site_capture.py saves nothing; False turns it back on.
SITE_DISABLED = True
NAMES = {"dicloak": "DICloak", "zoey": "Zoey Chrome"}
STATE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".uwweb_state.json")
CHUNK = 200_000
OPEN_TAB_WAIT = 40.0
OPEN_TAB_POLL = 1.0
OFF_SITE = "__uwweb_off_site__"   # what a Chrome tab answers when it is no longer on the site
_LOGGED_IN = "JSON.stringify(!!localStorage.getItem('app-session'))"
_READY = ("JSON.stringify(location.href.indexOf(%s) === 0 && document.readyState === 'complete' && "
          "!!localStorage.getItem('app-session'))" % json.dumps(SITE))


class WebUnavailable(RuntimeError):
    """The UW site can't be read right now (no browser / tab, logged out, JS blocked, no answer)."""


class _Gone(Exception):
    """The tab was closed or left the site: look for a tab again."""


def _db():
    if DICLOAK_COMMON not in sys.path:
        sys.path.insert(0, DICLOAK_COMMON)
    try:
        import dicloak_browser  # noqa: WPS433
    except ImportError as e:
        raise WebUnavailable(f"dicloak_browser not importable from {DICLOAK_COMMON}: {e}") from None
    return dicloak_browser


_chrome_tabs = None


def _chrome():
    """nightwatch/chrome_tabs.py, loaded from its file under a name of its own (its folder is not put on sys.path:
    the other modules there would shadow ours)."""
    global _chrome_tabs
    if _chrome_tabs is None:
        name = "_uwweb_chrome_tabs"
        try:
            spec = importlib.util.spec_from_file_location(name, CHROME_TABS)
            if spec is None or spec.loader is None:
                raise ImportError("no such file")
            mod = importlib.util.module_from_spec(spec)
            sys.modules[name] = mod   # its dataclass looks the module up while the file runs
            spec.loader.exec_module(mod)
        except Exception as e:  # noqa: BLE001 - a missing or broken file only means: no Chrome
            sys.modules.pop(name, None)
            raise WebUnavailable(f"chrome_tabs not loadable from {CHROME_TABS}: {type(e).__name__}: {e}") from None
        _chrome_tabs = mod
    return _chrome_tabs


def _chrome_profile_dir(name: str) -> Optional[str]:
    """Chrome's directory ("Profile 1", ...) of the profile shown as `name`, from Chrome's Local State."""
    try:
        with open(os.path.join(CHROME_SUPPORT, "Local State")) as fh:
            profiles = json.load(fh).get("profile", {}).get("info_cache", {})
    except (OSError, ValueError):
        return None
    for d, info in profiles.items():
        if name.lower() in (d.lower(), str(info.get("name", "")).lower()):
            return d
    return None


def _light_first(tabs):
    return sorted(tabs, key=lambda t: any(h in t.url for h in HEAVY))   # a live feed only if nothing else is open


def _utcnow() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class _DICloak:
    via = "dicloak"

    def __init__(self, web: "UWWeb"):
        self.web = web

    def find(self):
        db = _db()
        if not db.browser_pids():
            raise WebUnavailable("no DICloak profile is open")
        try:
            tabs = db.list_tabs(timeout=5)
        except db.BrowserError as e:
            raise WebUnavailable(f"could not list the DICloak tabs: {e}") from None
        uw = _light_first([t for t in tabs if t.url.startswith(SITE)])
        if uw:
            self.web._remember(db.profile_dir(uw[0].pid))
            return self.web._logged_in(self, uw[0])
        want = self.web._remembered()
        pid = next((p for p in db.browser_pids() if want and db.profile_dir(p) == want), None)
        if pid is None or not self.web.open_tab:
            raise WebUnavailable("no unusualwhales.com tab in any open DICloak profile")
        try:
            new = db.open_tab(pid, SITE + OPEN_PATH, background=True)   # the person's page stays in front
        except db.BrowserError as e:
            raise WebUnavailable(f"could not open an unusualwhales.com tab: {e}") from None
        return self.web._adopt(self, new)

    def js(self, tab, code: str, timeout: float, on_site: bool = True):
        db = _db()
        try:
            return db.run_js(tab, code, timeout=timeout, url_prefix=SITE if on_site else "")
        except db.TabGone:
            raise _Gone() from None
        except (db.NotAuthorized, db.JavaScriptOff, db.NotAnswering) as e:
            raise WebUnavailable(f"{type(e).__name__}: {e}") from None
        except db.BrowserError as e:
            raise WebUnavailable(str(e)) from None

    def close(self, tab) -> None:
        _db().close_tab(tab)


OPEN_WINDOW_WAIT = 45.0   # s for a Zoey window we open to show the logged-in robots.txt page


def _frontmost() -> Optional[str]:
    """Bundle id of the app in front (lsappinfo: no Automation / Accessibility permission needed)."""
    try:
        asn = subprocess.run(["lsappinfo", "front"], capture_output=True, timeout=5).stdout.decode().strip()
        out = subprocess.run(["lsappinfo", "info", "-only", "bundleid", asn], capture_output=True,
                             timeout=5).stdout.decode()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.split("=", 1)[1].strip().strip('"') if "=" in out else None


def _restore_front(front: Optional[str]) -> None:
    """Put the app that was in front back in front, if Chrome took its place."""
    if front and front != "com.google.Chrome" and _frontmost() == "com.google.Chrome":
        subprocess.run(["open", "-b", front], capture_output=True, timeout=15)


def _launch_zoey_window(profile_dir: str, url: str) -> Optional[str]:
    """A new Chrome window of the Zoey profile on `url` (ZZ 2026-12-01: "你自己打开不行吗"). `open -n` hands
    --profile-directory to the running Chrome (or starts Chrome when it isn't running) through LaunchServices, so Chrome
    never becomes a child of this process; -g asks for no activation, and the app that was in front is put back."""
    front = _frontmost()
    subprocess.run(["open", "-g", "-n", "-a", "Google Chrome", "--args", f"--profile-directory={profile_dir}", url],
                   capture_output=True, timeout=30)
    time.sleep(1.5)
    _restore_front(front)   # -g alone does not keep Chrome back (2026-12-01)
    return front


class _ZoeyChrome:
    via = "zoey"

    def __init__(self, web: "UWWeb"):
        self.web = web

    def find(self):
        ct = _chrome()
        d = _chrome_profile_dir(ZOEY)
        if d is None:
            raise WebUnavailable(f"Chrome has no profile named {ZOEY}")
        mine = ct.profile_windows(Path(CHROME_SUPPORT) / d / "Sessions")
        try:
            every = ct.list_tabs(timeout=20)
        except ct.ChromeError as e:
            if "not running" not in str(e) or not self.web.open_tab:
                raise WebUnavailable(f"could not list the Chrome tabs: {e}") from None
            every = []   # Chrome is not running: the window we open starts it
        tabs = [t for t in every if t.window_id in mine and not t.incognito]  # front first
        if not tabs:
            if not self.web.open_tab:
                raise WebUnavailable(f"no {ZOEY} window is open in Chrome")
            return self._new_window(ct, d, {(t.window_id, t.tab_id) for t in every})
        uw = _light_first([t for t in tabs if t.url.startswith(SITE)])
        if uw:
            return self.web._logged_in(self, uw[0])
        if not self.web.open_tab:
            raise WebUnavailable(f"no unusualwhales.com tab in {ZOEY}'s Chrome")
        try:   # at the end of Zoey's front window; the tab it shows stays selected
            tid = ct.open_tab(tabs[0].window_id, SITE + OPEN_PATH)
        except ct.ChromeError as e:
            raise WebUnavailable(f"could not open an unusualwhales.com tab in {ZOEY}'s Chrome: {e}") from None
        return self.web._adopt(self, dataclasses.replace(tabs[0], tab_id=tid, url=SITE + OPEN_PATH, title="",
                                                         active=False))

    def _new_window(self, ct, profile_dir: str, before):
        """Open robots.txt through Chrome's --profile-directory and adopt the tab (close() closes it). Chrome makes a new
        Zoey window when Zoey has none, else adds the tab to a Zoey window (tested 2026-12-01), so the tab is told by its
        (window, tab) ids not being in `before`."""
        front = _launch_zoey_window(profile_dir, SITE + OPEN_PATH)
        deadline = time.time() + OPEN_WINDOW_WAIT
        while time.time() < deadline:
            time.sleep(OPEN_TAB_POLL)
            try:
                tabs = ct.list_tabs(timeout=20)
            except ct.ChromeError:
                continue   # Chrome still starting
            new = [t for t in tabs if (t.window_id, t.tab_id) not in before and not t.incognito
                   and t.url.startswith(SITE + OPEN_PATH)]
            if new:
                try:
                    return self.web._adopt(self, new[0])
                finally:
                    _restore_front(front)   # the page load may have brought Chrome forward again
        _restore_front(front)
        raise WebUnavailable(f"opened a {ZOEY} window in Chrome but its unusualwhales.com page did not show up")

    def js(self, tab, code: str, timeout: float, on_site: bool = True):
        ct = _chrome()
        if on_site:   # dicloak_browser checks the tab's URL before running; here the page itself does
            code = "(location.href.indexOf(%s) === 0 ? (%s) : %s)" % (json.dumps(SITE), code, json.dumps(OFF_SITE))
        try:
            out = ct.run_js(tab, code, timeout=timeout + 10)
        except ct.JsDisabled:
            raise WebUnavailable("Chrome blocks JavaScript from Apple Events (View > Developer > Allow JavaScript "
                                 "from Apple Events)") from None
        except ct.ChromeTimeout as e:
            raise WebUnavailable(f"Chrome did not answer: {e}") from None
        except ct.ChromeError as e:
            if "closed" in str(e):   # chrome_tabs: "the tab was closed"
                raise _Gone() from None
            raise WebUnavailable(f"Chrome: {e}") from None
        if out == OFF_SITE:
            raise _Gone()
        return out

    def close(self, tab) -> None:
        _chrome().close_tab(tab)


_BACKENDS = {"dicloak": _DICloak, "zoey": _ZoeyChrome}


# Runs in the tab: fire the requests (at most MAX_PARALLEL at a time, so a batch of 5 goes out at once), park the
# answers in window.__uwweb[slot] (isolated world, shared by our calls). Each answer: {status, text} or {error}.
MAX_PARALLEL = 6
_START = r"""(() => {
  const S = window.__uwweb = window.__uwweb || {};
  const slot = %s, urls = %s, par = %d;
  S[slot] = {done: false};
  const sess = localStorage.getItem('app-session');
  if (!sess) { S[slot] = {done: true, error: 'logged out (no app-session in the tab)'}; return 'started'; }
  const h = {'Accept': 'application/json', 'Content-Type': 'application/json', 'UW-Path': location.pathname,
             'UW-SH': localStorage.getItem('uw-sh') || '', 'Authorization': 'Bearer ' + sess};
  const todo = Object.entries(urls), o = {};
  let next = 0;
  const worker = async () => {
    while (next < todo.length) {
      const [k, u] = todo[next++];
      try { const r = await fetch(u, {headers: h, cache: 'no-store'}); o[k] = {status: r.status, text: await r.text()}; }
      catch (e) { o[k] = {error: String(e && e.message || e)}; }
    }
  };
  Promise.all(Array.from({length: Math.min(par, todo.length)}, worker))
    .then(() => { S[slot] = {done: true, text: JSON.stringify(o)}; });
  return 'started';
})()"""

_STATUS = r"""JSON.stringify((() => { const s = (window.__uwweb || {})[%s];
  return s ? {done: s.done, error: s.error, n: (s.text || '').length} : {gone: true}; })())"""


class UWWeb:
    """One logged-in unusualwhales.com tab, DICloak's or else Zoey's Chrome; request() / start()+finish() run GETs
    from it. `via` = the browser of the tab in use ("dicloak" / "zoey"; None before the first request)."""

    def __init__(self, open_tab: bool = True, state_file: str = STATE, browsers: Sequence[str] = BROWSERS):
        self.open_tab, self.state_file = open_tab, state_file
        self.browsers = [_BACKENDS[b](self) for b in browsers]
        self.tab = None
        self.backend = None
        self.via: Optional[str] = None
        self.opened: Optional[Tuple[Any, Any]] = None   # (browser, tab) this object opened; close() closes it, nothing else
        self._atexit = False
        self.down: Optional[str] = None   # set once no browser could serve: later calls fail fast
        self._lock = threading.RLock()

    def close(self) -> None:
        """Close the tab this object opened, if any (ZZ 2026-11-24: don't leave UW pages open eating memory).
        Safe to call more than once; also registered to run at exit."""
        with self._lock:
            o, self.opened = self.opened, None
            if o is not None and self.tab == o[1]:
                self.tab = None
        if o is not None:
            try:
                o[0].close(o[1])
            except Exception:   # already closed by hand, browser gone: nothing left to free
                pass

    # -- the tab ---------------------------------------------------------------
    def _remembered(self) -> Optional[str]:
        try:
            with open(self.state_file) as fh:
                return json.load(fh).get("profile_dir")
        except (OSError, ValueError):
            return None

    def _remember(self, d: Optional[str]) -> None:
        if d and d != self._remembered():
            with open(self.state_file, "w") as fh:
                json.dump({"profile_dir": d}, fh, indent=1)
                fh.write("\n")

    def _logged_in(self, browser, tab):
        """The tab, once it shows it is logged in (logged out: the next browser is tried)."""
        try:
            ok = browser.js(tab, _LOGGED_IN, 15.0)
        except _Gone:
            raise WebUnavailable("the unusualwhales.com tab closed or left the site") from None
        if ok != "true":
            raise WebUnavailable("the unusualwhales.com tab is logged out (no app-session)")
        return tab

    def _adopt(self, browser, new):
        """A tab we just opened: closed again by close() or at exit; returned once it shows a logged-in page."""
        self.opened = (browser, new)
        if not self._atexit:
            atexit.register(self.close)
            self._atexit = True
        deadline = time.time() + OPEN_TAB_WAIT
        while time.time() < deadline:
            time.sleep(OPEN_TAB_POLL)
            try:
                if browser.js(new, _READY, 10.0, on_site=False) == "true":
                    return new
            except _Gone:
                break
            except WebUnavailable:
                pass
        self.close()
        raise WebUnavailable("the new unusualwhales.com tab did not load a logged-in page")

    def _find_tab(self):
        why = []
        for b in self.browsers:
            try:
                tab = b.find()
            except WebUnavailable as e:
                why.append(f"{NAMES[b.via]}: {e}")
                continue
            self.backend, self.via = b, b.via
            return tab
        raise WebUnavailable("; ".join(why) or "no browser to read the site with")

    def _js(self, code: str, timeout: float = 15.0):
        for _ in range(2):
            if self.tab is None:
                self.tab = self._find_tab()
            try:
                return self.backend.js(self.tab, code, timeout)
            except _Gone:
                if self.opened is not None and self.opened[1] == self.tab:
                    self.opened = None   # ours was closed by hand: nothing left for close() to do
                self.tab = None   # closed or navigated off the site: look again once
        raise WebUnavailable("the unusualwhales.com tab keeps closing or navigating away")

    # -- requests ----------------------------------------------------------------
    def start(self, paths: Dict[str, str]) -> Dict[str, Any]:
        """Start GET PHX+path for every {label: path} in the tab, all at once; returns a handle for finish().
        The requests are on the wire when this returns."""
        with self._lock:
            if self.down:
                raise WebUnavailable(self.down)
            slot = "s" + uuid.uuid4().hex[:10]
            urls = {k: PHX + p for k, p in paths.items()}
            started = _utcnow()
            try:
                self._js(_START % (json.dumps(slot), json.dumps(urls), MAX_PARALLEL))
            except WebUnavailable as e:
                self.down = str(e)
                raise
            return {"slot": slot, "urls": urls, "started_at": started, "via": self.via}

    def finish(self, h: Dict[str, Any], timeout: float = 45.0) -> Dict[str, Dict[str, Any]]:
        """Wait for a started batch; returns {label: {url, status, body, error, via}} (body = parsed JSON or None).
        Raises WebUnavailable only when the batch as a whole failed (tab gone, logged out, no answer)."""
        slot, ref = h["slot"], "window.__uwweb[%s]" % json.dumps(h["slot"])
        with self._lock:
            try:
                deadline = time.time() + timeout
                while True:
                    st = json.loads(self._js(_STATUS % json.dumps(slot)) or "{}")
                    if st.get("gone"):
                        raise WebUnavailable("the unusualwhales.com tab reloaded during the request")
                    if st.get("done"):
                        break
                    if time.time() > deadline:
                        raise WebUnavailable(f"the site did not answer within {timeout:.0f}s")
                    time.sleep(0.3)
                if st.get("error"):
                    raise WebUnavailable(st["error"])
                text = "".join(self._js("%s.text.slice(%d, %d)" % (ref, i, i + CHUNK)) or ""
                               for i in range(0, st.get("n") or 0, CHUNK))
            finally:
                try:
                    self._js("(() => { if (window.__uwweb) delete %s; return 'ok'; })()" % ref)
                except WebUnavailable:
                    pass
        out: Dict[str, Dict[str, Any]] = {}
        for k, r in json.loads(text).items():
            res = {"url": h["urls"][k], "status": r.get("status"), "fetched_at": h["started_at"], "body": None,
                   "error": r.get("error"), "via": h.get("via")}
            if res["error"] is None and r.get("status") != 200:
                res["error"] = f"HTTP {r.get('status')} from the site: {(r.get('text') or '')[:160]!r}"
            if res["error"] is None:
                try:
                    res["body"] = json.loads(r.get("text") or "")
                except ValueError:
                    res["error"] = f"the site answered non-JSON: {(r.get('text') or '')[:160]!r}"
            out[k] = res
        return out

    def request(self, path: str, timeout: float = 45.0) -> Dict[str, Any]:
        """One GET; raises WebUnavailable on any failure."""
        r = self.finish(self.start({"r": path}), timeout)["r"]
        if r["error"]:
            raise WebUnavailable(r["error"])
        return r


def site_sessions(web: "UWWeb", ticker: str = "SPY") -> list:
    """Trading sessions of the last year, oldest first, from the site's own close-price series (the stock pages'
    /api/ticker/<T>/close-prices/1Y, newest first there): the calendar without the API (ZZ 2026-11-30 "do not use api
    token")."""
    body = web.request(f"/api/ticker/{ticker}/close-prices/1Y")["body"]
    days = sorted({r["date"] for r in (body.get("data") if isinstance(body, dict) else None) or [] if r.get("date")})
    if not days:
        raise WebUnavailable(f"the site's {ticker} close prices are empty")
    return days


def price_group_path(ticker: str) -> str:
    """The large-trades "Price Group" request: latest session's off-lit / lit volume (and option volume) per price."""
    return f"/api/flow/levels/{ticker}/volume-price-group"


def dark_levels_path(ticker: str, day_range: int) -> str:
    """The stock Dark Pool page's request: off-lit / lit volume per price summed over the latest day_range + 1 sessions."""
    return f"/api/flow/dark/price_levels/{ticker}?day_range={day_range}"


if __name__ == "__main__":   # python3 -m uwsf.uwweb NVDA [dicloak|zoey]: the site's latest session for a ticker
    T = (sys.argv[1] if len(sys.argv) > 1 else "NVDA").upper()
    r = UWWeb(open_tab=False, browsers=tuple(sys.argv[2:]) or BROWSERS).request(price_group_path(T))
    rows = r["body"].get("stock_price_vol") or []
    print(f"{T} {r['body'].get('date')} · {len(rows)} buckets · dark {sum(float(x['dark_pool_volume']) for x in rows):,.0f}"
          f" · fetched {r['fetched_at']} via {NAMES.get(r['via'], r['via'])}")
