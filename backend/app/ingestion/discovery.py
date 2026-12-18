"""Parse untrusted discovery documents without executing page content."""
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from html.parser import HTMLParser
from itertools import islice
from xml.etree.ElementTree import ParseError

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException

from app.ingestion.contracts import DiscoveryMethod, Link

MARKDOWN_LINK = re.compile(r"\[([^\]\n]+)\]\s*\(\s*<?([^\s()<>]+)>?\s*\)?")
PLAIN_URL = re.compile(r"https?://[^\s<>\[\]()*]+", re.I)

PRIORITIES = {
    "interest_rates": 100, "fees": 100, "eligibility": 90, "terms": 90,
    "products": 85, "policies": 80, "support": 70, "general": 50, "blogs": 30,
    "corporate": 20,
}
KEYWORDS = {
    "interest_rates": r"interest.rate|deposit.rate|rate.of.interest",
    "fees": r"service.charge|schedule.of.charge|fees?|charges|tariff",
    "eligibility": r"eligib|who.can.apply",
    "terms": r"terms|conditions|disclaimer",
    "products": r"savings|account|fixed.deposit|credit.card|debit.card|loan|banking|nri",
    "policies": r"polic|disclos|regulatory|report",
    "support": r"faq|support|customer.care|contact",
    "corporate": r"investor|careers|about.us|corporate",
}


def rank(link: Link, method: DiscoveryMethod, depth: int, overrides: dict[str, int]) -> tuple[str, int]:
    path = link.url.split("?", 1)[0]
    evidence = " ".join((path, link.anchor or "", link.category or "", link.description or ""))
    if re.search(r"/blogs?(?:/|$)|financial.education", path, re.I):
        category = "blogs"
    else:
        category = next(
            (name for name, pattern in KEYWORDS.items() if re.search(pattern, evidence, re.I)),
            "general",
        )
    weight = 5 if method in (DiscoveryMethod.LLMS_TXT, DiscoveryMethod.SEED) else 0
    if link.preferred or path.lower().endswith(".pdf"):
        weight += 3
    return category, min(100, max(1, overrides.get(category, PRIORITIES[category]) + weight - depth))


def clean_text(value: str | None, limit: int = 320) -> str | None:
    if value is None:
        return None
    cleaned = " ".join(value.replace("\x00", "").split())[:limit]
    return cleaned or None


def parse_llms(body: bytes, limit: int) -> tuple[list[Link], bool]:
    heading: str | None = None
    links: list[Link] = []
    for line in body.decode("utf-8-sig", errors="strict").splitlines():
        if match := re.match(r"^\s*#{1,6}\s+(.*)", line):
            heading = clean_text(match[1], 120)
        preferred = bool(heading and re.search(r"prefer|recommended|official|primary", heading, re.I))
        markdown = list(MARKDOWN_LINK.finditer(line))
        for index, item in enumerate(markdown):
            if len(links) >= limit:
                return links, False
            end = markdown[index + 1].start() if index + 1 < len(markdown) else len(line)
            links.append(Link(
                item[2].rstrip(".,;"), clean_text(item[1]), heading,
                description=clean_text(line[item.end():end].strip(" :-–—)")),
                preferred=preferred,
            ))
        remainder = MARKDOWN_LINK.sub(" ", line)
        for url in PLAIN_URL.finditer(remainder):
            if len(links) >= limit:
                return links, False
            links.append(Link(
                url[0].rstrip(".,;"), category=heading, preferred=preferred,
                description=clean_text(remainder[url.end():].strip(" :-–—)")),
            ))
    return links, True


@dataclass(frozen=True)
class Sitemap:
    children: list[str]
    links: list[Link]
    complete: bool


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _lastmod(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.strip())
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError):
        return None


def parse_sitemap(body: bytes, limit: int) -> Sitemap:
    try:
        root = ElementTree.fromstring(body, forbid_dtd=True, forbid_entities=True, forbid_external=True)
    except (ParseError, DefusedXmlException, ValueError) as error:
        raise ValueError("invalid sitemap XML") from error
    root_name = _local_name(root.tag)
    if root_name not in ("urlset", "sitemapindex"):
        raise ValueError("unrecognized sitemap root")
    index = root_name == "sitemapindex"
    children: list[str] = []
    links: list[Link] = []
    entry_name = "sitemap" if index else "url"
    entries = (entry for entry in root if _local_name(entry.tag) == entry_name)
    for number, entry in enumerate(islice(entries, limit + 1)):
        if number == limit:
            return Sitemap(children, links, False)
        fields = {_local_name(child.tag): child.text for child in entry}
        location = (fields.get("loc") or "").strip()
        if index:
            children.append(location)
        else:
            links.append(Link(location, last_modified=_lastmod(fields.get("lastmod"))))
    return Sitemap(children, links, True)


class PageLinks(HTMLParser):
    def __init__(self, limit: int):
        super().__init__(convert_charrefs=True)
        self.limit = limit
        self.links: list[Link] = []
        self.base: str | None = None
        self.canonical: str | None = None
        self.complete = True
        self._href: str | None = None
        self._anchor = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        href = attributes.get("href")
        if tag == "base" and self.base is None and href:
            self.base = href
        if tag == "link" and self.canonical is None and "canonical" in (attributes.get("rel") or "").lower().split():
            self.canonical = href
        if tag == "a":
            self.handle_endtag("a")
            self._href = href
        if tag == "link" and href and set((attributes.get("rel") or "").lower().split()) & {"next", "prev"}:
            self._add(Link(href))

    def _add(self, link: Link) -> None:
        if len(self.links) < self.limit:
            self.links.append(link)
        else:
            self.complete = False

    def handle_data(self, data: str) -> None:
        if self._href and len(self._anchor) < 320:
            self._anchor += data[:320 - len(self._anchor)]

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            if self._href and not self._href.strip().startswith("#"):
                self._add(Link(self._href, clean_text(self._anchor)))
            self._href = None
            self._anchor = ""

    def close(self) -> None:
        super().close()
        self.handle_endtag("a")
