"""Search over stored frames: OCR text (pg_trgm), meaning (pgvector) and recency.

    total = w_text * text + w_vector * vector + w_recency * recency

- text: best trigram match between the query and one OCR line of the frame
  (`strict_word_similarity`, both directions, lines of 3+ characters), 0-1. A frame without
  OCR text has text = 0 — OCR covers only some frames on a CPU, so the other two parts must be
  enough to find it.
- vector: cosine between the query's multilingual CLIP text embedding and the frame's CLIP
  image embedding, rescaled from [floor, ceiling] to 0-1 (text-to-image cosines are small).
  0 when the frame has no embedding or the text model is not loaded.
- recency: 0.5 ** (age / half-life); 1 for a frame seen just now.

Only visible frames (active, not expired) of the filters are scored: the newest
`SEARCH_MAX_SCAN` of them, exactly (with 30 minutes of retention at one frame per second there
are at most 1800). Top k by total; when two totals are equal the newer frame wins. Every hit
carries its score parts so the ranking can be explained.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings

MIN_OCR_CHARS = 3


@dataclass(frozen=True, slots=True)
class SearchQuery:
    q: str = ""
    start: datetime | None = None
    end: datetime | None = None
    object_label: str | None = None
    session_id: UUID | None = None
    limit: int = 5


@dataclass(frozen=True, slots=True)
class ScoreParts:
    text: float
    vector: float
    recency: float
    total: float
    cosine: float | None  # raw value before rescaling (None: no embedding)

    def as_dict(self) -> dict[str, float | None]:
        return {
            "text": self.text,
            "vector": self.vector,
            "recency": self.recency,
            "total": self.total,
            "cosine": self.cosine,
        }


@dataclass(frozen=True, slots=True)
class SearchHit:
    frame_id: UUID
    captured_at: datetime
    age_s: float
    score: ScoreParts
    matched_text: str | None


@dataclass(frozen=True, slots=True)
class Weights:
    text: float
    vector: float
    recency: float
    vector_floor: float
    vector_ceiling: float
    half_life_s: float

    @classmethod
    def from_settings(cls, settings: Settings) -> "Weights":
        return cls(
            settings.search_weight_text,
            settings.search_weight_vector,
            settings.search_weight_recency,
            settings.search_vector_floor,
            settings.search_vector_ceiling,
            settings.search_recency_half_life_s,
        )


def rescale_cosine(cosine: float | None, floor: float, ceiling: float) -> float:
    if cosine is None or ceiling <= floor:
        return 0.0
    return min(1.0, max(0.0, (cosine - floor) / (ceiling - floor)))


def recency(age_s: float, half_life_s: float) -> float:
    return 0.5 ** (max(0.0, age_s) / half_life_s)


def combine(
    text_sim: float | None, cosine: float | None, age_s: float, weights: Weights
) -> ScoreParts:
    text_part = round(float(text_sim or 0.0), 4)
    vector_part = round(rescale_cosine(cosine, weights.vector_floor, weights.vector_ceiling), 4)
    recency_part = round(recency(age_s, weights.half_life_s), 4)
    total = weights.text * text_part + weights.vector * vector_part + weights.recency * recency_part
    return ScoreParts(
        text=text_part,
        vector=vector_part,
        recency=recency_part,
        total=round(total, 4),
        cosine=None if cosine is None else round(float(cosine), 4),
    )


def rank(hits: list[SearchHit], limit: int) -> list[SearchHit]:
    """Highest total first; on a tie the newer frame wins (then the id, for a stable order)."""
    ordered = sorted(
        hits, key=lambda h: (-h.score.total, -h.captured_at.timestamp(), str(h.frame_id))
    )
    return ordered[:limit]


# One row per visible frame of the filters: its capture time, the raw cosine (if it has an
# embedding and a query vector was given) and its best-matching OCR line.
_SQL = """
WITH params AS (
    SELECT CAST(CAST(:qvec AS text) AS vector) AS qvec, CAST(:q AS text) AS q,
           CAST(:now AS timestamptz) AS now, CAST(:start AS timestamptz) AS start_,
           CAST(:end_ AS timestamptz) AS end_, CAST(:session_id AS uuid) AS session_id,
           CAST(:label AS text) AS label
)
SELECT f.id, f.captured_at,
       CASE WHEN p.qvec IS NULL OR e.embedding IS NULL THEN NULL
            ELSE 1 - (e.embedding <=> p.qvec) END AS cosine,
       best.text AS matched_text, best.sim AS text_sim
FROM params p
CROSS JOIN LATERAL (
    SELECT fr.id, fr.captured_at FROM frames fr
    WHERE fr.status = 'active' AND fr.expires_at > p.now
      AND (p.start_ IS NULL OR fr.captured_at >= p.start_)
      AND (p.end_ IS NULL OR fr.captured_at <= p.end_)
      AND (p.session_id IS NULL OR fr.session_id = p.session_id)
      AND (p.label IS NULL OR EXISTS (
            SELECT 1 FROM detected_objects d WHERE d.frame_id = fr.id AND d.label = p.label))
    ORDER BY fr.captured_at DESC
    LIMIT :scan
) f
LEFT JOIN frame_embeddings e ON e.frame_id = f.id
LEFT JOIN LATERAL (
    -- the OCR lines and (0.13.0) the YOLO-World labels: "door", "stairs", "paper" find frames
    SELECT t.text,
           greatest(strict_word_similarity(p.q, t.text), strict_word_similarity(t.text, p.q)) AS sim
    FROM (
        SELECT o.text, o.confidence FROM ocr_results o
        WHERE o.frame_id = f.id AND char_length(o.text) >= :min_chars
        UNION ALL
        SELECT d.label, d.confidence FROM detected_objects d
        WHERE d.frame_id = f.id AND d.source = 'world'
    ) t
    WHERE p.q <> ''
    ORDER BY sim DESC, t.confidence DESC
    LIMIT 1
) best ON true
"""


async def search_frames(
    db: AsyncSession,
    query: SearchQuery,
    *,
    query_vector: list[float] | None,
    weights: Weights,
    now: datetime,
    max_scan: int,
) -> list[SearchHit]:
    q = query.q.strip().lower()
    rows = await db.execute(
        text(_SQL),
        {
            "qvec": None if query_vector is None else _vector_literal(query_vector),
            "now": now,
            "start": query.start,
            "end_": query.end,
            "session_id": query.session_id,
            "label": query.object_label,
            "scan": max_scan,
            "q": q,
            "min_chars": MIN_OCR_CHARS,
        },
    )
    hits = []
    for frame_id, captured_at, cosine, matched_text, text_sim in rows:
        age_s = (now - captured_at).total_seconds()
        score = combine(text_sim, cosine, age_s, weights)
        hits.append(
            SearchHit(
                frame_id=frame_id,
                captured_at=captured_at,
                age_s=round(age_s, 1),
                score=score,
                matched_text=matched_text if score.text > 0 else None,
            )
        )
    return rank(hits, query.limit)


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(f"{v:.7f}" for v in vector) + "]"
