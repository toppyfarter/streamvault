from __future__ import annotations

import atexit
import collections
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

SPOTIFY_URL_RE = re.compile(
    r"https?://(?:open|xpui\.app)\.spotify\.com/(?:intl-[a-z-]+/)?(?:user/[^/]+/)?(track|album|playlist)/([A-Za-z0-9]+)(?:\?[^\s\"'<>]*)?",
    re.IGNORECASE,
)
SPOTIFY_URI_RE = re.compile(
    r"spotify:(track|album|playlist):([A-Za-z0-9]{22})",
    re.IGNORECASE,
)
YOUTUBE_URL_RE = re.compile(
    r"https?://(?:(?:www|m|music)\.)?(?:youtube\.com/(?:watch\?[^\s\"'<>]+|playlist\?[^\s\"'<>]+|shorts/[A-Za-z0-9_-]+|live/[A-Za-z0-9_-]+)|youtu\.be/[A-Za-z0-9_-]+(?:\?[^\s\"'<>]*)?)",
    re.IGNORECASE,
)

BROWSER_EXES = {
    "chrome.exe",
    "msedge.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
    "firefox.exe",
    "waterfox.exe",
    "librewolf.exe",
    "zen.exe",
    "floorp.exe",
    "thorium.exe",
    "arc.exe",
    "chrome_proxy.exe",
    "msedge_proxy.exe",
}

SPOTIFY_IDLE_TITLES = {
    "",
    "spotify",
    "spotify free",
    "spotify premium",
    "advertisement",
}

_GUISTATE_LOCK = threading.Lock()
_GUISTATE_INIT_DONE = False
_GUISTATE_SEEN_URIS: set[str] = set()
_GUISTATE_LAST_MTIME: float = 0.0

_TITLE_CACHE_LOCK = threading.Lock()
_TITLE_RESOLVE_CACHE: dict[str, tuple[str, str] | None] = {}

_PLAYLIST_CACHE_LOCK = threading.Lock()
# playlist_url -> (timestamp, title_norm, track_urls_set, list[(core_title, norm_artist)])
_PLAYLIST_CACHE: dict[str, tuple[float, str, set[str], list[tuple[str, str]]]] = {}

_RECHECK_CACHE_LOCK = threading.Lock()
# (song_key, candidates_fingerprint) -> (timestamp, matched_playlist_url | None)
_SONG_PLAYLIST_RECHECK_CACHE: dict[tuple[str, str], tuple[float, str | None]] = {}

_DIAG_LOCK = threading.Lock()
_LAST_DIAGNOSTIC: str = ""
_REPORTED_DIAGNOSTIC: str = ""


def _record_diagnostic(msg: str) -> None:
    global _LAST_DIAGNOSTIC
    clean = (msg or "").strip()
    if not clean:
        return
    with _DIAG_LOCK:
        _LAST_DIAGNOSTIC = clean


def consume_last_detector_error() -> str | None:
    """Return a newly seen diagnostic message once, or None if nothing new."""
    global _REPORTED_DIAGNOSTIC
    with _DIAG_LOCK:
        if _LAST_DIAGNOSTIC and _LAST_DIAGNOSTIC != _REPORTED_DIAGNOSTIC:
            _REPORTED_DIAGNOSTIC = _LAST_DIAGNOSTIC
            return _LAST_DIAGNOSTIC
    return None


def _norm_text(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _core_song_title(title: str) -> str:
    stripped = re.sub(
        r"\s*[\(\[]\s*(?:feat\.?|ft\.?|with|remaster(?:ed)?|official.*|audio|lyric.*|video)\b[^\)\]]*[\)\]]",
        "",
        title or "",
        flags=re.IGNORECASE,
    )
    return _norm_text(stripped) or _norm_text(title)


def _clean_spotify_hint(raw: str) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"\s*\|\s*Spotify\s*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"\s*-\s*playlist by\s+.*$", "", s, flags=re.IGNORECASE)
    s = re.sub(r"^Spotify\s*[–-]\s*", "", s, flags=re.IGNORECASE)
    return s.strip()


def extract_youtube_list_id(url: str) -> str | None:
    """Return the YouTube playlist ID from a watch/youtu.be/playlist URL if shareable."""
    try:
        parsed = urlparse(url.strip())
        qs = parse_qs(parsed.query)
        list_ids = qs.get("list") or []
        list_id = list_ids[0].strip() if list_ids else ""
        if not list_id or list_id.upper() in ("WL", "LL") or len(list_id) < 8:
            return None
        return list_id
    except Exception:
        return None


@dataclass
class DetectedLink:
    url: str
    source: str  # "spotify" or "youtube"
    origin: str  # "Browser" or "Spotify App"
    dedupe_key: str


def extract_media_url(text: str) -> tuple[str, str] | None:
    """Extract and normalize a Spotify or YouTube song/video/playlist URL from raw text."""
    raw = (text or "").strip()
    if not raw:
        return None

    sp_match = SPOTIFY_URL_RE.search(raw)
    if sp_match:
        kind = sp_match.group(1).lower()
        item_id = sp_match.group(2)
        if kind == "track":
            try:
                parsed = urlparse(sp_match.group(0))
                qs = parse_qs(parsed.query)
                for key in ("context", "uri"):
                    for val in qs.get(key, []):
                        ctx_m = SPOTIFY_URI_RE.search(unquote(val))
                        if ctx_m and ctx_m.group(1).lower() in ("playlist", "album"):
                            return (
                                f"https://open.spotify.com/{ctx_m.group(1).lower()}/{ctx_m.group(2)}",
                                "spotify",
                            )
            except Exception:
                pass
        return f"https://open.spotify.com/{kind}/{item_id}", "spotify"

    sp_uri = SPOTIFY_URI_RE.search(raw)
    if sp_uri:
        kind = sp_uri.group(1).lower()
        item_id = sp_uri.group(2)
        return f"https://open.spotify.com/{kind}/{item_id}", "spotify"

    rel_sp = re.search(r"/(playlist|album|track)/([A-Za-z0-9]{22})\b", raw, re.IGNORECASE)
    if rel_sp and ("spotify" in raw.lower() or raw.startswith("/")):
        kind = rel_sp.group(1).lower()
        item_id = rel_sp.group(2)
        return f"https://open.spotify.com/{kind}/{item_id}", "spotify"

    yt_match = YOUTUBE_URL_RE.search(raw)
    if yt_match:
        url = yt_match.group(0).rstrip(").,;'\"")
        return url, "youtube"

    return None


_PS_HELPER_SCRIPT = r"""$ErrorActionPreference = 'Stop'
$code = @'
using System;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using System.Windows.Automation;

public static class SvUiaScanner
{
    private static readonly Regex MediaRegex = new Regex(
        @"(?i)((?:open|xpui\.app)\.spotify\.com/(?:intl-[a-z-]+/)?(?:user/[^/\s""'<>]+/)?(?:track|album|playlist)/[A-Za-z0-9]+(?:\?[^\s""'<>]+)?|spotify:(?:track|album|playlist):[A-Za-z0-9]{22}|(?:www\.|m\.|music\.)?youtube\.com/(?:watch\?[^\s""'<>]+|playlist\?[^\s""'<>]+|shorts/[A-Za-z0-9_-]+|live/[A-Za-z0-9_-]+)|youtu\.be/[A-Za-z0-9_-]+(?:\?[^\s""'<>]+)?)",
        RegexOptions.Compiled
    );

    private static readonly Regex SpotifyPlaylistOnlyRegex = new Regex(
        @"(?i)((?:open|xpui\.app)\.spotify\.com/(?:intl-[a-z-]+/)?(?:user/[^/\s""'<>]+/)?playlist/[A-Za-z0-9]+|spotify:playlist:[A-Za-z0-9]{22}|/playlist/[A-Za-z0-9]{22})",
        RegexOptions.Compiled
    );

    private static readonly Regex SpotifyAlbumRegex = new Regex(
        @"(?i)((?:open|xpui\.app)\.spotify\.com/(?:intl-[a-z-]+/)?album/[A-Za-z0-9]+|spotify:album:[A-Za-z0-9]{22}|/album/[A-Za-z0-9]{22})",
        RegexOptions.Compiled
    );

    private static readonly Regex SpotifyTrackRegex = new Regex(
        @"(?i)((?:open|xpui\.app)\.spotify\.com/(?:intl-[a-z-]+/)?track/[A-Za-z0-9]+|spotify:track:[A-Za-z0-9]{22}|/track/[A-Za-z0-9]{22})",
        RegexOptions.Compiled
    );

    private static readonly Regex SpotifyPlOrAlbumRegex = new Regex(
        @"(?i)((?:open|xpui\.app)\.spotify\.com/(?:intl-[a-z-]+/)?(?:user/[^/\s""'<>]+/)?(?:playlist|album)/[A-Za-z0-9]+|spotify:(?:playlist|album):[A-Za-z0-9]{22}|/(?:playlist|album)/[A-Za-z0-9]{22})",
        RegexOptions.Compiled
    );

    private struct QItem
    {
        public AutomationElement El;
        public int Depth;
        public QItem(AutomationElement el, int depth)
        {
            El = el;
            Depth = depth;
        }
    }

    private static string TryReadValue(AutomationElement el)
    {
        try
        {
            object pat;
            if (el.TryGetCurrentPattern(ValuePattern.Pattern, out pat))
            {
                ValuePattern vp = pat as ValuePattern;
                if (vp != null)
                {
                    return vp.Current.Value ?? "";
                }
            }
        }
        catch { }
        return "";
    }

    private static string CleanHint(string s)
    {
        if (string.IsNullOrEmpty(s)) return "";
        return s.Replace("\r", " ").Replace("\n", " ").Replace("|", " ").Trim();
    }

    public static string ScanBrowser(long hwndVal)
    {
        AutomationElement root = null;
        try
        {
            root = AutomationElement.FromHandle(new IntPtr(hwndVal));
        }
        catch
        {
            return "";
        }
        if (root == null) return "";

        TreeWalker walker = TreeWalker.ControlViewWalker;
        Queue<QItem> q = new Queue<QItem>();
        q.Enqueue(new QItem(root, 0));

        int budget = 3500;
        string docFallback = "";
        string addressHit = "";

        while (q.Count > 0 && budget > 0)
        {
            QItem cur = q.Dequeue();
            budget--;
            if (cur.El == null || cur.Depth > 18) continue;

            ControlType ct = null;
            try
            {
                ct = cur.El.Current.ControlType;
            }
            catch
            {
                continue;
            }

            if (ct == ControlType.Tab || ct == ControlType.TabItem ||
                ct == ControlType.MenuBar || ct == ControlType.Menu ||
                ct == ControlType.StatusBar || ct == ControlType.ToolTip ||
                ct == ControlType.ScrollBar || ct == ControlType.Thumb)
            {
                continue;
            }

            if (ct == ControlType.Document)
            {
                string docUrl = TryReadValue(cur.El);
                if (!string.IsNullOrEmpty(docUrl))
                {
                    Match dm = MediaRegex.Match(docUrl);
                    if (dm.Success && string.IsNullOrEmpty(docFallback))
                    {
                        docFallback = dm.Groups[1].Value;
                    }
                }
                continue;
            }

            if (ct == ControlType.Edit || ct == ControlType.ComboBox)
            {
                string val = TryReadValue(cur.El);
                if (!string.IsNullOrEmpty(val))
                {
                    Match m = MediaRegex.Match(val);
                    if (m.Success)
                    {
                        addressHit = m.Groups[1].Value;
                        break;
                    }
                }
                try
                {
                    string nm = cur.El.Current.Name ?? "";
                    if (!string.IsNullOrEmpty(nm))
                    {
                        Match m2 = MediaRegex.Match(nm);
                        if (m2.Success)
                        {
                            addressHit = m2.Groups[1].Value;
                            break;
                        }
                    }
                }
                catch { }
            }

            if (cur.Depth >= 18) continue;

            try
            {
                AutomationElement child = walker.GetFirstChild(cur.El);
                int childCap = 128;
                while (child != null && childCap > 0)
                {
                    childCap--;
                    q.Enqueue(new QItem(child, cur.Depth + 1));
                    try
                    {
                        child = walker.GetNextSibling(child);
                    }
                    catch
                    {
                        break;
                    }
                }
            }
            catch { }
        }

        string chosen = !string.IsNullOrEmpty(addressHit) ? addressHit : docFallback;
        if (!string.IsNullOrEmpty(chosen) &&
            chosen.IndexOf("open.spotify.com/track/", StringComparison.OrdinalIgnoreCase) >= 0 &&
            chosen.IndexOf("context=", StringComparison.OrdinalIgnoreCase) < 0)
        {
            string ctxPl = FindWebPlayingFromPlaylist(root);
            if (!string.IsNullOrEmpty(ctxPl))
            {
                return ctxPl;
            }
        }
        return chosen;
    }

    private static string FindWebPlayingFromPlaylist(AutomationElement root)
    {
        try
        {
            Condition cond = new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Hyperlink);
            AutomationElementCollection links = root.FindAll(TreeScope.Descendants, cond);
            int maxCheck = Math.Min(links.Count, 200);
            TreeWalker walker = TreeWalker.ControlViewWalker;
            for (int i = 0; i < maxCheck; i++)
            {
                AutomationElement link = links[i];
                string val = TryReadValue(link);
                if (string.IsNullOrEmpty(val)) continue;
                Match pm = SpotifyPlOrAlbumRegex.Match(val);
                if (!pm.Success) continue;

                string nm = "";
                string pnm = "";
                try { nm = link.Current.Name ?? ""; } catch { }
                try
                {
                    AutomationElement parent = walker.GetParent(link);
                    if (parent != null) pnm = parent.Current.Name ?? "";
                }
                catch { }
                string combined = (nm + " " + pnm).ToLowerInvariant();
                if (combined.Contains("playing from") || combined.Contains("now playing"))
                {
                    return pm.Groups[1].Value;
                }
            }
        }
        catch { }
        return "";
    }

    private static bool IsGenericSpotifyBadge(string low)
    {
        return low == "playlist" || low == "public playlist" || low == "private playlist" ||
               low == "collaborative playlist" || low == "album" || low == "ep" || low == "single" ||
               low == "spotify" || low == "play" || low == "pause";
    }

    private static void CollectSiblingHeadings(AutomationElement badgeEl, TreeWalker walker, List<string> hints)
    {
        try
        {
            AutomationElement container = walker.GetParent(badgeEl);
            if (container == null) return;
            AutomationElement grand = walker.GetParent(container);
            AutomationElement scopeRoot = grand != null ? grand : container;

            Queue<QItem> subQ = new Queue<QItem>();
            subQ.Enqueue(new QItem(scopeRoot, 0));
            int subBudget = 45;
            while (subQ.Count > 0 && subBudget > 0 && hints.Count < 8)
            {
                QItem item = subQ.Dequeue();
                subBudget--;
                if (item.El == null || item.Depth > 4) continue;
                try
                {
                    string txt = CleanHint(item.El.Current.Name ?? "");
                    string low = txt.ToLowerInvariant();
                    if (!string.IsNullOrEmpty(txt) && txt.Length >= 2 && txt.Length <= 120 &&
                        !IsGenericSpotifyBadge(low) && !hints.Contains(txt))
                    {
                        hints.Add(txt);
                    }
                    AutomationElement ch = walker.GetFirstChild(item.El);
                    int cap = 24;
                    while (ch != null && cap > 0)
                    {
                        cap--;
                        subQ.Enqueue(new QItem(ch, item.Depth + 1));
                        try { ch = walker.GetNextSibling(ch); } catch { break; }
                    }
                }
                catch { }
            }
        }
        catch { }
    }

    public static string ScanSpotify(long hwndVal)
    {
        AutomationElement root = null;
        try
        {
            root = AutomationElement.FromHandle(new IntPtr(hwndVal));
        }
        catch
        {
            return "";
        }
        if (root == null) return "";

        TreeWalker walker = TreeWalker.ControlViewWalker;
        Queue<QItem> q = new Queue<QItem>();
        q.Enqueue(new QItem(root, 0));

        int budget = 5500;
        string albumFallback = "";
        string trackFallback = "";
        string docTitle = "";
        string viewKind = "";
        List<string> hints = new List<string>();

        while (q.Count > 0 && budget > 0)
        {
            QItem cur = q.Dequeue();
            budget--;
            if (cur.El == null || cur.Depth > 18) continue;

            ControlType ct = null;
            string nm = "";
            string hp = "";
            string aid = "";
            string ist = "";
            try
            {
                ct = cur.El.Current.ControlType;
                nm = cur.El.Current.Name ?? "";
                hp = cur.El.Current.HelpText ?? "";
                aid = cur.El.Current.AutomationId ?? "";
                ist = cur.El.Current.ItemStatus ?? "";
            }
            catch
            {
                continue;
            }

            if (ct == ControlType.MenuBar || ct == ControlType.Menu ||
                ct == ControlType.ToolTip || ct == ControlType.ScrollBar ||
                ct == ControlType.Thumb)
            {
                continue;
            }

            if (ct == ControlType.Document && !string.IsNullOrEmpty(nm) &&
                !nm.Equals("Spotify", StringComparison.OrdinalIgnoreCase))
            {
                if (string.IsNullOrEmpty(docTitle)) docTitle = CleanHint(nm);
            }

            string val = TryReadValue(cur.El);
            string[] fields = new string[] { val, nm, hp, aid, ist };
            for (int f = 0; f < fields.Length; f++)
            {
                string field = fields[f];
                if (string.IsNullOrEmpty(field)) continue;

                Match mp = SpotifyPlaylistOnlyRegex.Match(field);
                if (mp.Success)
                {
                    return "URI:" + mp.Groups[1].Value;
                }
                if (string.IsNullOrEmpty(albumFallback))
                {
                    Match ma = SpotifyAlbumRegex.Match(field);
                    if (ma.Success)
                    {
                        albumFallback = ma.Groups[1].Value;
                    }
                }
                if (string.IsNullOrEmpty(trackFallback))
                {
                    Match mt = SpotifyTrackRegex.Match(field);
                    if (mt.Success)
                    {
                        trackFallback = mt.Groups[1].Value;
                    }
                }
            }

            if (!string.IsNullOrEmpty(nm))
            {
                string low = nm.Trim().ToLowerInvariant();
                if (low.StartsWith("playing from "))
                {
                    if (low.Contains("playlist")) viewKind = "playlist";
                    else if (low.Contains("album") && string.IsNullOrEmpty(viewKind)) viewKind = "album";
                    string h = CleanHint(nm.Substring(13));
                    if (!string.IsNullOrEmpty(h) && hints.Count < 8 && !hints.Contains(h))
                    {
                        hints.Add(h);
                    }
                }
                else if (low == "playlist" || low == "public playlist" || low == "private playlist" || low == "collaborative playlist")
                {
                    viewKind = "playlist";
                    CollectSiblingHeadings(cur.El, walker, hints);
                }
                else if ((low == "album" || low == "ep" || low == "single") && string.IsNullOrEmpty(viewKind))
                {
                    viewKind = "album";
                    CollectSiblingHeadings(cur.El, walker, hints);
                }
            }

            if (ct == ControlType.Table || ct == ControlType.DataGrid)
            {
                continue;
            }
            if (cur.Depth >= 18) continue;

            try
            {
                AutomationElement child = walker.GetFirstChild(cur.El);
                int childCap = 512;
                while (child != null && childCap > 0)
                {
                    childCap--;
                    q.Enqueue(new QItem(child, cur.Depth + 1));
                    try
                    {
                        child = walker.GetNextSibling(child);
                    }
                    catch
                    {
                        break;
                    }
                }
            }
            catch { }
        }

        if (!string.IsNullOrEmpty(docTitle) && !hints.Contains(docTitle))
        {
            hints.Insert(0, docTitle);
        }
        return "CTX:" + viewKind + "||HINTS:" + string.Join("|", hints.ToArray()) + "||ALB:" + albumFallback + "||TRK:" + trackFallback;
    }
}
'@

try {
    Add-Type -TypeDefinition $code -ReferencedAssemblies @('UIAutomationClient', 'UIAutomationTypes') -ErrorAction Stop
    Write-Output "__READY__"
    [Console]::Out.Flush()
} catch {
    Write-Output ("__ERR__INIT: " + $_.Exception.Message)
    [Console]::Out.Flush()
    exit 1
}

while ($null -ne ($line = [Console]::In.ReadLine())) {
    $line = $line.Trim()
    if ($line -eq '__QUIT__') { break }
    $found = ""
    try {
        if ($line.StartsWith('B:')) {
            $rawList = $line.Substring(2).Split(',')
            foreach ($hStr in $rawList) {
                if (-not $hStr) { continue }
                $hv = [int64]$hStr
                $hit = [SvUiaScanner]::ScanBrowser($hv)
                if ($hit) {
                    $found = $hit
                    break
                }
            }
        } elseif ($line.StartsWith('S:')) {
            $rawList = $line.Substring(2).Split(',')
            foreach ($hStr in $rawList) {
                if (-not $hStr) { continue }
                $hv = [int64]$hStr
                $hit = [SvUiaScanner]::ScanSpotify($hv)
                if ($hit) {
                    $found = $hit
                    break
                }
            }
        }
    } catch {
        Write-Output ("__ERR__QUERY: " + $_.Exception.Message)
        [Console]::Out.Flush()
        continue
    }
    Write-Output ("__RES__" + $found)
    [Console]::Out.Flush()
}
"""


class _PersistentUiaScanner:
    """Keeps a single background PowerShell UIAutomation session alive via a temp .ps1 file."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._ready = False
        self._script_path: Path | None = None
        self._stderr_lines: collections.deque[str] = collections.deque(maxlen=20)
        self._stderr_thread: threading.Thread | None = None

    def _drain_stderr(self, proc: subprocess.Popen[str]) -> None:
        if not proc.stderr:
            return
        try:
            for line in proc.stderr:
                s = line.strip()
                if s:
                    self._stderr_lines.append(s)
        except Exception:
            pass

    def _ensure_started(self) -> bool:
        if sys.platform != "win32":
            return False
        if self._proc is not None and self._proc.poll() is None and self._ready:
            return True
        self.close()
        try:
            script_file = Path(tempfile.gettempdir()) / f"streamvault_uia_{os.getpid()}.ps1"
            script_file.write_text(_PS_HELPER_SCRIPT, encoding="utf-8")
            self._script_path = script_file
            self._stderr_lines.clear()

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                [
                    "powershell",
                    "-NoProfile",
                    "-NonInteractive",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    str(script_file),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            self._stderr_thread = threading.Thread(
                target=self._drain_stderr, args=(self._proc,), daemon=True
            )
            self._stderr_thread.start()

            assert self._proc.stdout is not None
            deadline = time.monotonic() + 12.0
            while time.monotonic() < deadline:
                line = self._proc.stdout.readline()
                if not line:
                    break
                s = line.strip()
                if s == "__READY__":
                    self._ready = True
                    return True
                if s.startswith("__ERR__"):
                    _record_diagnostic(f"UIAutomation helper failed: {s[7:]}")
                    break

            err_tail = " | ".join(self._stderr_lines)
            if err_tail:
                _record_diagnostic(f"UIAutomation helper exited: {err_tail[-300:]}")
            else:
                _record_diagnostic("UIAutomation helper did not signal ready.")
        except Exception as exc:
            _record_diagnostic(f"Failed to start UIAutomation helper: {exc}")
        self.close()
        return False

    def query(self, command: str) -> str:
        with self._lock:
            if not self._ensure_started():
                return ""
            assert self._proc is not None and self._proc.stdin is not None and self._proc.stdout is not None
            try:
                self._proc.stdin.write(command + "\n")
                self._proc.stdin.flush()
                while True:
                    line = self._proc.stdout.readline()
                    if not line:
                        err_tail = " | ".join(self._stderr_lines)
                        if err_tail:
                            _record_diagnostic(f"UIAutomation stream ended: {err_tail[-240:]}")
                        self.close()
                        return ""
                    s = line.strip()
                    if s.startswith("__RES__"):
                        return s[7:]
                    if s.startswith("__ERR__"):
                        _record_diagnostic(f"UIAutomation query error: {s[7:]}")
                        return ""
            except Exception as exc:
                _record_diagnostic(f"UIAutomation query exception: {exc}")
                self.close()
                return ""

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        self._ready = False
        if proc is not None:
            try:
                if proc.stdin and proc.poll() is None:
                    proc.stdin.write("__QUIT__\n")
                    proc.stdin.flush()
                proc.terminate()
            except Exception:
                pass
        if self._script_path is not None:
            try:
                self._script_path.unlink(missing_ok=True)
            except OSError:
                pass
            self._script_path = None


_SCANNER = _PersistentUiaScanner()
atexit.register(_SCANNER.close)


def shutdown_auto_detector() -> None:
    """Cleanly terminate the background UIAutomation helper process."""
    _SCANNER.close()


def _enum_media_windows() -> tuple[list[int], list[int], str | None]:
    """Return (browser_hwnds_fg_first, spotify_hwnds, active_spotify_track_title)."""
    if sys.platform != "win32":
        return [], [], None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32

        enum_proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        user32.GetForegroundWindow.argtypes = []
        user32.GetForegroundWindow.restype = wintypes.HWND

        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL

        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int

        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.GetWindowTextW.restype = ctypes.c_int

        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD

        user32.EnumWindows.argtypes = [enum_proc_type, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL

        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE

        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        fg_hwnd = int(user32.GetForegroundWindow() or 0)

        browsers: list[int] = []
        spotify_hwnds: list[int] = []
        spotify_titles: list[str] = []

        @enum_proc_type
        def _enum_cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True

            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            hproc = kernel32.OpenProcess(0x1000, False, pid.value)
            if not hproc:
                return True
            exe_name = ""
            try:
                exe_buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(hproc, 0, exe_buf, ctypes.byref(size)):
                    exe_name = os.path.basename(exe_buf.value).lower()
            finally:
                kernel32.CloseHandle(hproc)

            hwnd_int = int(hwnd)
            if exe_name in BROWSER_EXES:
                if hwnd_int == fg_hwnd:
                    browsers.insert(0, hwnd_int)
                else:
                    browsers.append(hwnd_int)
            elif exe_name == "spotify.exe":
                if hwnd_int == fg_hwnd:
                    spotify_hwnds.insert(0, hwnd_int)
                else:
                    spotify_hwnds.append(hwnd_int)
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.strip()
                if title and title.lower() not in SPOTIFY_IDLE_TITLES and " - " in title:
                    spotify_titles.append(title)
            return True

        user32.EnumWindows(_enum_cb, 0)
        return browsers, spotify_hwnds, (spotify_titles[0] if spotify_titles else None)
    except Exception as exc:
        _record_diagnostic(f"Window enumeration error: {exc}")
        return [], [], None


def _spotify_data_roots() -> tuple[list[Path], list[Path]]:
    """Return (user_dirs, browser_dirs) for standard and Windows Store Spotify installs."""
    user_dirs: list[Path] = []
    browser_dirs: list[Path] = []
    appdata = os.environ.get("APPDATA")
    if appdata:
        u = Path(appdata) / "Spotify" / "Users"
        if u.is_dir():
            user_dirs.append(u)
    localappdata = os.environ.get("LOCALAPPDATA")
    if localappdata:
        b = Path(localappdata) / "Spotify" / "Browser"
        if b.is_dir():
            browser_dirs.append(b)
        pkg_root = Path(localappdata) / "Packages"
        if pkg_root.is_dir():
            for pkg in pkg_root.glob("SpotifyAB.SpotifyMusic*"):
                su = pkg / "LocalState" / "Spotify" / "Users"
                if su.is_dir():
                    user_dirs.append(su)
                sb = pkg / "LocalCache" / "Spotify" / "Browser"
                if sb.is_dir():
                    browser_dirs.append(sb)
    return user_dirs, browser_dirs


def _extract_uris_from_json_obj(obj: object, out: list[str]) -> None:
    if isinstance(obj, str):
        for m in re.finditer(r"spotify:(playlist|album):([A-Za-z0-9]{22})", obj):
            out.append(f"https://open.spotify.com/{m.group(1).lower()}/{m.group(2)}")
    elif isinstance(obj, dict):
        for v in obj.values():
            _extract_uris_from_json_obj(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _extract_uris_from_json_obj(item, out)


def _collect_spotify_candidate_playlists() -> tuple[list[str], list[str]]:
    """Gather (playlist_urls, album_urls) ordered by recency from Spotify Desktop local state."""
    user_dirs, browser_dirs = _spotify_data_roots()
    playlists: list[str] = []
    albums: list[str] = []
    seen: set[str] = set()

    def _add(url: str) -> None:
        if url in seen:
            return
        seen.add(url)
        if "/playlist/" in url:
            playlists.append(url)
        elif "/album/" in url:
            albums.append(url)

    # 1. Check Session Storage & Local Storage WAL logs (updated live while navigating Spotify Desktop)
    storage_files: list[tuple[float, Path]] = []
    for bdir in browser_dirs:
        for sub in ("Session Storage", "Local Storage/leveldb"):
            sdir = bdir / sub
            if not sdir.is_dir():
                continue
            for pat in ("*.log", "*.ldb"):
                for f in sdir.glob(pat):
                    try:
                        st = f.stat()
                        if 0 < st.st_size <= 16 * 1024 * 1024:
                            storage_files.append((st.st_mtime, f))
                    except OSError:
                        continue
    storage_files.sort(key=lambda pair: pair[0], reverse=True)
    for _mtime, sf in storage_files[:5]:
        try:
            data = sf.read_bytes()
            hits = re.findall(
                rb"(?:spotify:(playlist|album):|/+(playlist|album)/)([A-Za-z0-9]{22})",
                data,
            )
            for k1, k2, pid in reversed(hits):
                kind = (k1 or k2).decode("ascii", "ignore").lower()
                item_id = pid.decode("ascii", "ignore")
                if item_id:
                    _add(f"https://open.spotify.com/{kind}/{item_id}")
        except OSError:
            continue

    # 2. Check prefs for active/last-played context lines
    for udir in user_dirs:
        for prefs_file in udir.glob("*/prefs"):
            try:
                raw = prefs_file.read_text(encoding="utf-8", errors="ignore")
                lines = raw.splitlines()
                prioritized = [ln for ln in lines if "context" in ln.lower() or "last" in ln.lower()]
                for ln in prioritized + lines:
                    for m in re.finditer(r"spotify:(playlist|album):([A-Za-z0-9]{22})", ln):
                        _add(f"https://open.spotify.com/{m.group(1).lower()}/{m.group(2)}")
            except OSError:
                continue

    # 3. Check Browser/History SQLite DB
    for bdir in browser_dirs:
        hist = bdir / "History"
        if not hist.is_file():
            continue
        tmp_copy = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite") as tf:
                tmp_copy = Path(tf.name)
            shutil.copy2(hist, tmp_copy)
            conn = sqlite3.connect(str(tmp_copy))
            try:
                cur = conn.execute(
                    "SELECT url FROM urls WHERE url LIKE '%playlist/%' OR url LIKE '%album/%' "
                    "ORDER BY last_visit_time DESC LIMIT 30"
                )
                for (u,) in cur.fetchall():
                    ext = extract_media_url(str(u or ""))
                    if ext and ext[1] == "spotify" and ("/playlist/" in ext[0] or "/album/" in ext[0]):
                        _add(ext[0])
            finally:
                conn.close()
        except Exception:
            pass
        finally:
            if tmp_copy is not None:
                tmp_copy.unlink(missing_ok=True)

    # 4. Check guistate views/URIs (newest / tail entries first)
    for udir in user_dirs:
        for guistate in udir.glob("*/guistate"):
            try:
                raw = guistate.read_text(encoding="utf-8", errors="ignore")
                found: list[str] = []
                try:
                    parsed = json.loads(raw)
                    _extract_uris_from_json_obj(parsed, found)
                except Exception:
                    pass
                if not found:
                    for m in re.finditer(r"spotify:(playlist|album):([A-Za-z0-9]{22})", raw):
                        found.append(f"https://open.spotify.com/{m.group(1).lower()}/{m.group(2)}")
                for u in reversed(found):
                    _add(u)
            except OSError:
                continue

    return playlists, albums


def _read_spotify_guistate_change() -> str | None:
    """Detect newly opened Spotify playlist/album URIs when guistate updates on disk."""
    global _GUISTATE_INIT_DONE, _GUISTATE_LAST_MTIME

    user_dirs, _ = _spotify_data_roots()
    candidates = [g for d in user_dirs for g in d.glob("*/guistate") if g.is_file()]
    if not candidates:
        return None

    with _GUISTATE_LOCK:
        newest_mtime = 0.0
        all_uris: list[str] = []
        for guistate in candidates:
            try:
                st = guistate.stat()
                newest_mtime = max(newest_mtime, st.st_mtime)
                raw = guistate.read_text(encoding="utf-8", errors="ignore")
                for m in re.finditer(r"spotify:(playlist|album):([A-Za-z0-9]{22})", raw):
                    all_uris.append(f"spotify:{m.group(1).lower()}:{m.group(2)}")
            except OSError:
                continue

        if not _GUISTATE_INIT_DONE:
            _GUISTATE_INIT_DONE = True
            _GUISTATE_LAST_MTIME = newest_mtime
            _GUISTATE_SEEN_URIS.update(all_uris)
            pl_only = [u for u in all_uris if ":playlist:" in u]
            pick = pl_only[-1] if pl_only else (all_uris[-1] if all_uris else "")
            if pick and (time.time() - newest_mtime) < 15.0:
                last_parts = pick.split(":")
                return f"https://open.spotify.com/{last_parts[1]}/{last_parts[2]}"
            return None

        if newest_mtime <= _GUISTATE_LAST_MTIME:
            return None
        _GUISTATE_LAST_MTIME = newest_mtime

        new_uris = [u for u in all_uris if u not in _GUISTATE_SEEN_URIS]
        _GUISTATE_SEEN_URIS.update(all_uris)
        pl_new = [u for u in new_uris if ":playlist:" in u]
        pick_new = pl_new[-1] if pl_new else (new_uris[-1] if new_uris else "")
        if pick_new:
            parts = pick_new.split(":")
            return f"https://open.spotify.com/{parts[1]}/{parts[2]}"
    return None


def _get_cached_playlist_data(
    pl_url: str,
) -> tuple[str, set[str], list[tuple[str, str]]] | None:
    now = time.monotonic()
    with _PLAYLIST_CACHE_LOCK:
        cached = _PLAYLIST_CACHE.get(pl_url)
        if cached and (now - cached[0]) < 300.0:
            return cached[1], cached[2], cached[3]

    try:
        from core.spotify_resolver import resolve_spotify_url

        col = resolve_spotify_url(pl_url)
        title_norm = _norm_text(col.title)
        track_urls = {t.track_url for t in col.tracks if t.track_url}
        pairs = [(_core_song_title(t.title), _norm_text(t.artist)) for t in col.tracks]
        with _PLAYLIST_CACHE_LOCK:
            if len(_PLAYLIST_CACHE) > 96:
                _PLAYLIST_CACHE.clear()
            _PLAYLIST_CACHE[pl_url] = (now, title_norm, track_urls, pairs)
        return title_norm, track_urls, pairs
    except Exception:
        return None


def _recheck_song_in_spotify_playlists(
    sp_title: str | None,
    track_url: str | None,
    ui_hints: list[str],
    view_kind: str = "",
) -> str | None:
    """Recheck whether a detected Spotify song or active UI view belongs to a Spotify playlist."""
    playlist_candidates, album_candidates = _collect_spotify_candidate_playlists()
    candidates = playlist_candidates[:25]
    if view_kind != "playlist" and album_candidates:
        candidates = candidates + album_candidates[:5]
    if not candidates:
        return None

    cleaned_hints = [_clean_spotify_hint(h) for h in ui_hints]
    norm_hints = [_norm_text(h) for h in cleaned_hints if len(_norm_text(h)) >= 2]

    song_key = f"{view_kind}|{track_url or ''}|{sp_title or ''}|{'/'.join(norm_hints)}"
    fp = ",".join(candidates)
    now = time.monotonic()
    with _RECHECK_CACHE_LOCK:
        prev = _SONG_PLAYLIST_RECHECK_CACHE.get((song_key, fp))
        if prev and (now - prev[0]) < 120.0:
            return prev[1]

    artist_norm = ""
    song_core = ""
    if sp_title and " - " in sp_title:
        raw_art, raw_song = sp_title.split(" - ", 1)
        artist_norm = _norm_text(raw_art)
        song_core = _core_song_title(raw_song)

    best_url: str | None = None
    best_score = 0
    deadline = now + 7.5

    for idx, pl_url in enumerate(candidates):
        if time.monotonic() > deadline:
            break
        data = _get_cached_playlist_data(pl_url)
        if not data:
            continue
        pl_title_norm, track_urls, pairs = data

        score = 0
        if "/playlist/" in pl_url:
            score += 20  # Strictly prefer playlists over albums

        # 1. Exact/strong match against active Spotify UI heading ('friendlesscore')
        if pl_title_norm and norm_hints:
            if any(h == pl_title_norm for h in norm_hints):
                score += 120
            elif any(
                (len(pl_title_norm) >= 4 and pl_title_norm in h)
                or (len(h) >= 4 and h in pl_title_norm)
                for h in norm_hints
            ):
                score += 80

        # 2. Match exact track URL inside this playlist
        song_in_pl = False
        if track_url and track_url in track_urls:
            song_in_pl = True

        # 3. Match playing 'Artist - Song' inside this playlist
        if not song_in_pl and song_core and artist_norm:
            art_tokens = [w for w in artist_norm.split() if len(w) > 1]
            for tr_core, tr_art in pairs:
                if tr_core == song_core or (len(song_core) >= 4 and song_core in tr_core):
                    if artist_norm in tr_art or tr_art in artist_norm or (
                        art_tokens and any(tok in tr_art for tok in art_tokens)
                    ):
                        song_in_pl = True
                        break

        if song_in_pl:
            score += 55

        # Recency bonus for earlier candidates when scores tie
        recency_bonus = max(0, 15 - idx)
        total = score + recency_bonus if score >= 55 else 0

        if total > best_score:
            best_score = total
            best_url = pl_url
            # If both UI heading AND playing song matched a playlist, stop early
            if score >= 175:
                break

    with _RECHECK_CACHE_LOCK:
        if len(_SONG_PLAYLIST_RECHECK_CACHE) > 64:
            _SONG_PLAYLIST_RECHECK_CACHE.clear()
        _SONG_PLAYLIST_RECHECK_CACHE[(song_key, fp)] = (time.monotonic(), best_url)
    return best_url


def _resolve_spotify_title_to_media_url(artist_song: str) -> tuple[str, str] | None:
    """Resolve a Spotify Desktop 'Artist - Song' window title into a media URL (cached)."""
    with _TITLE_CACHE_LOCK:
        if artist_song in _TITLE_RESOLVE_CACHE:
            return _TITLE_RESOLVE_CACHE[artist_song]

    query = artist_song.replace(" - ", " ").strip()
    if not query:
        return None

    result: tuple[str, str] | None = None
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        )
    }
    try:
        import requests

        resp = requests.get(
            "https://open.spotify.com/search/" + requests.utils.quote(query),
            headers=headers,
            timeout=4,
        )
        if resp.ok:
            m = re.search(r"/track/([A-Za-z0-9]{22})", resp.text)
            if m:
                result = (f"https://open.spotify.com/track/{m.group(1)}", "spotify")
    except Exception:
        pass

    if result is None:
        try:
            import yt_dlp

            opts = {
                "quiet": True,
                "no_warnings": True,
                "extract_flat": True,
                "skip_download": True,
            }
            with yt_dlp.YoutubeDL(opts) as ydl:
                res = ydl.extract_info(f"ytsearch1:{artist_song}", download=False)
            entries = (res or {}).get("entries") or []
            if entries and isinstance(entries[0], dict):
                vid = entries[0].get("webpage_url") or entries[0].get("url") or entries[0].get("id")
                if vid:
                    v_str = str(vid)
                    if not v_str.startswith("http"):
                        v_str = f"https://www.youtube.com/watch?v={v_str}"
                    result = (v_str, "youtube")
        except Exception:
            pass

    with _TITLE_CACHE_LOCK:
        if len(_TITLE_RESOLVE_CACHE) > 128:
            _TITLE_RESOLVE_CACHE.clear()
        _TITLE_RESOLVE_CACHE[artist_song] = result
    return result


def detect_from_browser_and_apps() -> DetectedLink | None:
    """Scan open browsers and the Spotify desktop app for an active Spotify or YouTube playlist/song."""
    browser_hwnds, spotify_hwnds, sp_title = _enum_media_windows()

    if browser_hwnds:
        raw_hit = _SCANNER.query("B:" + ",".join(str(h) for h in browser_hwnds))
        if raw_hit:
            if not raw_hit.startswith(("http://", "https://", "spotify:", "/")):
                raw_hit = "https://" + raw_hit
            extracted = extract_media_url(raw_hit)
            if extracted:
                norm_url, source = extracted
                if source == "youtube":
                    list_id = extract_youtube_list_id(norm_url)
                    dedupe = f"browser:yt_list:{list_id}" if list_id else f"browser:{norm_url}"
                else:
                    dedupe = f"browser:{norm_url}"
                return DetectedLink(
                    url=norm_url,
                    source=source,
                    origin="Browser",
                    dedupe_key=dedupe,
                )

    if spotify_hwnds:
        sp_raw = _SCANNER.query("S:" + ",".join(str(h) for h in spotify_hwnds))
        view_kind = ""
        ui_hints: list[str] = []
        album_url: str | None = None
        track_url: str | None = None

        if sp_raw.startswith("URI:"):
            uri_raw = sp_raw[4:].strip()
            if uri_raw.startswith("/"):
                uri_raw = "https://open.spotify.com" + uri_raw
            elif not uri_raw.startswith(("http://", "https://", "spotify:")):
                uri_raw = "https://" + uri_raw
            extracted = extract_media_url(uri_raw)
            if extracted and "/playlist/" in extracted[0]:
                return DetectedLink(
                    url=extracted[0],
                    source="spotify",
                    origin="Spotify App",
                    dedupe_key=f"spotify_app:{extracted[0]}",
                )
        elif sp_raw.startswith("CTX:"):
            # CTX:<viewKind>||HINTS:<h1|h2>||ALB:<album>||TRK:<track>
            for part in sp_raw.split("||"):
                if part.startswith("CTX:"):
                    view_kind = part[4:].strip().lower()
                elif part.startswith("HINTS:"):
                    ui_hints = [h.strip() for h in part[6:].split("|") if h.strip()]
                elif part.startswith("ALB:"):
                    alb_raw = part[4:].strip()
                    if alb_raw:
                        if alb_raw.startswith("/"):
                            alb_raw = "https://open.spotify.com" + alb_raw
                        elif not alb_raw.startswith(("http://", "https://", "spotify:")):
                            alb_raw = "https://" + alb_raw
                        ext_alb = extract_media_url(alb_raw)
                        if ext_alb and "/album/" in ext_alb[0]:
                            album_url = ext_alb[0]
                elif part.startswith("TRK:"):
                    trk_raw = part[4:].strip()
                    if trk_raw:
                        if trk_raw.startswith("/"):
                            trk_raw = "https://open.spotify.com" + trk_raw
                        elif not trk_raw.startswith(("http://", "https://", "spotify:")):
                            trk_raw = "https://" + trk_raw
                        ext_trk = extract_media_url(trk_raw)
                        if ext_trk and "/track/" in ext_trk[0]:
                            track_url = ext_trk[0]

        # Recheck whether the playing song or active Spotify view belongs to a playlist
        rechecked_pl = _recheck_song_in_spotify_playlists(
            sp_title, track_url, ui_hints, view_kind=view_kind
        )
        if rechecked_pl:
            return DetectedLink(
                url=rechecked_pl,
                source="spotify",
                origin="Spotify App",
                dedupe_key=f"spotify_app:{rechecked_pl}",
            )

        gui_url = _read_spotify_guistate_change()
        if gui_url and (view_kind != "playlist" or "/playlist/" in gui_url):
            return DetectedLink(
                url=gui_url,
                source="spotify",
                origin="Spotify App",
                dedupe_key=f"spotify_app:{gui_url}",
            )

        # Only return an album URL if the user is actually viewing an Album, not a Playlist
        if album_url and view_kind != "playlist":
            return DetectedLink(
                url=album_url,
                source="spotify",
                origin="Spotify App",
                dedupe_key=f"spotify_app:{album_url}",
            )

        if track_url:
            return DetectedLink(
                url=track_url,
                source="spotify",
                origin="Spotify App",
                dedupe_key=f"spotify_app:{track_url}",
            )

        if sp_title:
            resolved = _resolve_spotify_title_to_media_url(sp_title)
            if resolved:
                url, src = resolved
                return DetectedLink(
                    url=url,
                    source=src,
                    origin="Spotify App",
                    dedupe_key=f"spotify_app:{sp_title}",
                )

    return None
