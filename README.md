# feedrule-rss-client

Fetches RSS/Atom feeds from URLs you don't trust. It returns the response body and does not parse
it. Used by the [Feedrule Indexer](https://github.com/feedrule/indexer).

- Connects only to public IP addresses. The check runs on the exact address the socket connects to,
  on every redirect, so DNS rebinding doesn't get around it.
- Only `http` and `https`, ports 80 and 443, and no credentials in the URL.
- At most 3 redirects, 7 seconds and 5 MB per fetch. The size is counted after decompression, so
  gzip bombs fail.
- No cookies, and proxy environment variables are ignored.
- Limits the requests at once, in total and per host.
- `fetch` never raises: a failure is an error code in the result.

## Install

Needs Python 3.13 or later. Each
[release](https://github.com/feedrule/rss-client/releases) has a wheel:

```sh
uv add https://github.com/feedrule/rss-client/releases/download/v0.1.0/feedrule_rss_client-0.1.0-py3-none-any.whl
```

## Use

```python
import asyncio

from feedrule_rss_client import FetchConfig, open_fetcher


async def main() -> None:
    config = FetchConfig(user_agent="Example-Bot/1.0 (+https://bot.example)")
    async with open_fetcher(config) as fetcher:
        result = await fetcher.fetch("https://github.com/feedrule/indexer/commits.atom")
    if result.error is None:
        print(result.http_status, len(result.body or b""))
    else:
        print(result.error, result.detail)


asyncio.run(main())
```

The User-Agent is `FR Python RSS Client` unless you set one. `FetchConfig` also holds the limits.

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
