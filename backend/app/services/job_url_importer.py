"""
SmartHire AI — Job URL Importer Service

Fetches a public job posting URL safely (blocking localhost / private IPs),
extracts structured fields from Schema.org JSON-LD (`JobPosting`), meta tags,
or clean visible HTML text, and optionally refines via Gemini.
"""

import asyncio
import html as html_lib
import ipaddress
import json
import re
import socket
from html.parser import HTMLParser
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
import structlog

logger = structlog.get_logger(__name__)

MAX_HTML_BYTES = 1_000_000  # 1 MB cap
FETCH_TIMEOUT_SECONDS = 10.0
ALLOWED_SCHEMES = {"http", "https"}


class _HTMLTextExtractor(HTMLParser):
    """Lightweight HTML parser extracting <title>, meta tags, JSON-LD blocks, and clean body text."""

    _SKIP_TAGS = {"script", "style", "noscript", "svg", "iframe", "header", "footer", "nav"}

    def __init__(self) -> None:
        super().__init__()
        self._skip_depth = 0
        self._in_title = False
        self._in_ld_json = False
        self._ld_chunks: list[str] = []
        self.title: str = ""
        self.meta: dict[str, str] = {}
        self.json_ld: list[dict[str, Any]] = []
        self.text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        tag_lower = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}

        if tag_lower == "meta":
            key = (attr_map.get("property") or attr_map.get("name") or "").strip().lower()
            val = attr_map.get("content", "").strip()
            if key and val:
                self.meta[key] = val
            return

        if tag_lower == "script" and "ld+json" in attr_map.get("type", "").lower():
            self._in_ld_json = True
            self._ld_chunks = []
            return

        if tag_lower in self._SKIP_TAGS:
            self._skip_depth += 1
            return

        if tag_lower == "title":
            self._in_title = True

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower == "script" and self._in_ld_json:
            self._in_ld_json = False
            raw_ld = "".join(self._ld_chunks).strip()
            self._ld_chunks = []
            if raw_ld:
                try:
                    parsed = json.loads(raw_ld)
                    if isinstance(parsed, list):
                        self.json_ld.extend(item for item in parsed if isinstance(item, dict))
                    elif isinstance(parsed, dict):
                        self.json_ld.append(parsed)
                except Exception:
                    pass
            return

        if tag_lower in self._SKIP_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1
            return

        if tag_lower == "title":
            self._in_title = False
        elif tag_lower in {"p", "div", "li", "br", "h1", "h2", "h3", "h4", "section", "tr"}:
            self.text_parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._in_ld_json:
            self._ld_chunks.append(data)
        elif self._in_title:
            self.title += data
        elif self._skip_depth == 0:
            cleaned = data.strip()
            if cleaned:
                self.text_parts.append(cleaned + " ")


def validate_public_http_url(raw_url: str) -> str:
    """
    Validate URL scheme, hostname, and resolved IP addresses against private/internal ranges.
    Raises ValueError on unsafe or malformed URLs.
    """
    candidate = raw_url.strip()
    parsed = urlparse(candidate)
    if parsed.scheme.lower() not in ALLOWED_SCHEMES:
        raise ValueError("Only http:// and https:// URLs are supported.")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("Invalid URL: missing hostname.")
    if parsed.username or parsed.password:
        raise ValueError("Credentials inside URLs are not allowed.")

    hostname = parsed.hostname.lower().strip(".")
    if hostname in {"localhost", "127.0.0.1", "0.0.0.0", "::1"} or hostname.endswith(".local") or hostname.endswith(".internal"):
        raise ValueError("Private or localhost URLs are not allowed.")

    # Check direct IP literal first
    try:
        ip_obj = ipaddress.ip_address(hostname)
        if not ip_obj.is_global:
            raise ValueError("Non-public IP addresses are not allowed.")
        return candidate
    except ValueError as exc:
        if "Non-public" in str(exc):
            raise

    # Resolve DNS and block any non-global target IPs (SSRF protection)
    try:
        addr_infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname: {hostname}") from exc

    for info in addr_infos:
        resolved_ip = info[4][0].split("%")[0]
        try:
            ip_obj = ipaddress.ip_address(resolved_ip)
        except ValueError:
            continue
        if not ip_obj.is_global:
            raise ValueError("Target URL resolves to a restricted internal network address.")

    return candidate


def _strip_html(raw_html: str) -> str:
    """Convert embedded HTML fragments inside JSON-LD descriptions into clean plain text."""
    text = re.sub(r"<(br|p|li|div|h[1-6])[^>]*>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html_lib.unescape(text)
    lines = [re.sub(r"\s+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _find_job_posting_ld(items: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    """Find Schema.org JobPosting node in parsed JSON-LD blocks (including @graph)."""
    for item in items:
        item_type = item.get("@type")
        if item_type == "JobPosting" or (isinstance(item_type, list) and "JobPosting" in item_type):
            return item
        graph = item.get("@graph")
        if isinstance(graph, list):
            match = _find_job_posting_ld([g for g in graph if isinstance(g, dict)])
            if match:
                return match
    return None


def extract_job_from_html(raw_html: str, source_url: str) -> dict[str, Optional[str]]:
    """Extract job title, company, and description from HTML via JSON-LD, meta tags, or visible text."""
    parser = _HTMLTextExtractor()
    parser.feed(raw_html)

    # 1. Prefer Schema.org JobPosting JSON-LD (Greenhouse, Lever, Ashby, Workday, LinkedIn, Indeed)
    ld_job = _find_job_posting_ld(parser.json_ld)
    if ld_job:
        title = str(ld_job.get("title") or "").strip()
        org = ld_job.get("hiringOrganization")
        company = None
        if isinstance(org, dict):
            company = str(org.get("name") or "").strip() or None
        elif isinstance(org, str):
            company = org.strip() or None

        raw_desc = str(ld_job.get("description") or "").strip()
        description = _strip_html(raw_desc)
        if title and len(description) >= 50:
            return {
                "title": title[:255],
                "company": company[:255] if company else None,
                "description": description[:25000],
                "source_url": source_url,
            }

    # 2. Fall back to page <title> / meta tags + visible body text
    og_title = parser.meta.get("og:title") or parser.title.strip()
    og_site = parser.meta.get("og:site_name")
    visible_lines = [re.sub(r"\s+", " ", ln).strip() for ln in "".join(parser.text_parts).splitlines()]
    visible_text = "\n".join(ln for ln in visible_lines if ln)

    return {
        "title": (og_title or "Imported Job Role").strip()[:255],
        "company": og_site.strip()[:255] if og_site else None,
        "description": visible_text[:25000],
        "source_url": source_url,
    }


async def import_job_from_url(raw_url: str) -> dict[str, Optional[str]]:
    """
    Fetch a public job URL safely and extract title, company, and job description.
    Raises ValueError for blocked URLs, unreachable targets, or gated/empty pages.
    """
    safe_url = validate_public_http_url(raw_url)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        ),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }

    async with httpx.AsyncClient(
        timeout=FETCH_TIMEOUT_SECONDS,
        follow_redirects=True,
        max_redirects=4,
    ) as client:
        response = await client.get(safe_url, headers=headers)
        # Re-validate final redirect URL against SSRF
        validate_public_http_url(str(response.url))

    if response.status_code in (401, 403):
        raise ValueError(
            "This site blocked automated reading (login or anti-bot gate). Please copy and paste the job description instead."
        )
    if response.status_code >= 400:
        raise ValueError(f"Could not fetch job page (HTTP {response.status_code}).")

    content_type = response.headers.get("content-type", "").lower()
    if "html" not in content_type and "text" not in content_type:
        raise ValueError("URL did not return a readable web page.")

    html_text = response.content[:MAX_HTML_BYTES].decode("utf-8", errors="ignore")
    extracted = extract_job_from_html(html_text, str(response.url))

    desc = (extracted.get("description") or "").strip()
    if len(desc) < 50:
        raise ValueError(
            "Could not extract enough job details from that URL (the site may render via login/JS). Please paste the JD directly."
        )

    # Clean up messy scraped title/description with Gemini if needed, keeping JSON-LD exact when already crisp
    title = (extracted.get("title") or "").strip()
    company = extracted.get("company")
    if " | " in title or " - " in title or len(title) > 90 or len(desc) > 6000:
        try:
            from app.services.resume_parser import resume_parser

            parsed = await asyncio.to_thread(
                resume_parser.extract_job_entities,
                f"PAGE TITLE: {title}\n\n{desc[:8000]}",
            )
            if parsed.get("title") and parsed["title"] != "Unknown Position":
                title = str(parsed["title"]).strip()[:255]
            if not company and parsed.get("company"):
                company = str(parsed["company"]).strip()[:255]
        except Exception as exc:
            logger.debug("Gemini cleanup skipped for imported URL", error=str(exc))

    return {
        "title": title or "Imported Position",
        "company": company,
        "description": desc,
        "source_url": str(response.url),
    }
