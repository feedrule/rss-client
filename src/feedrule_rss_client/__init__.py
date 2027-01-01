"""Fetch untrusted feed URLs safely (public addresses only, few redirects, hard limits) and read
the RSS or Atom they return."""

from feedrule_rss_client.errors import ErrorCode, FeedError, FetchError
from feedrule_rss_client.feed import Content, Feed, Item, clean_url, parse_date, parse_feed
from feedrule_rss_client.fetch import (
    DEFAULT_USER_AGENT,
    FetchConfig,
    Fetcher,
    FetchResult,
    open_fetcher,
)
from feedrule_rss_client.ippolicy import is_public_ip
from feedrule_rss_client.validate import validate_url

__all__ = [
    "DEFAULT_USER_AGENT",
    "Content",
    "ErrorCode",
    "Feed",
    "FeedError",
    "FetchConfig",
    "FetchError",
    "FetchResult",
    "Fetcher",
    "Item",
    "clean_url",
    "is_public_ip",
    "open_fetcher",
    "parse_date",
    "parse_feed",
    "validate_url",
]
