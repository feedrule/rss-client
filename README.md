# feedrule-rss-client

Fetches RSS/Atom feeds from URLs you don't trust, and reads them. Used by the [Feedrule Indexer](https://github.com/feedrule/indexer).

- Connects only to public IP addresses. The check runs on the exact address the socket connects to,
  on every redirect, so DNS rebinding doesn't get around it.
- Only `http` and `https`, ports 80 and 443, and no credentials in the URL.
- At most 3 redirects, 7 seconds and 5 MB per fetch. The size is counted after decompression, so
  gzip bombs fail.
- No cookies, and proxy environment variables are ignored.
- Limits the requests at once, in total and per host.
- `fetch` never raises: a failure is an error code in the result.
- Reads RSS, RSS 1.0 (RDF) and Atom with defusedxml: no DTD is loaded and no entity expanded.

## Install

Needs Python 3.13 or later. Each
[release](https://github.com/feedrule/rss-client/releases) has a wheel:

```sh
uv add https://github.com/feedrule/rss-client/releases/download/v0.2.0/feedrule_rss_client-0.2.0-py3-none-any.whl
```

## Use

```python
import asyncio

from feedrule_rss_client import FeedError, FetchConfig, open_fetcher, parse_feed


async def main() -> None:
    config = FetchConfig(user_agent="Example-Bot/1.0 (+https://bot.example)")
    async with open_fetcher(config) as fetcher:
        result = await fetcher.fetch("https://github.blog/feed/")
    if result.error is not None:
        print(result.error, result.detail)
        return
    try:
        feed = parse_feed(result.body or b"", result.final_url)
    except FeedError as exc:
        print(exc.code, exc.detail)
        return
    print(feed.title, feed.site_url)
    for item in feed.items[:3]:
        print(item.title, item.link, item.content.text[:80] if item.content else "")


asyncio.run(main())
```

The User-Agent is `FR Python RSS Client` unless you set one. `FetchConfig` also holds the limits.

## What a feed says

`parse_feed` returns a `Feed`: its title, subtitle, website, icon and so on, and its `items`. An
`Item` has a title, link, dates, author, categories, audio or video, and its `content`, both as
plain `text` and as `html`. An item's properties are worked out when they are read, so use only
what you need.

It reports what the feed says and judges nothing: dates can be in the future, and text can be as
long as the body. All of it is untrusted:

- `content.html` is the feed's own HTML. Sanitize it before you show it.
- `item.link` is as written. `clean_url(item.link, result.final_url)` gives an absolute http(s) URL,
  or None.
- Escape the text wherever you print it in HTML.

## robots.txt

`fetch` does not read robots.txt by itself. To respect it, fetch it first:

```python
from feedrule_rss_client.robots import UNREACHABLE, allows, robots_url

robots = await fetcher.fetch(robots_url(url))
if robots.error not in UNREACHABLE and allows(robots.body, url, "Example-Bot"):
    result = await fetcher.fetch(url)
```

## Develop

```sh
uv run pytest
uv run ruff format . && uv run ruff check .
uv run mypy --strict src
```

The tests use a local server and a fake DNS, never the network.
