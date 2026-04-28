from pydantic import BaseModel, Field


class AtomicFinding(BaseModel):
    id: str                              # "F1", "F2", ...
    agent: str                           # "novelty"|"soundness"|"rigor"|"clarity"
    severity: str                        # "critical"|"major"|"minor"|"nit"
    title: str
    section: str
    line: int | None = None
    body: str
    fix: str
    relatedBenchmarks: list[str] = Field(default_factory=list)
    confidence: float
    auto_fix_possible: bool = False
    fix_category: str | None = None      # "paraphrase"|"equation"|"citation"|"section_expand"|"formatting"
    fixability: str = "moderate"         # "easy"|"moderate"|"hard"


class AtomicStrength(BaseModel):
    agent: str = ""                      # "novelty"|"soundness"|"rigor"|"clarity"
    significance: str                    # "groundbreaking"|"major"|"minor"
    title: str
    body: str
    relatedBenchmarks: list[str] = Field(default_factory=list)


class DimensionScore(BaseModel):
    score: float
    of: float = 5.0
    label: str


class MetaRecommendation(BaseModel):
    verdict: str
    confidence: float
    overall: float
    summary: str
    strengths: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    actionPlan: list[dict] = Field(default_factory=list)  # [{label, items: [finding_id]}]
    acceptance_criteria: list[str] = Field(default_factory=list)  # 2-7 actionable items to get accepted


class BenchmarkPaper(BaseModel):
    id: str                              # "B1", "B2", ...
    title: str
    authors: str
    venue: str
    year: int
    citations: int
    similarity: float
    tags: list[str] = Field(default_factory=list)
    abstract: str = ""                   # Full abstract (from Semantic Scholar) or snippet (from Google Scholar)
    link: str = ""                       # URL to the paper (Semantic Scholar, DOI, or Google Scholar link)
    context_type: str = "paper_global"    # "paper_local" | "paper_global" | "paper_methodology" | "not_paper_local"


class ReviewResult(BaseModel):
    review_id: str
    status: str
    progress_pct: int
    findings: list[AtomicFinding] = Field(default_factory=list)
    strengths: list[AtomicStrength] = Field(default_factory=list)
    dimension_scores: dict[str, DimensionScore] = Field(default_factory=dict)
    meta: MetaRecommendation | None = None
    benchmarks: list[BenchmarkPaper] = Field(default_factory=list)
