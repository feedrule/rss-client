"""Validating each URL (and each redirect target) before it is fetched."""

import ipaddress
from collections.abc import Callable, Collection
from urllib.parse import urlsplit

from yarl import URL

from feedrule_rss_client.errors import ErrorCode, FetchError
from feedrule_rss_client.ippolicy import IPAddress, is_public_ip

ALLOWED_SCHEMES = frozenset({"http", "https"})
DEFAULT_ALLOWED_PORTS = frozenset({80, 443})

type IPPolicy = Callable[[IPAddress | str], bool]


def validate_url(
    raw: str | URL,
    *,
    allowed_ports: Collection[int] = DEFAULT_ALLOWED_PORTS,
    policy: IPPolicy = is_public_ip,
) -> URL:
    """Return the parsed URL, or raise FetchError (invalid_url or blocked_ip).

    Hostnames are checked later, at connect time, by the guarded resolver. An IP-literal host
    never reaches the resolver, so it is checked here.
    """
    try:
        if isinstance(raw, str):
            if any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in raw):
                raise FetchError(ErrorCode.INVALID_URL, "whitespace or control character")
            if "@" in urlsplit(raw).netloc:
                # Checked on the raw text too: yarl drops an empty userinfo ("http://@host/").
                raise FetchError(ErrorCode.INVALID_URL, "credentials in URL")
            url = URL(raw)
        else:
            url = raw
        if url.scheme not in ALLOWED_SCHEMES:
            raise FetchError(ErrorCode.INVALID_URL, f"scheme {url.scheme!r} not allowed")
        if not url.host:
            raise FetchError(ErrorCode.INVALID_URL, "missing host")
        if url.user is not None or url.password is not None or "@" in (url.raw_authority or ""):
            raise FetchError(ErrorCode.INVALID_URL, "credentials in URL")
        port = url.explicit_port
        if port is not None and port not in allowed_ports:
            raise FetchError(ErrorCode.INVALID_URL, f"port {port} not allowed")
        host = url.host
    except FetchError:
        raise
    except (ValueError, TypeError, UnicodeError) as exc:
        raise FetchError(ErrorCode.INVALID_URL, str(exc) or type(exc).__name__) from exc

    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None and not policy(literal):
        raise FetchError(ErrorCode.BLOCKED_IP, f"{literal} is not a public address")
    return url.with_fragment(None)
