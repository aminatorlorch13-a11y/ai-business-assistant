from __future__ import annotations

from collections.abc import Iterable
from urllib.parse import urlsplit, urlunsplit

from app.research.errors import ResearchProviderError, ResearchProviderUnavailable
from app.research.provider import ResearchProvider
from app.research.result import ResearchResult


class MultiSourceResearchProvider(ResearchProvider):
    """Combine independent providers while preserving partial results and failures."""

    def __init__(self, providers: Iterable[ResearchProvider]):
        self._providers = tuple(providers)
        if not self._providers or any(
            not isinstance(item, ResearchProvider) for item in self._providers
        ):
            raise TypeError("providers must contain ResearchProvider instances.")

    @staticmethod
    def _canonical_url(value):
        parts = urlsplit(value.strip())
        return urlunsplit((
            parts.scheme.lower(), parts.netloc.lower(),
            parts.path.rstrip("/"), parts.query, ""
        ))

    def research(self, request):
        sources, findings, limitations = [], [], []
        seen_urls, seen_findings, domains = set(), set(), set()
        successful = 0
        duplicate_urls = 0

        for provider in self._providers:
            name = type(provider).__name__
            try:
                result = provider.research(request)
                if not isinstance(result, ResearchResult):
                    raise ResearchProviderError("Provider returned an invalid result.")
                if result.business_id != request.business_id or result.query != request.query:
                    raise ResearchProviderError("Provider result did not match the request.")
                successful += 1
                if not result.sources:
                    limitations.append(f"{name} completed but returned no usable sources.")
                provider_source_urls = {}
                for source in result.sources:
                    key = self._canonical_url(source.url)
                    if key in seen_urls:
                        duplicate_urls += 1
                        retained_url = next(
                            item.url for item in sources
                            if self._canonical_url(item.url) == key
                        )
                    else:
                        seen_urls.add(key)
                        sources.append(source)
                        retained_url = source.url
                        domain = urlsplit(source.url).hostname
                        if domain:
                            domains.add(domain.lower())
                    provider_source_urls[key] = retained_url

                for finding in result.findings:
                    attributed_url = finding.source_url
                    if attributed_url is not None:
                        source_key = self._canonical_url(attributed_url)
                        retained_url = provider_source_urls.get(source_key)
                        if retained_url is None:
                            limitations.append(
                                f"{name} returned a finding whose source was not included; that finding was omitted."
                            )
                            continue
                        if retained_url != attributed_url:
                            from dataclasses import replace as dataclass_replace
                            finding = dataclass_replace(
                                finding,
                                source_url=retained_url,
                            )

                    key = " ".join(finding.statement.casefold().split())
                    if key not in seen_findings:
                        seen_findings.add(key)
                        findings.append(finding)
                limitations.extend(result.limitations)
            except Exception as exc:
                limitations.append(f"{name} was unavailable ({type(exc).__name__}).")

        if successful == 0:
            raise ResearchProviderUnavailable(
                "All configured public research providers failed."
            )

        limitations.extend((
            f"{successful} of {len(self._providers)} configured providers returned a valid response.",
            f"Results covered {len(domains)} distinct publisher domains.",
            "Provider overlap and multiple publications do not by themselves prove a claim is correct.",
        ))
        if duplicate_urls:
            limitations.append(
                f"{duplicate_urls} duplicate URL occurrence(s) appeared across providers; shared indexing is not independent confirmation."
            )

        return ResearchResult(
            business_id=request.business_id,
            query=request.query,
            summary=(
                f"Multi-source research completed: {successful}/{len(self._providers)} "
                f"providers responded, {len(sources)} distinct sources and "
                f"{len(findings)} distinct excerpts were collected."
            ),
            findings=tuple(findings),
            sources=tuple(sources),
            limitations=tuple(dict.fromkeys(limitations)),
        )
