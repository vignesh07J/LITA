"""Web-search tool backed by Lita's controlled research gateway."""

from __future__ import annotations

import json

from research.gateway import ResearchGateway, ResearchGatewayError


_gateway = ResearchGateway()


def web_search(
    query: str,
    max_results: int = 5,
) -> str:
    """Search the web through the controlled research gateway."""

    try:
        evidence = _gateway.search(
            query=query,
            max_results=max_results,
        )

        return json.dumps(
            {
                "type": "web_search_results",
                "trust": "untrusted_external_evidence",
                "query": evidence.query,
                "provider": evidence.provider,
                "sources": [
                    {
                        "rank": source.rank,
                        "title": source.title,
                        "url": source.url,
                        "snippet": source.snippet,
                        "retrieved_at": source.retrieved_at,
                    }
                    for source in evidence.sources
                ],
            },
            ensure_ascii=False,
        )

    except ResearchGatewayError as error:
        return f"Web search error: {error}"