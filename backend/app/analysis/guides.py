"""Link the problems found in the logs to the guides of the knowledge base."""

from app.analysis.models import GuideRef, LogAnalysis
from app.analysis.signatures import SIGNATURES
from app.core.exceptions import EmbeddingError, VectorStoreError
from app.rag.service import KnowledgeService

DEFAULT_MAX_SIGNATURES = 3
DEFAULT_TOP_K = 4
MAX_GUIDES = 2
DEFAULT_MIN_SCORE = 0.25


def attach_guides(
    analysis: LogAnalysis,
    service: KnowledgeService,
    max_signatures: int = DEFAULT_MAX_SIGNATURES,
    top_k: int = DEFAULT_TOP_K,
    min_score: float = DEFAULT_MIN_SCORE,
) -> LogAnalysis:
    """Add the best matching guide sections to the most severe problems (one guide once per problem).

    If the knowledge base is not available the analysis is returned without guides and says so in
    warnings: a missing knowledge base never breaks the log analysis.
    """
    rules = {rule.id: rule for rule in SIGNATURES}
    warnings = list(analysis.warnings)
    updated = []
    failed = False
    for index, match in enumerate(analysis.signatures):
        rule = rules.get(match.id)
        if failed or index >= max_signatures or rule is None:
            updated.append(match)
            continue
        try:
            result = service.search(rule.query, top_k=top_k, category=rule.category, min_score=min_score)
        except (EmbeddingError, VectorStoreError):
            warnings.append("guides: the knowledge base is not available")
            failed = True
            updated.append(match)
            continue
        guides: list[GuideRef] = []
        seen: set[str] = set()
        for hit in result.hits:
            if len(guides) >= MAX_GUIDES:
                break
            if hit.source in seen:
                continue
            seen.add(hit.source)
            guides.append(GuideRef(source=hit.source, title=hit.title, heading=hit.heading, score=round(hit.score, 3)))
        updated.append(match.model_copy(update={"guides": guides}))
    return analysis.model_copy(update={"signatures": updated, "warnings": warnings})