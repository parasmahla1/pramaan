import pytest
from pydantic import ValidationError

from app.ingestion.config import CrawlerSettings
from app.ingestion.fetcher import public_address
from app.ingestion.policy import CrawlPolicy, URLRejected, normalize_url
from app.ingestion.robots import parse_robots


def test_normalization_preserves_path_case_slash_and_semantic_query_order():
    assert normalize_url(
        "../Rates/%7eA/?page=2&utm_source=test&product=a&product=b#intro",
        "https://BANK.example:443/prefix/current",
    ) == "https://bank.example/Rates/~A/?page=2&product=a&product=b"
    assert normalize_url("https://BANK.example:443/Case") != normalize_url("https://bank.example/Case/")


@pytest.mark.parametrize("value", [
    "https://outside.example/doc",
    "https://sub.bank.example/doc",
    "https://bank.example:8443/doc",
    "https://use:pass@bank.example/doc",
    "https://localhost/doc",
    "https://127.0.0.1/doc",
    "https://bank.example/%ff",
    "https://bank.example/%252e%252e/Login",
    "https://bank.example/%2flogin",
    "https://bank.example/secure/login.aspx",
    "https://bank.example/prefix;param/login",
    "https://bank.example/doc?access%5ftoken=sample",
    "https://bank.example/assets/script.js",
    "https://bank.example/blog/post",
    "mailto:someone@example.test",
    "javascript:sample",
    "",
    "https://[",
])
def test_policy_rejects_outside_scope_and_unsafe_forms(value):
    with pytest.raises(URLRejected):
        CrawlPolicy(["bank.example"], include_blogs=False).url(value)


def test_primary_global_ip_addresses_and_nonpublic_networks():
    assert public_address("8.8.8.8")
    assert public_address("2606:4700:4700::1111")
    for address in (
        "0.0.0.0", "127.0.0.1", "10.0.0.1", "169.254.169.254", "192.0.2.1",
        "224.0.0.1", "100.64.0.2", "240.0.0.1", "::1", "::ffff:10.0.0.2", "fe80::1", "ff00::1",
    ):
        assert not public_address(address), address


def test_robots_specific_user_agent_priority_wildcards_and_rate():
    rules = parse_robots(b"""
    User-agent: *
    Disallow: /
    User-agent: PramaanResearchCrawler
    Disallow: /restricted/*
    Allow: /restricted/public$
    Disallow: /*?preview=*
    Crawl-delay: 2.5
    Request-rate: 1/4
    Sitemap: https://bank.example/sitemap.xml
    """, "PramaanResearchCrawler/0.1")
    assert rules.allows("https://bank.example/savings")
    assert rules.allows("https://bank.example/restricted/public")
    assert not rules.allows("https://bank.example/restricted/public/more")
    assert not rules.allows("https://bank.example/path?preview=true")
    assert rules.min_interval == 4
    assert rules.sitemaps == ("https://bank.example/sitemap.xml",)


def test_enforced_robots_configuration():
    with pytest.raises(ValidationError, match="robots compliance"):
        CrawlerSettings(respect_robots=False)
    with pytest.raises(ValidationError):
        CrawlerSettings(allowed_domains=["*.bank.example"])


def test_robots_uses_exact_product_token_and_combines_wildcard_groups():
    rules = parse_robots("""
    User-agent: *
    Allow: /
    User-agent: es
    Disallow: /
    User-agent: *
    Disallow: /example
    Disallow: /検索
    """.encode(), "PramaanResearchCrawler/0.1")
    assert rules.allows("https://bank.example/")
    assert not rules.allows("https://bank.example/example")
    assert not rules.allows("https://bank.example/%E6%A4%9C%E7%B4%A2")
