from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from typing import List
from urllib.parse import urlparse

import requests
from requests.adapters import HTTPAdapter

SPOTIFY_URL_RE = re.compile(
    r"https?://open\.spotify\.com/(?:intl-[a-z-]+/)?(track|album|playlist)/([A-Za-z0-9]+)"
)
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    )
}
_THREAD_LOCAL = threading.local()


def _get_session() -> requests.Session:
    sess = getattr(_THREAD_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update(HEADERS)
        adapter = HTTPAdapter(pool_connections=16, pool_maxsize=16)
        sess.mount("https://", adapter)
        sess.mount("http://", adapter)
        _THREAD_LOCAL.session = sess
    return sess


@dataclass
class SpotifyTrack:
    title: str
    artist: str
    album: str = ""
    duration_ms: int = 0
    cover_url: str = ""
    track_url: str = ""

    @property
    def artists_list(self) -> list[str]:
        parts = [p.strip() for p in re.split(r",|&|\bfeat\.?\b|\bft\.?\b", self.artist, flags=re.I)]
        return [p for p in parts if p]

    @property
    def primary_artist(self) -> str:
        artists = self.artists_list
        return artists[0] if artists else self.artist.strip()

    @property
    def search_query(self) -> str:
        if self.primary_artist:
            return f"{self.primary_artist} - {self.title}"
        return self.title

    @property
    def display_name(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


@dataclass
class SpotifyCollection:
    kind: str  # "track", "album", "playlist"
    title: str
    subtitle: str
    cover_url: str
    tracks: List[SpotifyTrack]


def is_spotify_url(url: str) -> bool:
    return bool(SPOTIFY_URL_RE.search(url.strip()))


def _extract_next_data(html: str) -> dict | None:
    match = re.search(
        r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    if not match:
        return None
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError:
        return None


def _parse_embed_entity(kind: str, item_id: str) -> SpotifyCollection:
    embed_url = f"https://open.spotify.com/embed/{kind}/{item_id}"
    resp = _get_session().get(embed_url, timeout=(8, 15))
    resp.raise_for_status()
    data = _extract_next_data(resp.text)
    if not data:
        raise ValueError("Could not extract metadata from Spotify embed page.")

    entity = (
        data.get("props", {})
        .get("pageProps", {})
        .get("state", {})
        .get("data", {})
        .get("entity", {})
    )
    if not entity:
        raise ValueError("Spotify entity metadata was empty.")

    title = entity.get("name") or entity.get("title") or "Spotify Item"
    cover_url = ""
    visual_identity = entity.get("visualIdentity", {})
    images = visual_identity.get("image") or []
    if images:
        cover_url = images[0].get("url", "")
    if not cover_url and entity.get("coverArt", {}).get("sources"):
        cover_url = entity["coverArt"]["sources"][0].get("url", "")

    tracks: List[SpotifyTrack] = []
    if kind == "track":
        artists = ", ".join(a.get("name", "") for a in entity.get("artists", []) if a.get("name"))
        if not artists:
            artists = entity.get("subtitle", "")
        tracks.append(
            SpotifyTrack(
                title=title,
                artist=artists,
                album="",
                duration_ms=int(entity.get("duration", 0) or 0),
                cover_url=cover_url,
                track_url=f"https://open.spotify.com/track/{item_id}",
            )
        )
        return SpotifyCollection(
            kind="track",
            title=title,
            subtitle=artists,
            cover_url=cover_url,
            tracks=tracks,
        )

    # Album or Playlist
    subtitle = re.sub(r"\s+", " ", (entity.get("subtitle") or "").replace("\xa0", " ")).strip()
    for t in entity.get("trackList", []):
        t_title = re.sub(r"\s+", " ", (t.get("title") or "Unknown Track").replace("\xa0", " ")).strip()
        raw_artists = t.get("artists")
        if isinstance(raw_artists, list) and raw_artists:
            t_artist = ", ".join(
                re.sub(r"\s+", " ", str(a.get("name") or "").replace("\xa0", " ")).strip()
                for a in raw_artists
                if a.get("name")
            )
        else:
            t_artist = re.sub(r"\s+", " ", (t.get("subtitle") or "").replace("\xa0", " ")).strip()
        t_dur = int(t.get("duration", 0) or 0)
        t_uri = t.get("uri", "")
        t_id = t_uri.split(":")[-1] if ":" in t_uri else ""
        tracks.append(
            SpotifyTrack(
                title=t_title,
                artist=t_artist,
                album=title if kind == "album" else "",
                duration_ms=t_dur,
                cover_url=cover_url,
                track_url=f"https://open.spotify.com/track/{t_id}" if t_id else "",
            )
        )

    if not tracks:
        raise ValueError(f"No tracks found in Spotify {kind}.")

    return SpotifyCollection(
        kind=kind,
        title=title,
        subtitle=subtitle or f"{len(tracks)} tracks",
        cover_url=cover_url,
        tracks=tracks,
    )


def resolve_spotify_url(url: str) -> SpotifyCollection:
    """Resolve a Spotify track, album, or playlist URL into tracks."""
    clean_url = url.strip()
    match = SPOTIFY_URL_RE.search(clean_url)
    if not match:
        parsed = urlparse(clean_url)
        raise ValueError(f"Unsupported Spotify URL: {parsed.path}")
    kind, item_id = match.group(1), match.group(2)
    return _parse_embed_entity(kind, item_id)
