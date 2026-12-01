# Alert feed

`/feed` shows a chronological list. Local RUGSTAT events are always included. An optional JSONL file on the private `feed` branch of this same repo is merged in when it can be read.

The file path on that branch is `feed/alerts.jsonl`. One JSON object per line. Lines that are empty or not objects are ignored.

## Line schema

| field | type | required | meaning |
|---|---|---|---|
| `ts` | number | yes | UTC epoch milliseconds |
| `source` | string | yes | Who wrote the line, for example `x` or `watch` |
| `title` | string | yes | One short line |
| `body` | string | no | Longer text |
| `links` | string[] | no | URLs |
| `tickers` | string[] | no | Symbols without a mint |
| `mint` | string or null | no | Solana mint, when the alert is about one coin |

Example:

```json
{"ts": 1767225600000, "source": "x", "title": "Narrative: dogs", "body": "Several posts in ten minutes.", "links": ["https://example.invalid/post"], "tickers": ["DOG"], "mint": null}
```

## How RUGSTAT reads it

On a timer (`feed.poll_s`, default 300 seconds) the dashboard tries, in order:

1. `git show origin/feed:feed/alerts.jsonl` in the repo checkout.
2. Nothing else, if that ref is missing.

`GITHUB_TOKEN` in `.env` is optional and is not required for local events. Do not commit the token. The feed works with only the events RUGSTAT writes itself (scores, exits, paper buys).

An outside job appends lines to `feed/alerts.jsonl` on the `feed` branch. RUGSTAT does not scrape pump.fun and does not post to that branch.
