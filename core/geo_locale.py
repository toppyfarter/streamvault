from __future__ import annotations

import json
import locale
import urllib.request

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

# Comprehensive ISO 3166-1 alpha-2 country code -> StreamVault language code mapping
COUNTRY_TO_LANGUAGE: dict[str, str] = {
    "US": "en", "GB": "en", "AU": "en", "CA": "en", "NZ": "en", "SG": "en",
    "IE": "ga",
    "VN": "vi",
    "JP": "ja",
    "KR": "ko",
    "CN": "zh-CN",
    "TW": "zh-TW", "HK": "zh-TW", "MO": "zh-TW",
    "ES": "es", "MX": "es", "AR": "es", "CO": "es", "CL": "es", "PE": "es",
    "VE": "es", "EC": "es", "GT": "es", "CU": "es", "BO": "es", "DO": "es",
    "HN": "es", "PY": "es", "SV": "es", "NI": "es", "CR": "es", "PA": "es",
    "UY": "es", "PR": "es",
    "FR": "fr", "MC": "fr", "SN": "fr", "CI": "fr", "CM": "fr", "LU": "fr",
    "DE": "de", "AT": "de", "LI": "de", "CH": "de",
    "PT": "pt", "BR": "pt", "AO": "pt", "MZ": "pt", "CV": "pt",
    "IT": "it", "SM": "it", "VA": "it",
    "NL": "nl", "BE": "nl", "SR": "nl",
    "PL": "pl",
    "RU": "ru", "BY": "ru", "KG": "ru",
    "UA": "uk",
    "TR": "tr",
    "SA": "ar", "AE": "ar", "EG": "ar", "MA": "ar", "DZ": "ar", "IQ": "ar",
    "JO": "ar", "KW": "ar", "QA": "ar", "LB": "ar", "OM": "ar", "TN": "ar",
    "BH": "ar", "LY": "ar", "YE": "ar", "SY": "ar", "SD": "ar", "PS": "ar",
    "IL": "he",
    "IR": "fa", "AF": "fa", "TJ": "fa",
    "PK": "ur",
    "IN": "hi",
    "BD": "bn",
    "NP": "ne",
    "LK": "si",
    "TH": "th",
    "ID": "id",
    "MY": "ms", "BN": "ms",
    "PH": "tl",
    "MM": "my",
    "KH": "km",
    "LA": "lo",
    "MN": "mn",
    "SE": "sv",
    "NO": "no",
    "DK": "da",
    "FI": "fi",
    "IS": "is",
    "CZ": "cs",
    "SK": "sk",
    "SI": "sl",
    "HR": "hr",
    "BA": "bs",
    "RS": "sr", "ME": "sr",
    "BG": "bg",
    "RO": "ro", "MD": "ro",
    "HU": "hu",
    "GR": "el", "CY": "el",
    "AL": "sq", "XK": "sq",
    "MK": "mk",
    "LT": "lt",
    "LV": "lv",
    "EE": "et",
    "MT": "mt",
    "GE": "ka",
    "AM": "hy",
    "AZ": "az",
    "KZ": "kk",
    "UZ": "uz",
    "KE": "sw", "TZ": "sw", "UG": "sw",
    "ET": "am",
    "ZA": "af", "NA": "af",
}


def map_country_to_language(country_code: str | None, supported_codes: set[str]) -> str:
    if not country_code:
        return "en"
    code = COUNTRY_TO_LANGUAGE.get(country_code.strip().upper(), "en")
    return code if code in supported_codes else "en"


def _fallback_os_language(supported_codes: set[str]) -> str:
    try:
        loc, _ = locale.getlocale()
    except Exception:
        loc = None
    if not loc:
        try:
            loc = locale.getdefaultlocale()[0]  # type: ignore[deprecation]
        except Exception:
            loc = None
    if not loc:
        return "en"
    norm = loc.replace("_", "-")
    if norm in supported_codes:
        return norm
    lower = norm.lower()
    if lower.startswith("zh-tw") or lower.startswith("zh-hk") or lower.startswith("zh-hant"):
        return "zh-TW" if "zh-TW" in supported_codes else "en"
    if lower.startswith("zh"):
        return "zh-CN" if "zh-CN" in supported_codes else "en"
    base = lower.split("-")[0]
    for code in supported_codes:
        if code.lower() == base:
            return code
    return "en"


def _http_get_json(url: str, timeout: float) -> dict:
    headers = {"User-Agent": "StreamVault/1.2"}
    if requests is not None:
        resp = requests.get(url, headers=headers, timeout=timeout)
        resp.raise_for_status()
        return resp.json()
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def detect_ip_language(supported_codes: set[str], timeout: float = 3.0) -> tuple[str, str, str]:
    """Silently localize the user's public IP and return (lang_code, country_code, country_name)."""
    # Primary: ipwho.is (HTTPS, no key required)
    try:
        data = _http_get_json("https://ipwho.is/", timeout)
        if data.get("success") is not False and data.get("country_code"):
            cc = str(data["country_code"]).upper()
            cname = str(data.get("country") or cc)
            return map_country_to_language(cc, supported_codes), cc, cname
    except Exception:
        pass

    # Fallback: ip-api.com
    try:
        data = _http_get_json("http://ip-api.com/json/?fields=status,countryCode,country", timeout)
        if data.get("status") == "success" and data.get("countryCode"):
            cc = str(data["countryCode"]).upper()
            cname = str(data.get("country") or cc)
            return map_country_to_language(cc, supported_codes), cc, cname
    except Exception:
        pass

    # Offline fallback: OS locale
    return _fallback_os_language(supported_codes), "", ""
