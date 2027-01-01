"""Fetch untrusted feed URLs safely: public addresses only, few redirects, hard limits."""

from feedrule_rss_client.errors import ErrorCode, FetchError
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
    "ErrorCode",
    "FetchConfig",
    "FetchError",
    "FetchResult",
    "Fetcher",
    "is_public_ip",
    "open_fetcher",
    "validate_url",
]
