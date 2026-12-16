# Research: existing tools and differentiation (bounded, 2026-12-16)

Sources were read as untrusted data; no code was copied.

| Tool | What it does well | Gaps for this problem | License |
|---|---|---|---|
| ccusage | Fast CLI reports of Claude Code usage (daily, monthly, session, 5-hour blocks); deduplicates by message and request id; companion packages for Codex and OpenCode | Token and cost counting only; no tool-level waste analysis, evidence links or critical path | MIT (per npm listing) |
| Claude-Code-Usage-Monitor | Live terminal view of usage against plan windows with burn-rate predictions | Forecasts subscription windows (which TokenLens deliberately does not); no inefficiency analysis | MIT |
| sniffly | Claude Code dashboard with usage stats and error analysis | Dashboard-oriented, Claude Code only | MIT |
| OpenCode `stats` | Built-in token and cost summaries | Totals only; one agent | MIT (OpenCode) |
| Codex `/status` | Session token usage and rate-limit windows | Live view only, no historical analysis | Apache-2.0 (Codex) |
| Claude Code OpenTelemetry | Opt-in metrics and events (token usage, cost, tool results) to a collector | Requires setup before the session; no post-hoc waste detection | Product feature |
| Langfuse, Helicone, LangSmith, OpenLLMetry | Tracing, cost tracking and evaluation for applications that are instrumented or proxied | Need instrumentation or a proxy and usually a server; do not read local agent transcripts | Langfuse: MIT core with separately licensed parts; Helicone, OpenLLMetry: Apache-2.0; LangSmith: proprietary service |

## Differentiation

- Post-hoc, offline analysis of the transcripts agents already write, across three agents.
- Correct accounting per provider with the method and cross-check gaps stated.
- Inefficiency findings tied to trace evidence: duplicate reads with write awareness, repeated
  failures, loops without state change, oversized output, cache expiry, delegation overhead.
- Durations that never sum parallel agent time as wall clock; critical path through delegation.
- Metadata-only by default; hostile trace content is labelled, never acted on.

## Deliberately not built

Dashboards, servers, telemetry, live monitoring, rate-limit or subscription forecasting, model
calls of any kind, automatic collection of all historical sessions.
