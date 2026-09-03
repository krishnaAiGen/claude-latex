# Benchmarking Sagitra: What Happens When You Measure a Multi-Agent Reviewer Properly

Peer review is the bottleneck of modern science, and LLM-generated reviews are the most promising tool we have for easing it. But "promising" only counts if you can measure it — and measuring review quality turns out to be harder than generating reviews in the first place. We recently ran Sagittra, our multi-agent peer-review system, through a controlled benchmark against the field-standard single-agent reviewer on 50 ICLR 2026 submissions. Sagittra surfaced far more of what human reviewers actually said, and — the number every author cares about most — its predicted paper score landed within **0.90 points of the real reviewers' average rating** on ICLR's 10-point scale, a 20% lower error than the single-agent baseline's 1.13. Here's what we found — about Sagittra, and about the measurement itself.

## The setup

Sagittra doesn't ask one model to "review this paper." It runs four specialist agents — each responsible for a single dimension of the review (methodology, novelty, clarity, experiments) — supported by retrieved literature, then deduplicates and synthesizes their findings into one review. We benchmarked it head-to-head against the published single-agent prompt of [Liang et al. (2024)](https://arxiv.org/abs/2310.01783), the de-facto standard in this space, with both systems built on the *same underlying model*, on the same papers. Whatever differences show up are differences in architecture, not model horsepower.

Every review was then scored with the field's standard instrument: an extractor model decomposes each review into atomic points, and a matcher aligns them with the points raised by the human ICLR reviewers of the same paper.

## The number authors actually want: your predicted score

Before any talk of extraction points and F1, there is the question every submitting author asks first: *"What score is this paper going to get?"* Alongside its written review, Sagittra predicts the rating your paper would receive at the target venue. On the 50 benchmark papers, Sagittra's predicted rating differed from the real ICLR reviewers' average rating by **0.90 points on the 10-point scale (mean absolute error)**, against **1.13 for the single-agent baseline** — a 20% lower error. Sagittra also led on every other measure of score quality we recorded: its ratings correlate more strongly with the human ratings (Spearman ρ = +0.38 vs +0.27), and its accept/reject calls score higher balanced accuracy against the real conference decisions (0.65 vs 0.48).

| Predicting the real reviewer scores | Sagittra (multi-agent) | Single-agent baseline |
|---|---:|---:|
| Mean absolute error vs. average human rating (10-pt scale) | **0.90** | 1.13 |
| Rank correlation with human ratings (Spearman ρ) | **+0.38** | +0.27 |
| Balanced accuracy vs. real accept/reject decision | **0.65** | 0.48 |

In practice that means the score Sagittra shows you before submission sits within about one rating point of what the venue's reviewers will say — so you know where you stand while there is still time to fix it.

## Finding 1: Sagittra surfaces substantially more of the review

The clearest result is coverage. Per paper, Sagittra's reviews yielded **10.9 distinct review points on average, versus 6.7 for the single-agent baseline — roughly 63% more**. Across the benchmark, that added up to 479 consensus-verified review points from Sagittra against 284 from the single agent.

| Coverage | Sagittra (multi-agent) | Single-agent baseline |
|---|---:|---:|
| Review points per paper (mean) | **10.9** | 6.7 |
| Consensus-verified points, total | **479** | 284 |
| Points surviving full 3/3 extraction support | **87%** | 84% |

These aren't padding. They're the micro-points that make a review actionable: the specific missing baseline, the unstated assumption in Section 3, the reproducibility gap in the experimental setup. A single agent writing one long pass tends to produce a handful of broad observations; four specialists each digging into their own dimension produce the granular, itemized feedback that authors can actually respond to line by line. This matches what our users tell us qualitatively — the extra micro-points are where most of the value lives.

## Finding 2: Sagittra's reviews are dramatically more consistent — and we can prove it

Here the benchmark produced something unexpected. Our evaluation harness runs the extraction stage **three independent times on every review** before aggregating (more on why below). Those repeated runs double as a stability test: how consistently can a review be decomposed into its constituent points?

The answer depends enormously on who wrote the review. On Sagittra's reviews, the extractor achieved a test–retest reliability (ICC) of **0.72** — solidly repeatable. On the single-agent baseline's reviews, the same extractor, same prompt, same temperature, scored **0.29**, and its point counts swung by 42% of their own mean between runs on identical text. Overall, extraction was **2.15× more stable on Sagittra's reviews**, a difference that holds up under statistical testing (p < 0.001) and is *not* explained by review length.

| Extraction stability (same review, extracted 3×) | Sagittra (multi-agent) | Single-agent baseline |
|---|---:|---:|
| Run-to-run swing in point count (share of mean) | **20%** | 42% |
| Test–retest reliability, single run (ICC) | **0.72** | 0.29 |
| Test–retest reliability, three-run consensus (ICC) | **0.88** | 0.55 |
| Runs needed to reach the conventional 0.8 reliability bar | **1.6** | 9.9 |

For context, 0.8 is the standard bar for an adequate *human* measurement instrument in classical test theory ([Shrout & Fleiss, 1979](https://doi.org/10.1037/0033-2909.86.2.420)). Sagittra's reviews get there in under two extraction runs; the single agent's prose needs about ten.

Why does this matter beyond the benchmark? Because extraction stability is a proxy for structure. A review decomposes consistently when its points are crisp, atomic, and clearly delineated — when a reader (human or machine) can tell exactly what is being claimed. Sagittra's synthesize-from-specialists architecture produces reviews with exactly that property. The single agent's free-flowing prose is ambiguous enough that even a frozen, temperature-zero model can't agree with itself about what it says.

## Finding 3: When the metric is noisy, be suspicious of who it favors

We'll be transparent: on the raw overlap-F1 aggregate, the single-agent baseline scored higher. But the same benchmark shows why that number deserves scrutiny rather than a headline.

Because we archived every repeated extraction, we could ask what a standard *single-pass* evaluation would have published. The answer: on single-agent reviews, the per-paper F1 moved by **0.21 on average between extraction runs of the same unchanged text** — roughly twice the size of the between-system gap being measured. On 55% of papers, *which system scored higher depended on which extraction run you happened to get*. And critically, the single agent's advantage was concentrated in precision — the metric most directly exposed to extraction count — measured on exactly the arm where the instrument is least reliable. When a metric's error is that large and that lopsided, "who won on F1" is a much weaker claim than it looks.

| How noisy is a single-pass F1? | Sagittra (multi-agent) | Single-agent baseline |
|---|---:|---:|
| Per-paper F1 swing between runs, same review (mean) | **0.14** | 0.21 |
| Worst-case per-paper F1 swing | **0.30** | 0.58 |
| Papers where F1 moves by more than 0.20 | **18%** | 51% |

And in the head-to-head comparison, on **55% of papers** which system "won" flipped depending on which extraction run the evaluation happened to use.

This is also worth saying about overlap metrics generally: matching human reviewer points measures *agreement with humans*, not review quality. The micro-points Sagittra raises that no human reviewer happened to mention count *against* it in F1 — even when they're correct and useful.

## What this changed about how we evaluate

The three-run consensus protocol in our harness — extract three times, keep points supported by at least two runs — wasn't decoration. On Sagittra's well-structured reviews, it lifts measurement reliability to **0.88**, comfortably above the conventional 0.8 bar used for human instruments. Our position, which the accompanying paper argues in full: any LLM-based evaluation should report its own test–retest reliability, and should aggregate by consensus rather than trusting a single pass. Repeating the measurement is nearly free; publishing scores without it is measuring with a bent ruler.

## The takeaway

Benchmarked head-to-head on 50 ICLR submissions with the same base model, Sagittra's multi-agent architecture delivered **~63% more distinct, actionable review points per paper**, produced reviews **twice as stable to measure**, and its harness surfaced a measurement problem the entire field had been silently inheriting. The single number that favored the baseline turned out to be the number the instrument measures worst.

If you want reviews that give authors more to work with — and evaluations you can actually trust — that's the case for multi-agent.

*The full analysis is in our papers below — all three are under review at NeurIPS AI4Science 2026.*

## References

- Yadav, K., Chui, K. T., & Gupta, B. B. (2026). [Verifying the Verifier: Agreement with Human Reviewers Does Not Measure the Validity of LLM-Generated Reviews](https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers/Verifying+the+Verifier.pdf). Under review at *NeurIPS AI4Science 2026*. — The head-to-head benchmark behind the coverage and score-prediction results reported here.
- Yadav, K., Chui, K. T., & Gupta, B. B. (2026). [Severity Is Signal, Confidence Is Noise: Auditing the Verbalized Self-Assessments of an LLM Reviewer](https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers/Severity+Is+Signal%2C+Confidence+Is+Noise.pdf). Under review at *NeurIPS AI4Science 2026*. — An audit of the reviewer's severity and confidence self-labels against blind external judges.
- Yadav, K., Chui, K. T., & Gupta, B. B. (2026). [Measure the Instrument First: The Standard Evaluation of LLM-Generated Reviews Fails Test–Retest Reliability](https://claude--latex.s3.us-east-1.amazonaws.com/Portfolio/papers/Measure+the+Instrument+First.pdf). Under review at *NeurIPS AI4Science 2026*. — The test–retest reliability analysis and three-run consensus protocol described in this post.
- Liang, W., Zhang, Y., Cao, H., et al. (2024). [Can large language models provide useful feedback on research papers? A large-scale empirical analysis](https://arxiv.org/abs/2310.01783). *NEJM AI*, 1(8). — The single-agent reviewer prompt and the extract-and-match evaluation protocol used as our baseline.
- Shrout, P. E., & Fleiss, J. L. (1979). [Intraclass correlations: Uses in assessing rater reliability](https://doi.org/10.1037/0033-2909.86.2.420). *Psychological Bulletin*, 86(2), 420–428. — The test–retest reliability (ICC) framework behind our stability numbers.
- Spearman, C. (1910). [Correlation calculated from faulty data](https://doi.org/10.1111/j.2044-8295.1910.tb00206.x). *British Journal of Psychology*, 3(3), 271–295. — The Spearman–Brown projection behind "runs needed for reliability."
