from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

import requests
import yt_dlp


AI_PROVIDERS: list[tuple[str, str, str]] = [
    ("gemini", "Gemini 4 Hydrogen (Google AI)", "gemini-4-hydrogen"),
    ("openai", "ChatGPT / GPT-6 Luna (OpenAI)", "gpt-6-luna"),
    ("anthropic", "Claude 5.5 Haiku (Anthropic)", "claude-haiku-5-5"),
    ("deepseek", "DeepSeek Flash / V4 (DeepSeek)", "deepseek-flash"),
    ("grok", "Grok 4.3 (xAI)", "grok-4.3"),
]

AI_PROVIDER_MODELS: dict[str, list[str]] = {
    "gemini": ["gemini-4-hydrogen", "gemini-3.8-flash", "gemini-3.5-flash-lite"],
    "openai": ["gpt-6-luna", "gpt-6.2-sol", "gpt-5-mini", "gpt-4.1-mini"],
    "anthropic": ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-sonnet-4-6"],
    "deepseek": ["deepseek-flash", "deepseek-v4-pro", "deepseek-chat"],
    "grok": ["grok-4.3", "grok-4.7", "grok-4.1-fast"],
}


class _ModelFallbackError(RuntimeError):
    """Raised when an API rejects a specific model ID (400/404) so fallback can run."""


@dataclass
class YouTubeCandidate:
    index: int
    title: str
    channel: str
    duration_sec: int
    views: int
    url: str
    thumbnail_url: str = ""
    strict_score: float | None = None


@dataclass
class AIComparisonResult:
    provider: str
    model_used: str
    recommended_index: int
    verdict: str
    confidence: int
    summary: str
    title_match: str
    artist_channel_match: str
    duration_delta: str
    version_notes: str
    candidates: list[dict[str, Any]] = field(default_factory=list)


def _format_dur(sec: int) -> str:
    if sec <= 0:
        return "0:00"
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def fetch_youtube_candidates(query: str, limit: int = 6) -> list[dict[str, Any]]:
    """Search YouTube via yt-dlp and return structured candidate dictionaries."""
    clean_q = query.strip()
    if not clean_q:
        return []
    search_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    candidates: list[dict[str, Any]] = []
    with yt_dlp.YoutubeDL(search_opts) as ydl:
        res = ydl.extract_info(f"ytsearch{limit}:{clean_q}", download=False)
    entries = (res or {}).get("entries") or []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        vid_url = entry.get("url") or entry.get("webpage_url") or ""
        if vid_url and not str(vid_url).startswith("http"):
            vid_url = f"https://www.youtube.com/watch?v={vid_url}"
        if not vid_url:
            continue
        thumbs = entry.get("thumbnails") or []
        thumb = entry.get("thumbnail") or (thumbs[-1].get("url", "") if thumbs else "")
        candidates.append(
            {
                "index": len(candidates),
                "title": str(entry.get("title") or "Untitled"),
                "channel": str(entry.get("uploader") or entry.get("channel") or "Unknown Channel"),
                "duration_sec": int(entry.get("duration") or 0),
                "views": int(entry.get("view_count") or 0),
                "url": str(vid_url),
                "thumbnail_url": str(thumb or ""),
                "description": str(entry.get("description") or "")[:240],
            }
        )
    return candidates


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        brace = re.search(r"\{.*\}", text, re.DOTALL)
        if brace:
            text = brace.group(0)
    return json.loads(text)


def _build_comparison_prompt(
    source_platform: str,
    source_track: dict[str, Any],
    candidates: list[dict[str, Any]],
) -> str:
    src_dur = _format_dur(int(source_track.get("duration_sec") or 0))
    cand_lines = []
    for c in candidates:
        cand_lines.append(
            f"- Candidate [{c['index']}]: title=\"{c['title']}\" | channel=\"{c['channel']}\" "
            f"| duration={_format_dur(int(c.get('duration_sec') or 0))} ({c.get('duration_sec', 0)}s) "
            f"| views={c.get('views', 0)}"
        )
    return (
        "You are a music metadata verification assistant for a media downloader.\n"
        f"Compare the source song on {source_platform} against these YouTube candidates BEFORE downloading.\n\n"
        "SOURCE TRACK:\n"
        f"- Title: {source_track.get('title', '')}\n"
        f"- Artist: {source_track.get('artist', '')}\n"
        f"- Album: {source_track.get('album', '')}\n"
        f"- Duration: {src_dur} ({source_track.get('duration_sec', 0)}s)\n\n"
        "YOUTUBE CANDIDATES:\n"
        + "\n".join(cand_lines)
        + "\n\n"
        "Respond ONLY with a valid JSON object matching this exact schema:\n"
        "{\n"
        '  "recommended_index": <integer index of best candidate, or -1 if none match>,\n'
        '  "verdict": <one of "Exact Match", "Likely Match", "Remix / Cover Warning", "Mismatch">,\n'
        '  "confidence": <integer 0 to 100>,\n'
        '  "summary": <1-2 sentence explanation comparing the song across both platforms>,\n'
        '  "title_match": <short comparison of track title vs YouTube title>,\n'
        '  "artist_channel_match": <short comparison of artist vs channel/Topic uploader>,\n'
        '  "duration_delta": <e.g. "+1s (Exact)" or "+45s (Extended video intro)">,\n'
        '  "version_notes": <e.g. "Official Topic audio", "Music video with intro", "Cover/Remix detected">\n'
        "}"
    )


def _call_gemini(api_key: str, model: str, prompt: str) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    resp = requests.post(
        url,
        headers={"Content-Type": "application/json", "x-goog-api-key": api_key},
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
        },
        timeout=30,
    )
    if not resp.ok:
        msg = f"Gemini API error ({resp.status_code}): {resp.text[:300]}"
        if resp.status_code in (400, 404):
            raise _ModelFallbackError(msg)
        raise RuntimeError(msg)
    data = resp.json()
    parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
    return "".join(p.get("text", "") for p in parts)


def _call_openai_compat(
    endpoint: str,
    api_key: str,
    model: str,
    prompt: str,
    label: str,
    allow_temperature: bool = True,
) -> str:
    payload: dict[str, Any] = {
        "model": model,
        "messages": [
            {"role": "system", "content": "Return strictly valid JSON only."},
            {"role": "user", "content": prompt},
        ],
    }
    if allow_temperature:
        payload["temperature"] = 0.1

    resp = requests.post(
        endpoint,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        json=payload,
        timeout=30,
    )
    # Modern GPT-5/GPT-6 reasoning models reject custom temperature; retry without it
    if resp.status_code == 400 and allow_temperature and "temperature" in resp.text.lower():
        payload.pop("temperature", None)
        resp = requests.post(
            endpoint,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            json=payload,
            timeout=30,
        )
    if not resp.ok:
        msg = f"{label} API error ({resp.status_code}): {resp.text[:300]}"
        if resp.status_code in (400, 404):
            raise _ModelFallbackError(msg)
        raise RuntimeError(msg)
    data = resp.json()
    return data["choices"][0]["message"]["content"]


def _call_anthropic(api_key: str, model: str, prompt: str) -> str:
    resp = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={
            "Content-Type": "application/json",
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
        },
        json={
            "model": model,
            "max_tokens": 512,
            "temperature": 0.1,
            "messages": [{"role": "user", "content": prompt}],
        },
        timeout=30,
    )
    if not resp.ok:
        msg = f"Claude API error ({resp.status_code}): {resp.text[:300]}"
        if resp.status_code in (400, 404):
            raise _ModelFallbackError(msg)
        raise RuntimeError(msg)
    data = resp.json()
    blocks = data.get("content") or []
    return "".join(b.get("text", "") for b in blocks if b.get("type") == "text")


def _invoke_provider(prov: str, api_key: str, model: str, prompt: str) -> str:
    if prov == "gemini":
        return _call_gemini(api_key, model, prompt)
    if prov == "openai":
        use_temp = not model.startswith(("gpt-5", "gpt-6", "o1", "o3", "o4"))
        return _call_openai_compat(
            "https://api.openai.com/v1/chat/completions",
            api_key,
            model,
            prompt,
            "OpenAI",
            allow_temperature=use_temp,
        )
    if prov == "anthropic":
        return _call_anthropic(api_key, model, prompt)
    if prov == "deepseek":
        return _call_openai_compat(
            "https://api.deepseek.com/chat/completions",
            api_key,
            model,
            prompt,
            "DeepSeek",
        )
    if prov == "grok":
        return _call_openai_compat(
            "https://api.x.ai/v1/chat/completions",
            api_key,
            model,
            prompt,
            "Grok",
        )
    raise ValueError(f"Unsupported AI provider: {prov}")


def compare_platforms_with_ai(
    provider: str,
    api_key: str,
    source_track: dict[str, Any],
    candidates: list[dict[str, Any]],
    source_platform: str = "Spotify",
) -> AIComparisonResult:
    key = (api_key or "").strip()
    if not key:
        raise ValueError("Please enter an API key for the selected AI provider.")
    if not candidates:
        raise ValueError("No YouTube candidates available to compare.")

    prov = (provider or "gemini").strip().lower()
    if prov not in AI_PROVIDER_MODELS:
        raise ValueError(f"Unsupported AI provider: {provider}")

    models = AI_PROVIDER_MODELS[prov]
    prompt = _build_comparison_prompt(source_platform, source_track, candidates)

    raw = ""
    model_used = models[0]
    last_err: Exception | None = None
    for candidate_model in models:
        try:
            raw = _invoke_provider(prov, key, candidate_model, prompt)
            model_used = candidate_model
            last_err = None
            break
        except _ModelFallbackError as exc:
            last_err = exc
            continue
    if last_err is not None:
        raise RuntimeError(str(last_err))

    parsed = _extract_json_object(raw)
    rec_idx = int(parsed.get("recommended_index", 0))
    if rec_idx < -1 or rec_idx >= len(candidates):
        rec_idx = 0

    return AIComparisonResult(
        provider=prov,
        model_used=model_used,
        recommended_index=rec_idx,
        verdict=str(parsed.get("verdict") or "Likely Match"),
        confidence=max(0, min(100, int(parsed.get("confidence", 80)))),
        summary=str(parsed.get("summary") or "Compared track metadata across both platforms."),
        title_match=str(parsed.get("title_match") or "Matched"),
        artist_channel_match=str(parsed.get("artist_channel_match") or "Verified"),
        duration_delta=str(parsed.get("duration_delta") or "0s"),
        version_notes=str(parsed.get("version_notes") or "Standard audio"),
        candidates=candidates,
    )
