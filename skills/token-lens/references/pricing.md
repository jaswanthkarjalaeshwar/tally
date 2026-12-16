# Pricing

Bundled tables: `assets/pricing/anthropic.json` and `assets/pricing/openai.json`, verified on
2026-12-16 against the official pricing pages listed in each table's `sources`.

## Table format

```json
{
  "schema": "token-lens.pricing", "schema_version": "1.0.0", "provider": "anthropic",
  "currency": "USD", "unit": "per_million_tokens", "retrieved_at": "YYYY-MM-DD",
  "default_cache_write": "cache_write_5m",
  "sources": [{"url": "https://...", "retrieved_at": "YYYY-MM-DD"}],
  "per_request": {"web_search": 0.01},
  "models": [{
    "model": "claude-opus-5-5", "aliases": [], "effective_from": null,
    "prices": {"input": 4, "output": 20, "cache_read": 0.2, "cache_write_5m": 5, "cache_write_1h": 8},
    "fast": {"input": 8, "output": 40},
    "long_context": {"threshold_prompt_tokens": 100000, "prices": {"input": 0.5}},
    "inference_geo_multipliers": {"us": 1.1}
  }]
}
```

Dimensions: `input`, `output`, `cache_read`, `cache_write_5m`, `cache_write_1h`,
`cache_write_30m`, `cache_write_12h`. A `null` price stays unknown; a record that needs it is left
unpriced. Validate a table with `pricing validate FILE`; pass it with `--pricing FILE`
(repeatable; replaces the bundled tables).

## Matching

Model ids are lowercased; provider prefixes (`anthropic.`, `us.anthropic.`, `openai/`, ...),
`[1m]` and date or version suffixes are removed; then the id must equal a `model` or an `alias`.
No prefix guessing: an unlisted model stays unpriced.

## Modifiers

- Fast mode (`usage.speed == "fast"`): every dimension is scaled by the fast/standard ratio of the
  model. Without fast prices the record is priced at standard rates and the estimate is marked a
  lower bound.
- `inference_geo` multipliers (Anthropic `us`: 1.1x on Claude 4.6 and later).
- Long context: when a single request's prompt total exceeds `threshold_prompt_tokens`, the long
  prices apply to the whole request (Claude Haiku 5.5 above 100,000; OpenAI above 272,000). Usage
  that may combine several requests (Codex cumulative increments) is priced at standard rates and
  the long-context price is reported as `total_usd_high`.
- Records with unknown input, output or cache-read counts make the estimate incomplete
  (`records_with_unknown_counts`); unknown input or output also makes it a lower bound.
- Cache writes without a TTL breakdown use `default_cache_write` (assumption, listed).
- Codex traces do not record the OpenAI service tier; Standard rates are used.

## Staleness

Entries with `effective_from: null` are treated as verified on `retrieved_at` and covering 90
days on either side. A record more than 90 days after `retrieved_at` raises `pricing_stale`; more
than 90 days before (or before `effective_from`) raises `pricing_not_covering_session`.

## What the estimate is not

It is an API-equivalent list-price estimate. Subscriptions, free tiers, negotiated discounts,
Batch, Bedrock or Vertex pricing and provider routing are not modelled. Recorded cost written by
the agent is reported separately.
