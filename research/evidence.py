"""Immutable research evidence models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceRecord:
    title: str
    url: str
    snippet: str
    rank: int
    retrieved_at: str


@dataclass(frozen=True)
class EvidenceSet:
    query: str
    sources: tuple[SourceRecord, ...]
    provider: str = "ddgs"