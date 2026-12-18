"""Evaluate crawler-specific rules and conservative rate directives."""
import re
from dataclasses import dataclass
from urllib.parse import quote, urlsplit

from app.ingestion.contracts import FetchResult

_UNRESERVED = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~"


def _match_path(value: str) -> str:
    return re.sub(
        r"%([0-9a-fA-F]{2})",
        lambda match: chr(int(match[1], 16)) if chr(int(match[1], 16)) in _UNRESERVED
        else "%" + match[1].upper(),
        quote(value, safe="/%!*'();:=+?&@,$-_.~"),
    )


@dataclass(frozen=True)
class RobotsRules:
    status: str
    rules: tuple[tuple[str, bool], ...] = ()
    sitemaps: tuple[str, ...] = ()
    min_interval: float = 0

    def allows(self, url: str) -> bool:
        if self.status != "available":
            return self.status == "missing"
        parts = urlsplit(url)
        target = _match_path(parts.path or "/")
        if parts.query:
            target += "?" + _match_path(parts.query)
        candidates = []
        for pattern, allow in self.rules:
            anchored = pattern.endswith("$")
            literal = pattern[:-1] if anchored else pattern
            # Match wildcard sections in order instead of feeding untrusted
            # repeated wildcards into a backtracking regex engine.
            segments = literal.split("*")
            if not target.startswith(segments[0]):
                continue
            if len(segments) == 1:
                matched = not anchored or target == segments[0]
            else:
                start = len(segments[0])
                end = len(target)
                if anchored:
                    if not target.endswith(segments[-1]):
                        continue
                    end -= len(segments[-1])
                    middle = segments[1:-1]
                else:
                    middle = segments[1:]
                matched = start <= end
                for segment in middle:
                    position = target.find(segment, start, end)
                    if position < 0:
                        matched = False
                        break
                    start = position + len(segment)
            if matched:
                candidates.append((len(literal.replace("*", "")), allow))
        return max(candidates, default=(0, True))[1]


def parse_robots(body: bytes, user_agent: str) -> RobotsRules:
    text = body.decode("utf-8-sig", errors="strict")
    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    agents: list[str] = []
    directives: list[tuple[str, str]] = []
    sitemaps: list[str] = []
    has_directives = False
    for line in text.splitlines():
        name, separator, value = line.split("#", 1)[0].partition(":")
        if not separator:
            continue
        name, value = name.strip().casefold(), value.strip()
        if name == "sitemap" and value:
            sitemaps.append(value)
        elif name == "user-agent" and value:
            if has_directives:
                groups.append((agents, directives))
                agents, directives, has_directives = [], [], False
            agents.append(value.casefold())
        elif agents and name in ("allow", "disallow", "crawl-delay", "request-rate"):
            has_directives = True
            directives.append((name, value))
    if agents:
        groups.append((agents, directives))

    token = user_agent.split(maxsplit=1)[0].split("/", 1)[0].casefold()
    specific = [directives for names, directives in groups if token in names]
    fallback = [directives for names, directives in groups if "*" in names]
    selected = (directive for group in specific or fallback for directive in group)

    rules = []
    interval = 0.0
    for name, value in selected:
        if name in ("allow", "disallow") and value.startswith("/") and len(value) <= 2000:
            rules.append((_match_path(value), name == "allow"))
        elif name == "crawl-delay" and re.fullmatch(r"\d{1,8}(?:\.\d{1,4})?", value):
            interval = max(interval, float(value))
        elif name == "request-rate" and re.fullmatch(r"[1-9]\d{0,7}/\d{1,8}", value):
            requests, seconds = value.split("/")
            interval = max(interval, int(seconds) / int(requests))
    return RobotsRules("available", tuple(rules), tuple(dict.fromkeys(sitemaps)), interval)


def rules_from_response(result: FetchResult, user_agent: str) -> RobotsRules:
    if result.status in (404, 410):
        return RobotsRules("missing")
    if result.status in (401, 403):
        return RobotsRules("denied")
    if result.failure is None and result.body is not None:
        try:
            return parse_robots(result.body, user_agent)
        except UnicodeError:
            pass
    return RobotsRules("unavailable")
