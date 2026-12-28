---
title: "Sak Wiki Agent"
category: "concepts"
tags: ["knowledge-base", "agents", "wiki", "documentation"]
date: "2026-12-28"
---

# 📖 Sak Wiki Agent

The `sak-wiki` Claude agent (`.claude/agents/sak-wiki.md`, green, Sonnet) is the maintainer of this knowledge base. It owns source ingestion into `raw/`, synthesis of entity and concept pages, wikilink integrity across `docs/`, and the `index.md` catalog plus `log.md` audit trail, following [[Knowledge Base Schema|SCHEMA]] and the `SakThai-llm-wiki` skill.

Day-to-day work runs through the `sakthai wiki` CLI (`personas/sakthai/cli/wiki.py`): `status` for counts, `lint` for broken links and orphans, `ingest` for new sources, `query` for cited answers, and `sync` to publish `docs/` to the GitHub Wiki. The definition is validated in CI by `scripts/validate_agent_definition.py` alongside `sak-family-agent-developer`.

## Related Resources

- [[LLM Knowledge Base Architecture|llm-wiki-architecture]]
- [[Knowledge Base Schema|SCHEMA]]
- [[Master Knowledge Index|index]]
- [[Knowledge Base Log|log]]
- [[House of Sak Personas|house-of-sak-personas]]
