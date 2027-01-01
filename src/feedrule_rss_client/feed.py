"""Read an RSS or Atom body: what the feed says about itself and each of its items.

Formats: RSS 0.9x and 2.0, RSS 1.0 and 0.90 (RDF), Atom 1.0 and 0.3. Only the body counts, not
the Content-Type it came with.

Parsed with defusedxml: entity declarations and external references are refused, and DTDs are
never loaded. A bare <!DOCTYPE> (common in RSS 0.91) is fine, since nothing is fetched or expanded
from it.

Everything read is untrusted. Text is plain (no markup), on one line and printable, but not cut:
it can be as long as the body. URLs are absolute http(s) ones, or None, and none is ever fetched,
except `Item.link`, which is as written. `Content.html` is the feed's own HTML: sanitize it before
showing it.
"""

import email.utils
import html
import re
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cached_property
from typing import Literal
from xml.etree.ElementTree import Element, ParseError

from defusedxml import DefusedXmlException
from defusedxml import ElementTree as SafeET

from feedrule_rss_client.errors import ErrorCode, FeedError

ATOM = "{http://www.w3.org/2005/Atom}"
ATOM03 = "{http://purl.org/atom/ns#}"
RDF = "{http://www.w3.org/1999/02/22-rdf-syntax-ns#}"
RSS10 = "{http://purl.org/rss/1.0/}"
RSS090 = "{http://my.netscape.com/rdf/simple/0.9/}"
DC = "{http://purl.org/dc/elements/1.1/}"
DCTERMS = "{http://purl.org/dc/terms/}"
ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
ADMIN = "{http://webns.net/mvcb/}"
MEDIA = "{http://search.yahoo.com/mrss/}"
YT = "{http://www.youtube.com/xml/schemas/2015}"
CC = "{http://backend.userland.com/creativeCommonsRssModule}"
CONTENT = "{http://purl.org/rss/1.0/modules/content/}"

MAX_URL_LEN = 2048
MAX_AUTHOR_LEN = 200  # characters read of an author field
AUDIO_EXTENSIONS = (".mp3", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wav", ".flac")
VIDEO_EXTENSIONS = (".mp4", ".m4v", ".webm", ".mov", ".mkv")

_TAG = re.compile(r"<[^>]*>")
# Elements whose content is code, not text: dropped whole (to the end if never closed).
_CODE = re.compile(r"<(script|style|noscript|template)\b.*?(</\1\s*>|$)", re.IGNORECASE | re.DOTALL)
_EMAIL = re.compile(r"\S*@\S*")
_XHTML_ATTRS = ("href", "src", "alt", "rel")
_DECLARED_ENCODING = re.compile(
    rb"""^(?:\xef\xbb\xbf)?\s*<\?xml\s[^>]*?\bencoding\s*=\s*["']([A-Za-z0-9._:-]{1,40})["']"""
)

type Kind = Literal["rss", "rdf", "atom", "atom03"]


@dataclass(frozen=True, slots=True)
class _Format:
    """Where a format keeps what an item says."""

    ns: str
    atom: bool
    dates: tuple[str, ...]
    contents: tuple[str, ...]


_RSS = _Format(
    "",
    False,
    ("pubDate", f"{DC}date", f"{ATOM}updated", f"{ATOM}published"),
    ("description", f"{CONTENT}encoded"),
)
_ATOM10 = _Format(
    ATOM,
    True,
    (f"{ATOM}updated", f"{ATOM}published"),
    (f"{ATOM}summary", f"{ATOM}content"),
)
_ATOM03 = _Format(
    ATOM03,
    True,
    (f"{ATOM03}modified", f"{ATOM03}issued", f"{ATOM03}created"),
    (f"{ATOM03}summary", f"{ATOM03}content"),
)


def _rdf_format(ns: str) -> _Format:
    dates = (f"{DC}date", f"{DCTERMS}modified", f"{DCTERMS}issued")
    return _Format(ns, False, dates, (f"{ns}description",))


class Content:
    """One of the elements that hold an item's text (RSS <description> or <content:encoded>, Atom
    <summary> or <content>)."""

    def __init__(self, element: Element) -> None:
        self._element = element

    @cached_property
    def text(self) -> str:
        """Without markup, nor the contents of script, style, noscript and template elements."""
        return _text_of(self._element, markup=True) or ""

    @cached_property
    def html(self) -> str:
        """As HTML, unsanitized. Atom's XHTML is written back out with only its `href`, `src`,
        `alt` and `rel` attributes, or as text if it is nested too deep."""
        el = self._element
        if not len(el):
            return el.text or ""
        try:
            return _xhtml(el)
        except RecursionError:
            return html.escape(" ".join(el.itertext()), quote=False)


class Item:
    """An RSS <item> or Atom <entry>. Each property is worked out when it is first read, so a
    large feed costs little if only some of its items are. An item keeps the feed's XML in memory:
    take what you need and let it go."""

    def __init__(self, element: Element, fmt: _Format, feed_author: str | None = None) -> None:
        self._element = element
        self._format = fmt
        self._feed_author = feed_author

    @cached_property
    def link(self) -> str | None:
        """As written, only its printable characters: not resolved and not checked, so it can be
        relative or a `javascript:` URL. `clean_url` gives a safe one."""
        if self._format.atom:
            raw = next(
                (
                    link.get("href")
                    for link in self._element.findall(f"{self._format.ns}link")
                    if (link.get("rel") or "alternate").strip().lower() == "alternate"
                ),
                None,
            )
        else:
            raw = self._element.findtext(f"{self._format.ns}link")
        return "".join(c for c in (raw or "") if c.isprintable()).strip() or None

    @cached_property
    def title(self) -> str | None:
        return _text_of(self._element.find(f"{self._format.ns}title"), markup=True)

    @cached_property
    def dates(self) -> tuple[datetime, ...]:
        """Every date it has (published, updated, ...) that can be read, in no useful order. As
        the feed says: some are in the future."""
        found = (parse_date(self._element.findtext(tag)) for tag in self._format.dates)
        return tuple(d for d in found if d is not None)

    @cached_property
    def contents(self) -> tuple[Content, ...]:
        """The elements that hold its text, the summary before the full content."""
        found = (self._element.find(tag) for tag in self._format.contents)
        return tuple(Content(el) for el in found if el is not None)

    @cached_property
    def content(self) -> Content | None:
        """The one with the longest text: RSS <description> and Atom <summary> are often an
        excerpt of the post that the other has in full. None if the item has no text."""
        best = max(self.contents, key=lambda c: len(c.text), default=None)
        return best if best is not None and best.text else None

    @cached_property
    def categories(self) -> tuple[str, ...]:
        """RSS <category>, Atom <category term|label> and dc:subject, split on commas, each once."""
        found: dict[str, None] = {}
        for child in self._element:
            if child.tag in ("category", f"{DC}subject"):
                value = child.text
            elif child.tag in (f"{ATOM}category", f"{ATOM03}category"):
                value = child.get("term") or child.get("label") or child.text
            else:
                continue
            for part in (value or "").split(","):
                if category := _clean_text(part):
                    found.setdefault(category)
        return tuple(found)

    @cached_property
    def author(self) -> str | None:
        """A name, never an email address: dc:creator, RSS <author>, Atom <author><name> or
        <itunes:author>; an Atom entry without one has its feed's."""
        for path in (
            f"{DC}creator",
            "author",
            f"{ATOM}author/{ATOM}name",
            f"{ATOM03}author/{ATOM03}name",
            f"{ITUNES}author",
        ):
            if name := _author_name(_text_of(self._element.find(path))):
                return name
        return self._feed_author

    @cached_property
    def media(self) -> Literal["audio", "video"] | None:
        """What it carries, from enclosures, Media RSS and YouTube elements."""
        item = self._element
        if item.find(f"{YT}videoId") is not None:
            return "video"
        found: set[str] = set()
        candidates: list[tuple[str, str]] = []
        for enc in item.findall("enclosure"):
            candidates.append((enc.get("type") or "", enc.get("url") or ""))
        for ns in (ATOM, ATOM03):
            for link in item.findall(f"{ns}link"):
                if (link.get("rel") or "").strip().lower() == "enclosure":
                    candidates.append((link.get("type") or "", link.get("href") or ""))
        for media in item.iter(f"{MEDIA}content"):
            medium = (media.get("medium") or "").lower()
            if medium in ("audio", "video"):
                found.add(medium)
            candidates.append((media.get("type") or "", media.get("url") or ""))
        for mime, href in candidates:
            major = mime.split("/")[0].strip().lower()
            try:
                path = urllib.parse.urlsplit(href.strip()).path.lower()
            except ValueError:
                path = ""
            if major == "video" or path.endswith(VIDEO_EXTENSIONS):
                found.add("video")
            elif major == "audio" or path.endswith(AUDIO_EXTENSIONS):
                found.add("audio")
        if "video" in found:
            return "video"
        return "audio" if "audio" in found else None


@dataclass(frozen=True, slots=True)
class Feed:
    """A feed, its fields named after their Atom counterparts."""

    kind: Kind  # rdf: RSS 1.0 or 0.90
    items: tuple[Item, ...]  # in the feed's order, usually newest first
    title: str | None = None
    subtitle: str | None = None  # Atom <subtitle>, RSS <description>
    site_url: str | None = None  # the website the feed belongs to
    self_url: str | None = None  # where the feed says it lives (atom:link rel=self)
    new_feed_url: str | None = None  # <itunes:new-feed-url>: the feed has moved
    generator: str | None = None
    ttl: int | None = None  # minutes, RSS only
    icon: str | None = None
    logo: str | None = None  # Atom <logo>, RSS <image><url>, <itunes:image>
    rights: str | None = None  # Atom <rights>, RSS <copyright>, dc:rights
    license: str | None = None  # link rel=license, creativeCommons:license


def parse_feed(body: bytes, base_url: str | None = None) -> Feed:
    """Read a feed; `base_url` (the URL it was fetched from) resolves its relative links. Raises
    FeedError, and nothing else, if the body isn't a feed (`not_a_feed`) or is broken or forbidden
    XML (`parse_error`)."""
    if not body.lstrip(b"\xef\xbb\xbf \t\r\n").startswith(b"<"):
        raise FeedError(ErrorCode.NOT_A_FEED, "body is not XML")
    try:
        try:
            root = _parse_xml(body)
        except DefusedXmlException:
            raise  # a ValueError too: handled below, never retried
        except (ValueError, LookupError):
            # Expat refuses a declared multi-byte or unknown encoding: re-encode and retry.
            root = _parse_xml(_as_utf8(body))
    except DefusedXmlException as exc:
        raise FeedError(ErrorCode.PARSE_ERROR, f"forbidden XML: {type(exc).__name__}") from exc
    except ParseError as exc:
        if _looks_like_html(body):
            raise FeedError(ErrorCode.NOT_A_FEED, "HTML document") from exc
        raise FeedError(ErrorCode.PARSE_ERROR, str(exc)) from exc
    if root.tag == "rss":
        return _rss(root, base_url)
    if root.tag in (f"{ATOM}feed", f"{ATOM03}feed"):
        return _atom(root, base_url)
    if root.tag == f"{RDF}RDF":
        return _rdf(root, base_url)
    raise FeedError(ErrorCode.NOT_A_FEED, f"root element {root.tag[:100]}")


def _rss(root: Element, base: str | None) -> Feed:
    channel = root.find("channel")
    if channel is None:
        raise FeedError(ErrorCode.NOT_A_FEED, "<rss> without <channel>")
    image = channel.find(f"{ITUNES}image")
    return Feed(
        kind="rss",
        items=tuple(Item(i, _RSS) for i in channel.findall("item") or root.findall("item")),
        title=_text_of(channel.find("title"), markup=True),
        subtitle=_text_of(channel.find("description"), markup=True),
        site_url=clean_url(channel.findtext("link"), base),
        self_url=_link(channel, ATOM, "self", base),
        new_feed_url=clean_url(channel.findtext(f"{ITUNES}new-feed-url"), base),
        generator=_clean_text(channel.findtext("generator")),
        ttl=_ttl(channel.findtext("ttl")),
        icon=clean_url(channel.findtext(f"{ATOM}icon"), base),
        logo=clean_url(channel.findtext("image/url"), base)
        or (clean_url(image.get("href"), base) if image is not None else None),
        rights=_text_of(channel.find("copyright")) or _text_of(channel.find(f"{DC}rights")),
        license=clean_url(channel.findtext(f"{CC}license"), base)
        or _link(channel, ATOM, "license", base),
    )


def _atom(root: Element, base: str | None) -> Feed:
    fmt = _ATOM10 if root.tag == f"{ATOM}feed" else _ATOM03
    ns = fmt.ns
    author = _author_name(_text_of(root.find(f"{ns}author/{ns}name")))
    return Feed(
        kind="atom" if ns == ATOM else "atom03",
        items=tuple(Item(e, fmt, author) for e in root.findall(f"{ns}entry")),
        title=_text_of(root.find(f"{ns}title")),
        subtitle=_text_of(root.find(f"{ns}subtitle" if ns == ATOM else f"{ns}tagline")),
        site_url=_link(root, ns, "alternate", base),
        self_url=_link(root, ns, "self", base),
        generator=_atom_generator(root.find(f"{ns}generator")),
        icon=clean_url(root.findtext(f"{ns}icon"), base),
        logo=clean_url(root.findtext(f"{ns}logo"), base),
        rights=_text_of(root.find(f"{ns}rights" if ns == ATOM else f"{ns}copyright")),
        license=_link(root, ns, "license", base),
    )


def _rdf(root: Element, base: str | None) -> Feed:
    ns = RSS10
    channel = root.find(f"{RSS10}channel")
    if channel is None:
        ns, channel = RSS090, root.find(f"{RSS090}channel")
    if channel is None:
        raise FeedError(ErrorCode.NOT_A_FEED, "RDF document without an RSS channel")
    fmt = _rdf_format(ns)
    agent = channel.find(f"{ADMIN}generatorAgent")
    return Feed(
        kind="rdf",
        items=tuple(
            Item(i, fmt) for i in root.findall(f"{RSS10}item") + root.findall(f"{RSS090}item")
        ),
        title=_text_of(channel.find(f"{ns}title"), markup=True),
        subtitle=_text_of(channel.find(f"{ns}description"), markup=True),
        site_url=clean_url(channel.findtext(f"{ns}link"), base),
        generator=_clean_text(agent.get(f"{RDF}resource")) if agent is not None else None,
        logo=clean_url(root.findtext(f"{ns}image/{ns}url"), base),
        rights=_text_of(channel.find(f"{DC}rights")),
        license=clean_url(channel.findtext(f"{CC}license"), base),
    )


def clean_url(value: str | None, base: str | None = None) -> str | None:
    """An absolute http(s) URL of at most MAX_URL_LEN characters, without control characters, or
    None. Says nothing about where it leads: `Fetcher` checks that."""
    if not value or not (value := value.strip()) or len(value) > MAX_URL_LEN:
        return None
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return None
    try:
        joined = urllib.parse.urljoin(base, value) if base else value
        scheme = urllib.parse.urlsplit(joined).scheme.lower()
    except ValueError:
        return None
    if scheme not in ("http", "https") or len(joined) > MAX_URL_LEN:
        return None
    return joined


def parse_date(text: str | None) -> datetime | None:
    """RFC 822 (RSS) or ISO 8601 (Atom, Dublin Core). Naive times are taken as UTC."""
    if not text or not (value := text.strip()):
        return None
    rfc822: Callable[[str], datetime] = email.utils.parsedate_to_datetime
    iso: Callable[[str], datetime] = datetime.fromisoformat
    for parser in (iso, rfc822) if value[:4].isdigit() else (rfc822, iso):
        try:
            dt = parser(value)
        except (ValueError, TypeError, IndexError, OverflowError):
            continue
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    return None


def _parse_xml(body: bytes) -> Element:
    return SafeET.fromstring(body, forbid_dtd=False, forbid_entities=True, forbid_external=True)


def _looks_like_html(body: bytes) -> bool:
    head = body.lstrip(b"\xef\xbb\xbf \t\r\n")[:1024].lower()
    return head.startswith(b"<!doctype html") or b"<html" in head


def _as_utf8(body: bytes) -> bytes:
    """The body re-encoded as UTF-8, for an encoding expat can't read itself (Shift_JIS, EUC-JP,
    GB2312, Big5, EUC-KR, ...: "multi-byte encodings are not supported"). Decoded with Python's
    codecs from just after the declared name, which is ASCII in all of them; the declaration then
    says UTF-8. Undecodable bytes become U+FFFD. The result is parsed with the same protections."""
    match = _DECLARED_ENCODING.match(body[:512])
    if match is None:
        raise FeedError(ErrorCode.PARSE_ERROR, "unsupported encoding")
    name = match.group(1).decode("ascii")
    try:
        rest = body[match.end(1) :].decode(name, errors="replace")
    except LookupError as exc:
        raise FeedError(ErrorCode.PARSE_ERROR, f"unknown encoding {name}") from exc
    return body[: match.start(1)] + b"UTF-8" + rest.encode("utf-8")


def _clean_text(value: str | None) -> str | None:
    """Printable text on one line."""
    if not value:
        return None
    return " ".join("".join(c if c.isprintable() else " " for c in value).split()) or None


def _strip_tags(text: str) -> str:
    # Nothing after the last ">" can be a tag. Looked for there, every "<" would be scanned to the
    # end of the text: hours for a body full of them.
    end = text.rfind(">") + 1
    return _TAG.sub(" ", text[:end]) + text[end:]


def _text_of(el: Element | None, *, markup: bool = False) -> str | None:
    """Plain text of an element. markup=True strips tags from escaped HTML (RSS descriptions,
    Atom type="html"), and the contents of script, style, noscript and template elements;
    Atom type="xhtml" content is child elements, so itertext covers it."""
    if el is None:
        return None
    text = "".join(el.itertext())
    if markup or el.get("type") == "html":
        text = html.unescape(_strip_tags(_CODE.sub(" ", text)))
    return _clean_text(text)


def _xhtml(el: Element) -> str:
    parts = [html.escape(el.text or "", quote=False)]
    for child in el:
        if isinstance(child.tag, str):  # not a comment or processing instruction
            tag = child.tag.rsplit("}", 1)[-1]
            kept = "".join(
                f' {k}="{html.escape(v)}"' for k, v in child.attrib.items() if k in _XHTML_ATTRS
            )
            parts.append(f"<{tag}{kept}>{_xhtml(child)}</{tag}>")
        parts.append(html.escape(child.tail or "", quote=False))
    return "".join(parts)


def _link(parent: Element, ns: str, rel: str, base: str | None) -> str | None:
    """The first usable <link> child of this kind; one without a rel is an alternate."""
    for link in parent.findall(f"{ns}link"):
        if (link.get("rel") or "alternate").strip().lower() == rel and (
            href := clean_url(link.get("href"), base)
        ):
            return href
    return None


def _atom_generator(el: Element | None) -> str | None:
    if el is None:
        return None
    text = (el.text or "").strip()
    version = (el.get("version") or "").strip()
    if version and version not in text:
        text = f"{text} {version}"
    return _clean_text(text)


def _ttl(text: str | None) -> int | None:
    try:
        value = int((text or "").strip())
    except ValueError:
        return None
    return value if value >= 0 else None


def _author_name(value: str | None) -> str | None:
    """A name from an author field, email addresses left out: RSS writes "jo@x.org (Jo Bloggs)"
    (Blogger: "noreply@blogger.com (Jo)"); a bare address gives None."""
    if not value:
        return None
    text = _EMAIL.sub(" ", value[:MAX_AUTHOR_LEN])
    if (match := re.search(r"\(([^()]*)\)", text)) and match.group(1).strip():
        text = match.group(1)
    return _clean_text(text.strip(" ()<>,;"))
