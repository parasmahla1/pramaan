from datetime import datetime, timezone

import pytest

from app.ingestion.contracts import DiscoveryMethod, Link
from app.ingestion.discovery import PageLinks, parse_llms, parse_sitemap, rank


def test_llms_reads_markdown_bare_links_and_malformed_spacing():
    links, complete = parse_llms(b"""
## Preferred references
- [Rates] (https://bank.example/rates) : Reference description.
- https://bank.example/fees
- [Duplicate](https://bank.example/rates
## Other material
https://outside.example/page
""", 20)
    assert complete
    assert [link.url for link in links] == [
        "https://bank.example/rates", "https://bank.example/fees",
        "https://bank.example/rates", "https://outside.example/page",
    ]
    assert links[0].description == "Reference description."
    assert links[0].category == "Preferred references"
    assert links[0].preferred is True
    assert links[-1].preferred is False
    assert parse_llms(b"https://bank.example/a\nhttps://bank.example/b", 1)[1] is False


def test_sitemap_namespaces_indexes_and_dates():
    index = parse_sitemap(
        b'<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        b'<sitemap><loc>https://bank.example/sitemap.xml</loc></sitemap></sitemapindex>', 2
    )
    assert index.children == ["https://bank.example/sitemap.xml"]
    assert not index.links
    entries = parse_sitemap(
        b"<urlset><url><loc>/first</loc><lastmod>2026-06-01</lastmod></url>"
        b"<url><loc>/second</loc><lastmod>not-a-date</lastmod></url>"
        b"<url><loc>/third</loc></url></urlset>", 10
    )
    assert entries.links[0].last_modified == datetime(2026, 6, 1, tzinfo=timezone.utc)
    assert entries.links[1].last_modified is None
    assert entries.links[2].last_modified is None


@pytest.mark.parametrize("document", [
    b"<html><body>Challenge</body></html>",
    b"<urlset><url></urlset>",
    b'<!DOCTYPE urlset [<!ENTITY ext SYSTEM "file:///unused">]><urlset>&ext;</urlset>',
])
def test_invalid_or_unsafe_sitemaps(document):
    with pytest.raises(ValueError):
        parse_sitemap(document, 10)


def test_sitemap_entries_are_bounded():
    result = parse_sitemap(b"<urlset><url><loc>/one</loc></url><url><loc>/two</loc></url></urlset>", 1)
    assert [link.url for link in result.links] == ["/one"]
    assert result.complete is False


def test_relative_base_pdf_pagination_cycle_and_duplicate_links():
    parser = PageLinks(10)
    parser.feed("""
    <html><head><base href="/products/"><link rel="canonical" href="/products">
    <link rel="next" href="?page=2"></head><body>
     <a href="fees.pdf">Fees <b>and charges</b></a>
     <a href="https://bank.example/products/">Cyclic</a>
     <a href="fees.pdf">Duplicate</a><a href="#anchor">Skip</a>
    </body></html>
    """)
    parser.close()
    assert parser.base == "/products/"
    assert parser.canonical == "/products"
    assert [link.url for link in parser.links] == [
        "?page=2", "fees.pdf", "https://bank.example/products/", "fees.pdf",
    ]
    assert parser.links[1].anchor == "Fees and charges"
    assert rank(Link("/service-charges.pdf"), DiscoveryMethod.LLMS_TXT, 0, {}) == ("fees", 100)
    assert rank(Link("/blog/fees"), DiscoveryMethod.SITEMAP, 0, {"blogs": 15}) == ("blogs", 15)
