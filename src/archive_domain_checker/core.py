"""Archive collection and evidence analysis, independent of the desktop UI."""
from __future__ import annotations

import gzip
import hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import io
import json
import re
import threading
import time
from datetime import datetime
from urllib.parse import quote, unquote, urlsplit

import requests
from bs4 import BeautifulSoup
from langdetect import DetectorFactory, detect_langs

DetectorFactory.seed = 0
VERSION = "1.5.0"
MAX_BYTES = 2_000_000
LANGUAGES = {"en": "Английский", "nl": "Нидерландский", "da": "Датский",
             "de": "Немецкий", "fr": "Французский", "es": "Испанский",
             "it": "Итальянский", "ru": "Русский", "uk": "Украинский",
             "pl": "Польский", "pt": "Португальский", "sv": "Шведский",
             "no": "Норвежский", "fi": "Финский", "zh-cn": "Китайский"}
PATTERNS = {
    "Gambling": r"\b(?:casino\w*|casinò|gambling|sportsbook\w*|betting|poker|jackpot\w*|roulette|slot\s+machines?|free\s+spins|no\s+deposit|казино|ставки\s+на\s+спорт|букмекер\w*|азартн\w*|goksite\w*|gokken|weddenschappen|spilleautomater|spilcasino)\b",
    "Adult": r"\b(?:porn\w*|xxx|hentai|escort\s+services?|adult\s+(?:dating|videos?|entertainment)|live\s+sex|sex\s+cams?|порно\w*|эскорт\w*)\b",
    "Pharma and software": r"\b(?:viagra|cialis|buy\s+steroids|cracked\s+software|keygen|виагра|купить\s+стероиды)\b",
}
# CJK words cannot use Latin word boundaries: 彩票 also occurs inside 博中彩票官网.
PATTERNS["Gambling"] += r"|彩票|博彩|赌场|賭場|赌博|賭博|老虎机|老虎機|สล็อตออนไลน์|คาสิโน|賭け|カジノ|카지노|도박|كازينو|قمار|जुआ|\b(?:apuestas|cassino|scommesse|wetten|kumar|bahis|pari\s+sportif\w*)\b"
PATTERNS["Adult"] += r"|\bsex\b|色情|成人视频|成人影片|成人视频|ポルノ|야동|إباحي|\b(?:pornographie|pornografia|pornografie)\b"
PARKING = re.compile(r"window\.park\s*=|domain\s+(?:is\s+)?for\s+sale|buy\s+this\s+domain|submit\s+an\s+offer|sedoparking|parkingcrew|bodis\.com|account\s+suspended|defaultwebpage\.cgi|срок\s+регистрации\s+ист[её]к", re.I)


class Cancelled(Exception):
    pass


def normalize_domain(value):
    value = value.strip().strip('"\'').replace("\\.", ".")
    if not value:
        raise ValueError("Empty domain")
    parts = urlsplit(value if "://" in value else "https://" + value)
    host = (parts.hostname or "").lower().rstrip(".")
    if host.startswith("www."):
        host = host[4:]
    host = host.encode("idna").decode("ascii")
    if len(host) > 253 or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host):
        raise ValueError("Invalid domain")
    return host


def parse_domains(text):
    domains, invalid = [], []
    text = text.replace("\\.", ".")
    pattern = r'https?://[^\s<>"|,;]+|(?<![\w@])(?:[^\W_](?:[^\W_]|-){0,62}\.)+[^\W\d_]{2,63}(?:/[^\s<>"|,;]*)?'
    for match in re.finditer(pattern, text, re.I):
        item = match.group().rstrip(".,;:)]}»'")
        try:
            domain = normalize_domain(item)
            if domain not in domains:
                domains.append(domain)
        except (ValueError, UnicodeError):
            invalid.append(item)
    return domains, invalid


def belongs(url, domain):
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    return host == domain or host.endswith("." + domain)


def sample_evenly(items, count):
    if len(items) <= count:
        return items
    if count <= 1:
        return items[:count]
    return [items[round(i * (len(items) - 1) / (count - 1))] for i in range(count)]


def parse_keywords(text):
    return list(dict.fromkeys(term.strip() for term in re.split(r"[\n\r\t,;]+", text) if term.strip()))


def scan_terms(text, categories, keywords=()):
    findings = []
    for category in categories:
        pattern = PATTERNS.get(category)
        if not pattern:
            continue
        for match in list(re.finditer(pattern, text, re.I))[:5]:
            findings.append({"category": category, "term": match.group(),
                             "excerpt": text[max(0, match.start()-100):match.end()+180]})
    for keyword in keywords:
        for match in list(re.finditer(re.escape(keyword), text, re.I))[:5]:
            findings.append({"category": "Custom keywords", "term": match.group(),
                             "excerpt": text[max(0, match.start()-100):match.end()+180]})
    return findings


def analyze_html(html, categories, keywords=()):
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    declared = soup.html.get("lang", "") if soup.html else ""
    redirect = ""
    for meta in soup.find_all("meta"):
        if meta.get("http-equiv", "").lower() == "refresh":
            match = re.search(r"url\s*=\s*[\"']?(.*?)[\"']?$", meta.get("content", ""), re.I)
            if match:
                redirect = match.group(1)
    frames = [tag.get("src", "") for tag in soup.find_all(["frame", "iframe"]) if tag.get("src")][:10]
    description = " ".join(meta.get("content", "") for meta in soup.find_all("meta")
                           if meta.get("name", "").lower() in ("description", "keywords"))
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "title"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))[:100_000]
    language, confidence = "", 0.0
    if len(re.sub(r"\W", "", text)) >= 120:
        try:
            prediction = detect_langs(text[:20000])[0]
            language, confidence = prediction.lang, round(prediction.prob, 3)
        except Exception:
            pass
    findings = field_findings(title, text, description, categories, keywords)
    return {"title": title, "text": text, "language": language,
            "confidence": confidence, "declared_language": declared,
            "description": description, "findings": findings,
            "parking": bool(PARKING.search(html)), "frames": frames,
            "meta_redirect": redirect}


def field_findings(title, text, description, categories, keywords):
    findings = []
    for label, value in [("Title", title), ("Body", text), ("Metadata", description)]:
        for finding in scan_terms(value, categories, keywords):
            findings.append({**finding, "location": label})
    return findings


def expanded_keywords(keywords, translations):
    values = list(keywords)
    for term in keywords:
        for variants in translations.get(term, {}).values():
            values.extend(variants)
    return list(dict.fromkeys(values))


def annotate_translations(result):
    mapping = {}
    for original, languages in result.get("keyword_translations", {}).items():
        for language, variants in languages.items():
            for word in variants:
                mapping.setdefault(word.casefold(), []).append(f"{original} → {language}")
    for page in result["pages"]:
        for finding in page["findings"]:
            if finding["category"] == "Custom keywords":
                finding["translation"] = "; ".join(mapping.get(finding["term"].casefold(), []))


def language_history(result):
    pages = sorted([p for p in result["pages"] if p.get("language") and p.get("confidence", 0) >= .8],
                   key=lambda p: p["timestamp"])
    expected = result.get("options", {}).get("language", "")
    baseline = expected or (pages[0]["language"] if pages else "")
    others = [p for p in pages if p["language"] != baseline]
    lines = []
    if baseline:
        prefix = "Ожидаемый язык" if expected else "Язык самого раннего распознанного снимка"
        lines.append(f"{prefix}: {LANGUAGES.get(baseline, baseline)}.")
    if others:
        lines.append("Найдены страницы на другом языке. Возможна смена аудитории или тематики; смена владельца этим не доказана.")
    for page in pages:
        label = "ДРУГОЙ ЯЗЫК" if page["language"] != baseline else "Язык-ориентир"
        lines.append(f"{page['timestamp']} · {label} · {LANGUAGES.get(page['language'], page['language'])}\n{page.get('evidence', page['url'])}")
    if not pages:
        lines.append("Недостаточно текста для анализа языков.")
    lines.append("Вывод относится к отдельным снимкам. Язык между этими датами неизвестен.")
    return {"baseline": baseline, "other_pages": others, "text": "\n".join(lines)}


def rescan_result(result, categories, keywords, language=None):
    """Re-evaluate already downloaded evidence without another network request."""
    changed = (result.get("scanner_version") != VERSION
               or result["options"].get("categories") != categories
               or result["options"].get("keywords", []) != list(keywords)
               or (language is not None and result["options"].get("language", "") != language))
    result["options"].update(categories=categories, keywords=list(keywords))
    translations = result.get("keyword_translations", {}) if result["options"].get("auto_translate", False) else {}
    words = expanded_keywords(keywords, translations)
    if language is not None:
        result["options"]["language"] = language
    for page in result["pages"]:
        page["findings"] = field_findings(page.get("title", ""), page.get("text", ""),
                                           page.get("description", ""), categories, words)
        page["parking"] = page.get("parking", False) or bool(PARKING.search(page.get("text", "")))
    # New saves retain all indexed URLs; old saves only retained suspicious URLs.
    urls = result.get("indexed_urls", result.get("url_findings", []))
    result["url_findings"] = []
    for item in urls:
        matches = scan_terms(unquote(item["url"]), categories, words)
        if matches:
            result["url_findings"].append({**item, "matches": matches})
    annotate_translations(result)
    result["status"] = summarize_status(result)
    if result.get("ai") and changed:
        result["ai_stale"] = True
    result["scanner_version"] = VERSION
    return result


class ArchiveClient:
    def __init__(self, stop, log, timeout=12):
        self.stop, self.log, self.timeout = stop, log, timeout
        self.session = requests.Session()
        self.session.headers["User-Agent"] = "ArchiveDomainChecker/1.5.0 (historical domain research)"
        self.last_request = 0

    def check(self):
        if self.stop.is_set():
            raise Cancelled()

    def get(self, url, params=None, headers=None, limit=MAX_BYTES, retries=1):
        for attempt in range(retries + 1):
            self.check()
            delay = max(0, 0.65 - (time.monotonic() - self.last_request))
            if self.stop.wait(delay):
                raise Cancelled()
            self.last_request = time.monotonic()
            parts = urlsplit(url)
            if parts.scheme != "https" or parts.netloc not in {
                "web.archive.org", "archive.org", "index.commoncrawl.org", "data.commoncrawl.org"
            }:
                raise ValueError("Unsupported archive endpoint")
            with self.session.get(url, params=params, headers=headers, timeout=(6, self.timeout), stream=True, allow_redirects=False) as response:
                if 300 <= response.status_code < 400:
                    raise ValueError("Archive redirect skipped")
                if response.status_code in (429, 503) and attempt < retries:
                    wait = min(30, max(2, int(response.headers.get("Retry-After", "5"))))
                    self.log(f"Архив занят ({response.status_code}), пауза {wait} с")
                    if self.stop.wait(wait):
                        raise Cancelled()
                    continue
                response.raise_for_status()
                chunks, size = [], 0
                for chunk in response.iter_content(65536):
                    self.check()
                    size += len(chunk)
                    if size > limit:
                        raise ValueError(f"Ответ больше лимита {limit:,} байт")
                    chunks.append(chunk)
                return b"".join(chunks), response
        raise RuntimeError("Архив недоступен")

    def json(self, url, params=None):
        data, _ = self.get(url, params=params, limit=8_000_000)
        return json.loads(data)

    def wayback_index(self, domain, start, end):
        params = {"url": domain, "matchType": "domain", "output": "json",
                  "fl": "timestamp,original,statuscode,mimetype,redirect", "from": start,
                  "to": end, "collapse": "urlkey", "limit": 1500}
        data = self.json("https://web.archive.org/cdx/search/cdx", params)
        if not data:
            return []
        rows = [dict(zip(data[0], row)) for row in data[1:]]
        return [{"source": "Wayback", "timestamp": r["timestamp"], "url": r["original"],
                 "status": r.get("statuscode", ""), "redirect": r.get("redirect", ""),
                 "mime": r.get("mimetype", "")} for r in rows if belongs(r.get("original", ""), domain)]

    def wayback_home(self, domain, year):
        data = self.json("https://archive.org/wayback/available", {"url": domain, "timestamp": f"{year}0701"})
        item = data.get("archived_snapshots", {}).get("closest", {})
        if item.get("available"):
            return {"source": "Wayback", "timestamp": item["timestamp"],
                    "url": domain, "status": item.get("status", ""), "mime": "text/html",
                    "capture": item["url"].replace("http://web.archive.org/", "https://web.archive.org/")}
        return None

    def common_indexes(self, start, end, count):
        data = self.json("https://index.commoncrawl.org/collinfo.json")
        eligible = sorted([r for r in data if start <= int(r["id"].split("-")[2]) <= end], key=lambda r: r["id"])
        return sample_evenly(eligible, count)

    def common_records(self, index, domain):
        data, _ = self.get(index["cdx-api"], {"url": domain, "matchType": "domain", "output": "json",
                                              "pageSize": 1, "filter": "mime:text/html"}, limit=5_000_000)
        records = []
        for line in data.decode("utf-8").splitlines():
            r = json.loads(line)
            if belongs(r.get("url", ""), domain):
                records.append({"source": "Common Crawl", "timestamp": r["timestamp"],
                                "url": r["url"], "status": r.get("status", ""),
                                "mime": r.get("mime", ""), "warc": r,
                                "index": index["id"], "redirect": r.get("redirect", "")})
        return records

    def fetch_capture(self, record):
        if record["source"] == "Wayback":
            if record.get("capture"):
                url = re.sub(r"/web/(\d+)/", r"/web/\1id_/", record["capture"])
            else:
                url = f"https://web.archive.org/web/{record['timestamp']}id_/{record['url']}"
            data, response = self.get(url)
            if "web.archive.org/web/" not in response.url:
                raise ValueError("Архив попытался открыть живой сайт")
            html = decode_html(data, response.encoding)
            original_redirect = response.headers.get("x-archive-orig-location", "")
            timestamp_match = re.search(r"/web/(\d{14})", response.url)
            actual_time = timestamp_match.group(1) if timestamp_match else record["timestamp"]
            return html, response.url, actual_time, original_redirect
        r = record["warc"]
        offset, length = int(r["offset"]), int(r["length"])
        if length > MAX_BYTES:
            raise ValueError("Слишком большая WARC-запись")
        url = "https://data.commoncrawl.org/" + r["filename"]
        data, response = self.get(url, headers={"Range": f"bytes={offset}-{offset+length-1}"})
        if response.status_code != 206:
            raise ValueError("Common Crawl не поддержал запрос диапазона")
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as archive:
            unpacked = archive.read(4_000_001)
        if len(unpacked) > 4_000_000:
            raise ValueError("Распакованный документ слишком большой")
        parts = re.split(br"\r?\n\r?\n", unpacked, maxsplit=2)
        if len(parts) < 3:
            raise ValueError("Некорректная WARC-запись")
        redirect = re.search(br"(?im)^location:\s*(.+)", parts[1])
        return decode_html(parts[2]), url, record["timestamp"], redirect.group(1).decode(errors="replace").strip() if redirect else ""


def decode_html(data, encoding=None):
    meta = re.search(br"charset\s*=\s*[\"']?([\w-]+)", data[:5000], re.I)
    candidates = [meta.group(1).decode() if meta else None, encoding, "utf-8", "windows-1252"]
    for candidate in candidates:
        if candidate:
            try:
                return data.decode(candidate)
            except (UnicodeError, LookupError):
                pass
    return data.decode("utf-8", errors="replace")


def evidence_url(record):
    if record["source"] == "Wayback":
        return record.get("capture") or f"https://web.archive.org/web/{record['timestamp']}/{record['url']}"
    return f"https://index.commoncrawl.org/{record['index']}-index?url={quote(record['url'], safe='')}&output=json"


def capture_cache_path(directory, record):
    identity = json.dumps(record, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return Path(directory) / (hashlib.sha256(identity).hexdigest() + ".json.gz")


def read_capture_cache(directory, record):
    if not directory:
        return None
    try:
        with gzip.open(capture_cache_path(directory, record), "rt", encoding="utf-8") as stream:
            value = json.loads(stream.read(12_000_001))
        if (isinstance(value, list) and len(value) == 4 and all(isinstance(v, str) for v in value)
                and re.fullmatch(r"\d{14}", value[2])):
            return tuple(value)
    except (OSError, ValueError, EOFError):
        pass
    return None


def write_capture_cache(directory, record, capture):
    if not directory:
        return
    try:
        path = capture_cache_path(directory, record)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        with gzip.open(temporary, "wt", encoding="utf-8") as stream:
            json.dump(capture, stream, ensure_ascii=False)
        temporary.replace(path)
    except OSError:
        pass  # A full or read-only disk must not prevent a fresh archive check.


def run_domain(domain, options, stop, log, keyword_translations=None, cache_dir=None):
    client = ArchiveClient(stop, log)
    result = {"domain": domain, "checked_at": datetime.now().isoformat(timespec="seconds"),
              "options": options, "status": "", "pages": [], "url_findings": [],
              "errors": [], "sources": {}, "redirects": [], "completed": False,
              "keyword_translations": keyword_translations or {}}
    words = expanded_keywords(options.get("keywords", []), result["keyword_translations"])
    records = []
    start, end = options["start"], options["end"]
    def gather_wayback():
        client = ArchiveClient(stop, log)
        if options["wayback"]:
            log("Wayback: список сохранённых URL")
            try:
                indexed = client.wayback_index(domain, start, end)
                records.extend(indexed)
                result["sources"]["Wayback index"] = f"{len(indexed)} записей (лимит 1500)"
            except Cancelled:
                raise
            except Exception as exc:
                result["errors"].append(f"Wayback index: {exc}")
            # Availability samples add temporal coverage even when the CDX URL list fails.
            for year in sample_evenly(list(range(start, end + 1)), 5):
                client.check()
                log(f"Wayback: главная около {year} года")
                try:
                    record = client.wayback_home(domain, year)
                    if record and start <= int(record["timestamp"][:4]) <= end:
                        records.append(record)
                except Cancelled:
                    raise
                except Exception as exc:
                    result["errors"].append(f"Wayback {year}: {exc}")
    def gather_common():
        client = ArchiveClient(stop, log)
        if options["common"]:
            try:
                indexes = client.common_indexes(start, end, options["indexes"])
                result["sources"]["Common Crawl indexes"] = [r["id"] for r in indexes]
                for index in indexes:
                    client.check()
                    log("Common Crawl: " + index["id"])
                    try:
                        records.extend(client.common_records(index, domain))
                    except Cancelled:
                        raise
                    except Exception as exc:
                        result["errors"].append(f"{index['id']}: {exc}")
            except Cancelled:
                raise
            except Exception as exc:
                result["errors"].append(f"Common Crawl: {exc}")
    # Independent services overlap without increasing requests to either service.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="archive-index") as pool:
        tasks = [pool.submit(gather_wayback), pool.submit(gather_common)]
        for task in tasks:
            task.result()
    unique = {}
    for r in records:
        unique[(r["source"], r["timestamp"], r["url"])] = r
    records = sorted(unique.values(), key=lambda r: (r["timestamp"], r["url"]))
    result["indexed_records"] = len(records)
    result["indexed_urls"] = [{"url": r["url"], "timestamp": r["timestamp"], "evidence": evidence_url(r)} for r in records]
    for r in records:
        matches = scan_terms(unquote(r["url"]), options["categories"], words)
        if matches:
            result["url_findings"].append({"url": r["url"], "timestamp": r["timestamp"],
                                            "evidence": evidence_url(r), "matches": matches})
        if r.get("redirect") and r["redirect"] != "-":
            result["redirects"].append({"timestamp": r["timestamp"], "from": r["url"], "to": r["redirect"]})
    eligible = [r for r in records if r["status"] == "200" and ("html" in r.get("mime", "") or not r.get("mime"))]
    suspicious = [r for r in eligible if scan_terms(unquote(r["url"]), options["categories"], words)]
    priority = sample_evenly(suspicious, max(1, options["pages"] // 3))
    rest = [r for r in eligible if r not in priority]
    selected = priority + sample_evenly(rest, options["pages"] - len(priority))
    for index, r in enumerate(selected):
        client.check()
        log(f"Страница {index+1}/{len(selected)} · {r['timestamp'][:4]} · {r['source']}")
        try:
            cached = read_capture_cache(cache_dir, r)
            if cached is not None:
                log(f"Локальный кэш · {r['timestamp']} · {r['source']}")
            html, capture, actual_time, redirect = cached if cached is not None else client.fetch_capture(r)
            if not start <= int(actual_time[:4]) <= end:
                raise ValueError("Wayback выбрал снимок вне заданного периода")
            analysis = analyze_html(html, options["categories"], words)
            if "temporarily offline" in analysis["title"].lower() or "wayback machine" == analysis["title"].lower():
                raise ValueError("Получена служебная страница архива")
            if cached is None:
                write_capture_cache(cache_dir, r, (html, capture, actual_time, redirect))
            analysis.update({"url": r["url"], "timestamp": actual_time,
                             "source": r["source"], "capture": capture,
                             "evidence": evidence_url({**r, "timestamp": actual_time}),
                             "index_timestamp": r["timestamp"]})
            result["pages"].append(analysis)
            if redirect or analysis["meta_redirect"]:
                result["redirects"].append({"timestamp": actual_time, "from": r["url"],
                                             "to": redirect or analysis["meta_redirect"]})
        except Cancelled:
            raise
        except Exception as exc:
            result["errors"].append(f"{r['url']} ({r['timestamp']}): {exc}")
    result["completed"] = True
    result["scanner_version"] = VERSION
    annotate_translations(result)
    result["status"] = summarize_status(result)
    return result


def summarize_status(result):
    if any(p["findings"] for p in result["pages"]):
        return "Page matches"
    if result["url_findings"]:
        return "URL matches only"
    if any(p.get("parking") for p in result["pages"]):
        return "Parked page"
    if result.get("redirects"):
        return "Redirects"
    if language_history(result)["other_pages"]:
        return "Language variation"
    if missing_translations(result):
        return "Incomplete translations"
    if not any(len(p["text"]) >= 120 for p in result["pages"]):
        return "Insufficient data"
    return "No matches in sample"


def missing_translations(result):
    if not result.get("options", {}).get("auto_translate"):
        return []
    languages = set(LANGUAGES)
    languages.update(p["language"] for p in result["pages"] if p.get("language") and p.get("confidence", 0) >= .8)
    mapping = result.get("keyword_translations", {})
    return [f"{term} → {code}" for term in result["options"].get("keywords", [])
            for code in sorted(languages) if not mapping.get(term, {}).get(code)]


def language_summary(result):
    languages = sorted({p["language"] for p in result["pages"] if p["language"] and p["confidence"] >= .8})
    return ", ".join(LANGUAGES.get(code, code) for code in languages) or "Не определён"


def target_summary(result):
    target = result["options"].get("language", "")
    if not target:
        return "Любой"
    reliable = [p for p in result["pages"] if p["language"] and p["confidence"] >= .8]
    if not reliable:
        return "Нет данных"
    matching = sum(p["language"] == target for p in reliable)
    return f"Найден ({matching}/{len(reliable)})" if matching else "В выборке не найден"

