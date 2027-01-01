import time
from datetime import UTC, datetime
from html import escape
from pathlib import Path

import pytest

from feedrule_rss_client import ErrorCode, Feed, FeedError, clean_url, parse_date, parse_feed

FIXTURES = Path(__file__).parent / "fixtures"


def parse(name: str) -> Feed:
    return parse_feed((FIXTURES / name).read_bytes())


def error_of(body: bytes) -> ErrorCode:
    with pytest.raises(FeedError) as info:
        parse_feed(body)
    return info.value.code


def rss(items: str = "", channel: str = "") -> Feed:
    return parse_feed(
        f"""<rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/"
        xmlns:atom="http://www.w3.org/2005/Atom" xmlns:media="http://search.yahoo.com/mrss/"
        xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"
        xmlns:cc="http://backend.userland.com/creativeCommonsRssModule"
        xmlns:content="http://purl.org/rss/1.0/modules/content/">
        <channel>{channel}{items}</channel></rss>""".encode(),
        "https://blog.example/feed",
    )


def atom(body: str) -> Feed:
    return parse_feed(
        f'<feed xmlns="http://www.w3.org/2005/Atom">{body}</feed>'.encode(),
        "https://blog.example/atom.xml",
    )


def newest(feed: Feed) -> datetime | None:
    return max((d for item in feed.items for d in item.dates), default=None)


def test_formats() -> None:
    feed = parse("rss2.xml")
    assert (feed.kind, len(feed.items), feed.ttl) == ("rss", 3, 60)
    assert newest(feed) == datetime(2024, 3, 5, 8, 30, tzinfo=UTC)
    feed = parse("atom.xml")
    assert (feed.kind, len(feed.items), feed.ttl) == ("atom", 2, None)
    assert newest(feed) == datetime(2025, 5, 20, tzinfo=UTC)
    feed = parse("rss10.xml")
    assert (feed.kind, len(feed.items)) == ("rdf", 2) and feed.title
    assert newest(feed) == datetime(2019, 4, 2, 10, tzinfo=UTC)


def test_atom_03() -> None:
    feed = parse_feed(
        b"""<feed version="0.3" xmlns="http://purl.org/atom/ns#"><title>Old</title>
        <tagline>Tag</tagline><copyright>(c)</copyright><link href="https://a.example/"/>
        <entry><title>One</title><link href="/1"/><issued>2004-01-01</issued>
          <modified>2004-02-01T00:00:00Z</modified><summary>S</summary></entry></feed>"""
    )
    assert (feed.kind, feed.title, feed.subtitle, feed.rights) == ("atom03", "Old", "Tag", "(c)")
    (item,) = feed.items
    assert (item.title, item.link) == ("One", "/1") and len(item.dates) == 2
    assert item.content is not None and item.content.text == "S"


def test_rss_090() -> None:
    feed = parse_feed(
        b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
        xmlns="http://my.netscape.com/rdf/simple/0.9/"><channel><title>T</title>
        <link>https://a.example/</link></channel>
        <item><title>One</title><link>https://a.example/1</link></item></rdf:RDF>"""
    )
    assert (feed.kind, feed.title, feed.site_url) == ("rdf", "T", "https://a.example/")
    assert [i.link for i in feed.items] == ["https://a.example/1"]


# What is refused


def test_external_doctype_is_parsed_without_loading_it() -> None:
    feed = parse("rss091_doctype.xml")
    assert (feed.kind, len(feed.items), newest(feed)) == ("rss", 1, None)


@pytest.mark.parametrize("name", ["billion_laughs.xml", "xxe.xml", "broken.xml"])
def test_forbidden_or_broken_xml(name: str) -> None:
    assert error_of((FIXTURES / name).read_bytes()) is ErrorCode.PARSE_ERROR


@pytest.mark.parametrize("name", ["page.html", "sitemap.xml"])
def test_other_documents_are_not_feeds(name: str) -> None:
    assert error_of((FIXTURES / name).read_bytes()) is ErrorCode.NOT_A_FEED


@pytest.mark.parametrize(
    "body",
    [
        b'{"version": "https://jsonfeed.org/version/1"}',
        b"",
        b"hello",
        b"<rss version='2.0'/>",
        b"<!DOCTYPE html><html><p>unclosed</html>",
        b"<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'/>",
    ],
)
def test_not_a_feed(body: bytes) -> None:
    assert error_of(body) is ErrorCode.NOT_A_FEED


@pytest.mark.parametrize("encoding", ["Shift_JIS", "EUC-JP", "GB2312", "Big5", "EUC-KR"])
def test_encodings_expat_refuses(encoding: str) -> None:
    title = {"Big5": "繁體中文", "GB2312": "简体中文", "EUC-KR": "한국어"}.get(
        encoding, "日本語のブログ"
    )
    xml = (
        f'<?xml version="1.0" encoding="{encoding}"?>\n'
        f"<rss><channel><title>{title}</title><item><title>x</title></item></channel></rss>"
    )
    assert parse_feed(xml.encode(encoding)).title == title


def test_unknown_encoding() -> None:
    body = b'<?xml version="1.0" encoding="x-no-such-charset"?><rss><channel/></rss>'
    assert error_of(body) is ErrorCode.PARSE_ERROR


def test_reencoding_keeps_the_xml_protections() -> None:
    bomb = (
        '<?xml version="1.0" encoding="Shift_JIS"?>'
        '<!DOCTYPE r [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]><rss>&b;</rss>'
    ).encode("shift_jis")
    assert error_of(bomb) is ErrorCode.PARSE_ERROR


def test_hostile_text_takes_no_longer_than_it_should() -> None:
    """Each pattern scanned to the end from every start took minutes on a body of this size."""
    size = 1_000_000
    start = time.perf_counter()
    for text in ("<" * size, "<script" * (size // 7), "a" * size, "(" * size, "</script " * 99_999):
        feed = rss(f"<item><title>{escape(text)}</title><author>{escape(text)}</author></item>")
        (item,) = feed.items
        assert item.title is None or len(item.title) <= size
        assert item.author is None or len(item.author) <= 200
    assert time.perf_counter() - start < 20


# What the feed says about itself


def test_rss_fields() -> None:
    feed = rss(
        channel="""<title>  CSS &amp; More  </title><link>https://blog.example/</link>
        <atom:link rel="self" href="/feed.xml"/>
        <itunes:new-feed-url>https://new.example/podcast.xml</itunes:new-feed-url>
        <description>&lt;p&gt;Notes on &lt;b&gt;CSS&lt;/b&gt;&lt;/p&gt;</description>
        <generator>  WordPress 6.4
        </generator><image><url>/logo.png</url></image><copyright>(c) 2024 Someone</copyright>
        <cc:license>https://creativecommons.org/licenses/by/4.0/</cc:license>"""
    )
    assert (feed.title, feed.subtitle) == ("CSS & More", "Notes on CSS")
    assert feed.site_url == "https://blog.example/"
    assert feed.self_url == "https://blog.example/feed.xml"  # relative, resolved
    assert feed.new_feed_url == "https://new.example/podcast.xml"
    assert feed.generator == "WordPress 6.4"
    assert feed.logo == "https://blog.example/logo.png" and feed.icon is None
    assert feed.rights == "(c) 2024 Someone"
    assert feed.license == "https://creativecommons.org/licenses/by/4.0/"
    assert feed.items == ()


def test_atom_fields() -> None:
    feed = atom(
        """<title type="html">A &lt;em&gt;tiny&lt;/em&gt; blog</title>
        <subtitle type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">Short <b>notes</b></div>
        </subtitle><icon>/favicon.ico</icon><logo>https://a.example/logo.svg</logo>
        <rights>CC BY-SA</rights><link href="/atom.xml" rel="self"/><link href="/"/>
        <link rel="license" href="https://creativecommons.org/licenses/by-sa/4.0/"/>
        <generator uri="https://jekyllrb.com/" version="4.3.2">Jekyll</generator>"""
    )
    assert (feed.title, feed.subtitle) == ("A tiny blog", "Short notes")
    assert feed.icon == "https://blog.example/favicon.ico"
    assert feed.logo == "https://a.example/logo.svg"
    assert feed.site_url == "https://blog.example/"
    assert feed.self_url == "https://blog.example/atom.xml"
    assert feed.license == "https://creativecommons.org/licenses/by-sa/4.0/"
    assert (feed.rights, feed.generator) == ("CC BY-SA", "Jekyll 4.3.2")


def test_rdf_generator_is_an_address() -> None:
    feed = parse_feed(
        b"""<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
        xmlns="http://purl.org/rss/1.0/" xmlns:admin="http://webns.net/mvcb/">
        <channel><link>http://example.org/</link>
        <admin:generatorAgent rdf:resource="http://www.movabletype.org/?v=3.2"/></channel>
        </rdf:RDF>"""
    )
    assert feed.generator == "http://www.movabletype.org/?v=3.2"


@pytest.mark.parametrize("ttl", ["abc", "-5", "", "9" * 5000])
def test_bad_ttl(ttl: str) -> None:
    assert rss(channel=f"<ttl>{ttl}</ttl>").ttl is None


def test_unsafe_urls_are_dropped_and_text_is_one_printable_line() -> None:
    feed = rss(channel="<title>T\u200bitle\n\tx</title><image><url>javascript:x</url></image>")
    assert (feed.title, feed.logo) == ("T itle x", None)


# What it says about its items


def test_links_as_written() -> None:
    feed = rss(
        "<item><link> https://a.example/1 </link></item><item><link>/2</link></item>"
        "<item/><item><link>javascript:alert(1)</link></item>"
    )
    assert [i.link for i in feed.items] == [
        "https://a.example/1",
        "/2",
        None,
        "javascript:alert(1)",
    ]
    feed = atom(
        '<entry><link rel="enclosure" href="/a.mp3"/><link href="/post"/></entry>'
        '<entry><link rel="alternate" href="/x"/></entry>'
    )
    assert [i.link for i in feed.items] == ["/post", "/x"]


def test_every_readable_date_future_ones_too() -> None:
    (item,) = rss(
        "<item><pubDate>Fri, 31 Dec 2099 00:00:00 GMT</pubDate><dc:date>2026-11-23</dc:date>"
        "<atom:updated>soon</atom:updated></item>"
    ).items
    assert item.dates == (datetime(2099, 12, 31, tzinfo=UTC), datetime(2026, 11, 23, tzinfo=UTC))


def test_content_is_the_longest_one_without_markup_or_code() -> None:
    full = "<p>The whole <b>post</b>.</p><style>p { }</style><SCRIPT>x()</SCRIPT> End <script>y("
    (item, empty) = rss(
        "<item><title>A &amp;amp; b</title><description>The whole […]</description>"
        f"<content:encoded>{escape(full)}</content:encoded></item><item><description/></item>"
    ).items
    assert item.title == "A & b"
    assert [c.text for c in item.contents] == ["The whole […]", "The whole post . End"]
    assert item.content is item.contents[1] and item.content.html == full
    assert empty.content is None and [c.text for c in empty.contents] == [""]


def test_text_that_only_looks_like_a_tag_is_kept() -> None:
    (item,) = rss(f"<item><title>{escape('a <b>c</b> if x < y')}</title></item>").items
    assert item.title == "a c if x < y"


def test_xhtml_content_as_html() -> None:
    (item,) = atom(
        """<entry><content type="xhtml"><div xmlns="http://www.w3.org/1999/xhtml">A
        <a href="/y?a=1&amp;b=2" onclick="z()" rel="nofollow">link</a> &lt;text&gt;</div></content>
        </entry>"""
    ).items
    assert item.content is not None
    assert " ".join(item.content.html.split()) == (
        '<div>A <a href="/y?a=1&amp;b=2" rel="nofollow">link</a> &lt;text&gt;</div>'
    )


def test_xhtml_nested_too_deep_is_text() -> None:
    deep = "<b>" * 3000 + "x &lt; y" + "</b>" * 3000
    (item,) = atom(f'<entry><content type="xhtml">{deep}</content></entry>').items
    assert item.content is not None and item.content.html.strip() == "x &lt; y"


def test_categories() -> None:
    (item, none) = rss(
        "<item><category>Web Dev, CSS</category><dc:subject>css</dc:subject>"
        "<category>  </category><category>CSS</category></item><item/>"
    ).items
    assert item.categories == ("Web Dev", "CSS", "css") and none.categories == ()
    (item,) = atom('<entry><category term="rust"/><category label="WebAssembly"/></entry>').items
    assert item.categories == ("rust", "WebAssembly")


def test_authors_are_names_only() -> None:
    feed = rss(
        "<item><author>noreply@blogger.com (Jo Bloggs)</author></item>"
        "<item><dc:creator><![CDATA[ admin ]]></dc:creator></item>"
        "<item><author>jo@example.org</author></item>"
        "<item><itunes:author>The Show</itunes:author></item><item/>"
    )
    assert [i.author for i in feed.items] == ["Jo Bloggs", "admin", None, "The Show", None]
    feed = atom(
        "<author><name>Feed Owner</name></author>"
        "<entry><author><name>Ann</name><email>a@x.org</email></author></entry><entry/>"
    )
    assert [i.author for i in feed.items] == ["Ann", "Feed Owner"]


def test_media() -> None:
    feed = rss(
        '<item><enclosure url="https://cdn.example/1" type="audio/mpeg"/></item>'
        '<item><enclosure url="https://cdn.example/2.m4a" type=""/></item>'
        '<item><media:group><media:content url="https://x.example/v" medium="video"/></media:group>'
        '</item><item><enclosure url="https://cdn.example/a.jpg" type="image/jpeg"/></item>'
    )
    assert [i.media for i in feed.items] == ["audio", "audio", "video", None]
    (item,) = atom(
        '<entry><v:videoId xmlns:v="http://www.youtube.com/xml/schemas/2015">a</v:videoId></entry>'
    ).items
    assert item.media == "video"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mon, 01 Jan 2024 10:00:00 +0000", datetime(2024, 1, 1, 10, tzinfo=UTC)),
        ("Mon, 01 Jan 2024 10:00:00 -0000", datetime(2024, 1, 1, 10, tzinfo=UTC)),
        ("2024-01-01T10:00:00Z", datetime(2024, 1, 1, 10, tzinfo=UTC)),
        ("2024-01-01", datetime(2024, 1, 1, tzinfo=UTC)),
        ("yesterday", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_date(text: str | None, expected: datetime | None) -> None:
    assert parse_date(text) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("javascript:alert(1)", None),
        ("file:///etc/passwd", None),
        ("https://a.example/\nx", None),
        ("https://a.example/\x00", None),
        ("https://a.example/" + "a" * 3000, None),
        ("  https://a.example/  ", "https://a.example/"),
        ("", None),
    ],
)
def test_clean_url(value: str, expected: str | None) -> None:
    assert clean_url(value) == expected
