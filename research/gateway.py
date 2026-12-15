"""Controlled gateway for Lita's external research access."""

from __future__ import annotations

import ipaddress
import json
import socket
from datetime import datetime, timezone
from typing import Any
from urllib.parse import parse_qsl, unquote, urlsplit

from ddgs import DDGS
from ddgs.exceptions import DDGSException, TimeoutException

from research.evidence import EvidenceSet, SourceRecord
from security.approval import request_approval


MAX_QUERY_LENGTH = 500
MAX_RESULTS = 5
MAX_SNIPPET_LENGTH = 1000
MAX_TOTAL_SNIPPETS = 5000
REQUEST_TIMEOUT_SECONDS = 10
_REDIRECT_QUERY_KEYS = frozenset(
    {"destination", "next", "redirect", "redirect_url", "target", "url"}
)


class ResearchGateway:
    """Single controlled boundary for Lita's web-search access."""

    provider = "ddgs"

    def search(
        self,
        query: str,
        max_results: int = 5,
    ) -> EvidenceSet:
        query = self._validate_query(query)
        max_results = self._clamp_results(max_results)
        self._require_approval(query, max_results)

        retrieved_at = datetime.now(timezone.utc).isoformat()

        try:
            results = DDGS(timeout=REQUEST_TIMEOUT_SECONDS).text(
                query,
                max_results=max_results,
            )

            sources: list[SourceRecord] = []
            total_size = 0

            for index, result in enumerate(results or (), start=1):
                title = self._clean_text(
                    result.get("title", ""),
                    300,
                )
                url = self._clean_text(
                    result.get("href", ""),
                    2000,
                )
                if not self._is_safe_evidence_url(url):
                    continue

                snippet = self._clean_text(
                    result.get("body", ""),
                    MAX_SNIPPET_LENGTH,
                )

                remaining = MAX_TOTAL_SNIPPETS - total_size

                if remaining <= 0:
                    break

                snippet = snippet[:remaining]
                total_size += len(snippet)

                sources.append(
                    SourceRecord(
                        title=title or "Untitled",
                        url=url,
                        snippet=snippet,
                        rank=index,
                        retrieved_at=retrieved_at,
                    )
                )

            return EvidenceSet(
                query=query,
                sources=tuple(sources),
                provider=self.provider,
            )

        except TimeoutException as error:
            raise ResearchGatewayError(
                "Research provider timed out."
            ) from error
        except (DDGSException, OSError) as error:
            raise ResearchGatewayError(
                "Research provider failed."
            ) from error

    def _require_approval(
        self,
        query: str,
        max_results: int,
    ) -> None:
        details = json.dumps(
            {
                "provider": self.provider,
                "query": query,
                "max_results": max_results,
                "data_sent_externally": query,
            },
            ensure_ascii=False,
            indent=2,
        )

        if not request_approval("External research", "", details):
            raise ResearchGatewayError(
                "External research was not approved."
            )

    @classmethod
    def _is_safe_evidence_url(
        cls,
        url: str,
        redirect_depth: int = 0,
    ) -> bool:
        try:
            parsed = urlsplit(url)
        except ValueError:
            return False

        if parsed.scheme.casefold() not in {"http", "https"}:
            return False

        if parsed.username is not None or parsed.password is not None:
            return False

        hostname = parsed.hostname
        if not hostname:
            return False

        host = hostname.casefold().rstrip(".")
        if (
            host == "localhost"
            or host.endswith(".localhost")
            or host.endswith(".local")
            or "." not in host and not cls._is_ip_address(host)
        ):
            return False

        if not cls._host_resolves_to_global_address(host):
            return False

        if redirect_depth:
            return True

        for key, value in parse_qsl(parsed.query, keep_blank_values=True):
            if key.casefold() not in _REDIRECT_QUERY_KEYS:
                continue

            target = unquote(value).strip()
            if target.startswith("//"):
                target = f"{parsed.scheme}:{target}"

            if target.casefold().startswith(("http://", "https://")):
                if not cls._is_safe_evidence_url(target, redirect_depth=1):
                    return False

        return True

    @staticmethod
    def _is_ip_address(host: str) -> bool:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            return False
        return True

    @staticmethod
    def _host_resolves_to_global_address(host: str) -> bool:
        try:
            return ipaddress.ip_address(host).is_global
        except ValueError:
            pass

        try:
            addresses = socket.getaddrinfo(
                host,
                None,
                type=socket.SOCK_STREAM,
            )
        except socket.gaierror:
            return False

        if not addresses:
            return False

        for _, _, _, _, sockaddr in addresses:
            try:
                address = ipaddress.ip_address(sockaddr[0])
            except ValueError:
                return False

            if not address.is_global:
                return False

        return True

    @staticmethod
    def _validate_query(query: str) -> str:
        if not isinstance(query, str):
            raise ResearchGatewayError(
                "Search query must be a string."
            )

        cleaned = query.strip()

        if not cleaned:
            raise ResearchGatewayError(
                "Search query cannot be empty."
            )

        if len(cleaned) > MAX_QUERY_LENGTH:
            raise ResearchGatewayError(
                "Search query exceeds the maximum allowed length."
            )

        return cleaned

    @staticmethod
    def _clamp_results(value: int) -> int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ResearchGatewayError(
                "max_results must be an integer."
            )

        return max(1, min(value, MAX_RESULTS))

    @staticmethod
    def _clean_text(value: Any, limit: int) -> str:
        if value is None:
            return ""

        return str(value).strip()[:limit]


class ResearchGatewayError(RuntimeError):
    """Controlled failure raised by the research gateway."""
