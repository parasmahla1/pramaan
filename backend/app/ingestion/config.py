from pathlib import Path
from typing import Annotated

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.paths import BACKEND_DIR
from app.ingestion.policy import CrawlPolicy, normalize_host

DEFAULT_ORIGIN = "https://www.au.bank.in"
REPOSITORY_DIR = BACKEND_DIR.parent


class CrawlerSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CRAWLER_", env_file=BACKEND_DIR / ".env",
        env_file_encoding="utf-8", extra="ignore", hide_input_in_errors=True,
    )

    seed_urls: list[str] = Field(default_factory=lambda: [DEFAULT_ORIGIN + "/"], max_length=100)
    allowed_domains: list[str] = Field(default_factory=lambda: ["www.au.bank.in"], min_length=1, max_length=25)
    llms_txt_enabled: bool = True
    llms_txt_url: str = DEFAULT_ORIGIN + "/llms.txt"
    sitemap_enabled: bool = True
    sitemap_urls: list[str] = Field(default_factory=lambda: [
        DEFAULT_ORIGIN + path for path in ("/sitemap-index.xml", "/sitemap.xml", "/blog-sitemap.xml")
    ], max_length=100)
    recursive_discovery_enabled: bool = True
    include_blogs: bool = True
    include_paths: list[str] = Field(default_factory=list)
    exclude_paths: list[str] = Field(default_factory=list)
    priority_overrides: dict[str, Annotated[int, Field(ge=1, le=100)]] = Field(default_factory=dict)
    max_pages: int = Field(100, ge=1, le=500)
    max_depth: int = Field(8, ge=0, le=20)
    max_discovered_urls: int = Field(10_000, ge=1, le=50_000)
    max_discovery_requests: int = Field(40, ge=1, le=250)
    max_robots_requests: int = Field(40, ge=1, le=250)
    max_query_parameters: int = Field(8, ge=0, le=24)
    max_query_variants_per_path: int = Field(20, ge=1, le=100)
    concurrency: int = Field(2, ge=1, le=8)
    request_timeout_seconds: float = Field(30, ge=0.1, le=120)
    max_retries: int = Field(3, ge=0, le=8)
    min_request_interval_seconds: float = Field(2, ge=0.1, le=300)
    max_redirects: int = Field(5, ge=0, le=10)
    max_response_bytes: int = Field(26_214_400, ge=1024, le=52_428_800)
    max_discovery_bytes: int = Field(5_242_880, ge=1024, le=10_485_760)
    max_sitemap_depth: int = Field(5, ge=0, le=10)
    respect_robots: bool = True
    refresh_interval_hours: float = Field(24, gt=0, le=8760)
    lease_seconds: int = Field(600, ge=30, le=3600)
    user_agent: str = Field(
        "PramaanResearchCrawler/0.2 (+https://github.com/parasmahla1/pramaan)",
        pattern=r"^[A-Za-z_-]+(?:[ /][\x20-\x7e]*)?$",
        max_length=200,
    )
    storage_path: Path = Path("data/raw")

    @field_validator("allowed_domains")
    @classmethod
    def explicit_hosts(cls, values: list[str]) -> list[str]:
        return list(dict.fromkeys(map(normalize_host, values)))

    @field_validator("include_paths", "exclude_paths")
    @classmethod
    def path_prefixes(cls, values: list[str]) -> list[str]:
        if any(not value.startswith("/") or any(char in value for char in "?%#\\") for value in values):
            raise ValueError("scope prefixes must be literal absolute paths")
        return values

    @model_validator(mode="after")
    def check_scope(self) -> "CrawlerSettings":
        if not self.respect_robots:
            raise ValueError("robots compliance is required")
        if self.lease_seconds < self.request_timeout_seconds + 15:
            raise ValueError("lease must outlast fetch timeout by at least 15 seconds")
        policy = self.policy()
        for seed in self.seed_urls:
            policy.url(seed)
        if self.llms_txt_enabled:
            policy.url(self.llms_txt_url, auxiliary=True)
        if self.sitemap_enabled:
            for url in self.sitemap_urls:
                policy.url(url, auxiliary=True)
        self.storage_path = (REPOSITORY_DIR / self.storage_path).resolve()
        return self

    def policy(self) -> CrawlPolicy:
        return CrawlPolicy(
            self.allowed_domains, include=self.include_paths, exclude=self.exclude_paths,
            include_blogs=self.include_blogs, query_limit=self.max_query_parameters,
        )
