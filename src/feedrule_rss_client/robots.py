"""robots.txt: may we fetch a URL? Read the way Google reads it: the group naming our token, else
`*`, the longest matching rule winning (protego), at most MAX_BYTES read. The caller fetches the
robots.txt (`robots_url`): a missing one (4xx) or any other unusable answer means no rules; a
server or network error (UNREACHABLE) means the URL should not be fetched for now."""

from urllib.parse import urlsplit, urlunsplit

from protego import Protego

from feedrule_rss_client.errors import ErrorCode

MAX_BYTES = 500 * 1024  # what RFC 9309 asks a crawler to read at least
# Google stops fetching from a site whose robots.txt answers these, until it can read it again.
UNREACHABLE = frozenset(
    {
        ErrorCode.DNS_NXDOMAIN,
        ErrorCode.DNS_TEMPORARY,
        ErrorCode.DNS_ERROR,
        ErrorCode.CONNECT_ERROR,
        ErrorCode.TLS_ERROR,
        ErrorCode.TIMEOUT,
        ErrorCode.RATE_LIMITED,
        ErrorCode.HTTP_5XX,
    }
)


def robots_url(url: str) -> str:
    """The robots.txt of `url`'s site (scheme, host and port)."""
    parts = urlsplit(url)
    return urlunsplit((parts.scheme, parts.netloc, "/robots.txt", "", ""))


def allows(robots: bytes | None, url: str, token: str) -> bool:
    """Whether the robots.txt `robots` (None: there is none) lets the crawler named `token` (the
    product name its User-Agent starts with, e.g. "Example-Bot") fetch `url`."""
    if not robots:
        return True
    try:
        rules = Protego.parse(robots[:MAX_BYTES].decode("utf-8", "replace"))
        return bool(rules.can_fetch(url, token))
    except Exception:  # noqa: BLE001 - a robots.txt protego cannot read has no rules
        return True
