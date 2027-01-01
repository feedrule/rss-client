import pytest

from feedrule_rss_client.robots import allows, robots_url

FEED = "https://blog.example/feed/"


def test_robots_url_is_the_sites() -> None:
    assert (
        robots_url("https://blog.example:443/a/feed?x=1") == "https://blog.example:443/robots.txt"
    )
    assert robots_url("http://blog.example/feed") == "http://blog.example/robots.txt"


@pytest.mark.parametrize(
    ("robots", "allowed"),
    [
        (None, True),  # none (or a 4xx)
        (b"", True),
        (b"User-agent: *\nDisallow: /\n", False),
        (b"User-agent: *\nDisallow: /\nAllow: /feed/\n", True),  # the longest rule wins
        (b"User-agent: *\nDisallow: /private/\n", True),
        (b"User-agent: Example-Bot\nDisallow: /\n\nUser-agent: *\nAllow: /\n", False),
        (b"User-agent: Example-Bot\nAllow: /\n\nUser-agent: *\nDisallow: /\n", True),
        (b"User-agent: GPTBot\nDisallow: /\n\nUser-agent: CCBot\nDisallow: /\n", True),  # AI bots
        (b"User-agent: *\nDisallow: /*.xml$\n", True),
        (b"User-agent: *\nDisallow: /*/feed/$\n", True),
        (b"User-agent: *\nDisallow: /fe\n", False),  # a prefix of the path
        (b"<html><body>Not found</body></html>", True),  # a soft 404: no rules
    ],
)
def test_allows(robots: bytes | None, allowed: bool) -> None:
    assert allows(robots, FEED, "Example-Bot") is allowed
