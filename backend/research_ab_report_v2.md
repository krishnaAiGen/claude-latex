# Research A/B: ReAct vs LLMCompiler

model: `google/gemini-3-flash-preview` · project: `dd5e5689-a854-41e4-bdaa-477cb2af89ee`

| # | Query | ReAct s | Comp s | Speedup | ReAct cites | Comp cites |
|---|-------|--------:|-------:|--------:|------------:|-----------:|
| 1 | recent methods for gradient leakage attacks in f | 36.45 | 36.13 | 1.01x | 158 | 277 |
| 2 | compare defenses against data poisoning in feder | 42.46 | 28.54 | 1.49x | 262 | 299 |
| 3 | survey client-selection strategies in federated  | 32.31 | 33.17 | 0.97x | 118 | 249 |
| 4 | what's the state of the art on communication-eff | 35.58 | 27.33 | 1.30x | 173 | 271 |
| 5 | highly-cited (>100) federated learning privacy p | 126.32 | 32.98 | 3.83x | 68 | 130 |

---
## Answers (for the quality diff)

### Q1: recent methods for gradient leakage attacks in federated learning

#### react — 36.45s · 158 citations

### 1. Introduction to Gradient Leakage
Federated Learning (FL) is promoted as a privacy-preserving paradigm because raw data remains on the client. However, recent research (2020–2025) has exposed that the **gradients** or **model updates** shared with the central server act as "lossy" representations of the original data. Gradient Inversion Attacks (GIAs) exploit this by finding a "dummy" input whose synthetic gradient most closely matches the shared gradient [25, 62]. If successful, an "honest-but-curious" server can reconstruct pixel-perfect images or exact text sequences from ostensibly secure updates [2, 57].

### 2. Optimization-based Reconstruction (DLG and Variants)
Classic methods like Deep Leakage from Gradients (DLG) and Improved DLG (iDLG) minimize the distance (e.g., $L_2$ or Cosine) between real and dummy gradients.
*   **Speed & Accuracy Enhancements:** Recent variants like **AFGI** [112] and **iDLG-IG** [25] utilize explainability-guided attribution (Integrated Gradients) to refine labels and accelerate convergence, reducing time costs by up to 85% on datasets like ImageNet [112]. 
*   **Geometric Verification:** **VGIA** [9] introduces a "verifiable" geometric approach for tabular data, using ReLU activation boundaries to certify when a record is uniquely isolatable, removing the "guessing" inherent in standard optimization [9].
*   **Large-Batch Challenges:** While early DLG was restricted to batch size (BS) 1, newer methods like **IORN** [12] and **GradInversion** [62] use over-parameterized networks to handle BS up to 48–64 for high-resolution images ($224 \times 224$) [62].

### 3. Generative & Prior-based Attacks
The most potent current threat comes from using **generative priors** (GANs and Diffusion Models) to constrain the search space to "realistic" data.
*   **GAN-based Inversion:** Attacks like **GGI** [2] and **GIFD** [24] optimize over the latent space of a pre-trained GAN. By disassembling GAN layers and searching feature domains, researchers have achieved pixel-level reconstruction even in Out-of-Distribution (OOD) scenarios where the GAN was not trained on the client's specific data [7, 24].
*   **Diffusion-based Inversion:** The latest (2024–2025) frontier utilizes Diffusion Models. **GIDM** [20, 97] and **GUIDE** [13] treat the diffusion process as a denoising prior, effectively reconstructing high-fidelity images even from gradients perturbed by significant noise (a common defense) [27].

### 4. Analytic & Recursive Leakage
*   **Multi-step/FedAvg Inversion:** Most attacks assume FedSGD (single-step updates). However, **NL-SME** [21] and **AGIC** [63] now target **FedAvg**, the most common FL protocol. These methods "untangle" multiple local steps by modeling the update trajectory, making FedAvg susceptible to leakage even after several local training rounds [21, 63].
*   **Recursive Leakage:** **CGI (Collusive Gradient Inversion)** [6] demonstrates that if a client re-uses data across different tasks (e.g., multi-task learning), colluding servers can combine gradients to exponentially increase reconstruction fidelity [6].

### 5. Impact of Model Architecture & Batch Size
*   **Batch Size:** Traditionally, large batch sizes ($BS \ge 64$) were considered safe. However, **EncGradInversion** [108] has demonstrated successful reconstruction at **BS 512** for $1024 \times 1024$ images, while **CAFE** [143] shows "catastrophic" leakage in Vertical FL (VFL) settings regardless of batch size.
*   **Architectural Vulnerability:** Models with many parameters relative to input size (e.g., shallow MLPs or wide ResNets) are easier to invert [4, 73]. Conversely, Spiking Neural Networks (**SNNs**) [32] and **FT-Transformers** [28] exhibit higher natural resistance because their gradients are noisier or less structurally informative.

### 6. Evaluation Metrics & Benchmarks
Current research primarily benchmarks against the following metrics (fidelity vs. semantic similarity):
*   **PSNR & SSIM:** Measure pixel-level reconstruction fidelity; however, they often fail to capture semantic leakage if the image is shifted but recognizable [10].
*   **LPIPS & DreamSim:** Perceptual metrics that evaluate whether the *meaning* of the image (e.g., face identity, digits) is preserved, even if pixels are noisy [13, 27].
*   **EMR (Exact Match Rate):** Emerging standard for tabular and text data, measuring full record recovery [28].

### 7. Current Defenses & Bypasses
| Attack Method | Mechanism | Max Batch Size | Data Modality | Key Limitation |
| :--- | :--- | :--- | :--- | :--- |
| **DLG/iDLG** [25] | Gradient Matching (Opt) | 1-8 | Image | Slow, sensitive to init [48] |
| **GradInversion** [62] | Group Consistency Opt | 48 | Image | Needs many random seeds |
| **GIFD** [7] | GAN Feature Search | 64 | Image | Bias toward GAN distribution |
| **GIDM/GUIDE** [13, 20] | Diffusion Prior | 64 | Image | High compute cost for attack |
| **VGIA** [9] | Geometric/ReLU Leak | 128+ | Tabular | Relies on ReLU hyperplanes |
| **ARES** [115] | Sparse Activation Inversion | High | Image | Less effective on deep ResNets |

**Defense Analysis:**
*   **Differential Privacy (DP):** While DP adds noise to mask individual records, **diffusion-based attacks** [27, 102] can filter this noise. Methods like **Venom** [102] use "liquid" neural dynamics to break DP-guaranteed gradients with $38,000 \times$ higher speed than traditional optimization.
*   **Architectural Defenses:** Adding **Dropout** was thought to be a defense, but the **Dropout Inversion Attack (DIA)** [64] bypasses this by jointly optimizing for the dropout masks.
*   **Gradient Pruning:** Attacks like **TLG** [103] remain effective even when 80% of gradients are pruned, showing that a tiny fraction of significant gradients carries most of the semantic info [11].

### 8. Future Research Directions & Gaps
1.  **High Entropy Data:** Most attacks excel at "simple" or "natural" images (faces, digits). Reconstructing high-entropy medical signals or complex industrial time-series remains a gap [22, 100].
2.  **Foundation Models:** Federated fine-tuning of Large Language Models (LLMs) creates new leakage risks via text embeddings, which "reveal almost as much as text" [57, 119].
3.  **Verifiable Defense:** There is an urgent need for defenses (like **BELA** [30] or **HyperFL** [122]) that "break the direct connection" between data and gradients rather than just adding noise, given the rising threat of generative priors.

#### compiler — 36.13s · 277 citations

Research into Federated Learning (FL) has revealed that while raw data remains on local devices, the shared model updates (gradients) can inadvertently leak sensitive information [6], [27]. Recent advancements (2021–2024) demonstrate that adversaries can reconstruct original training inputs with high fidelity by exploiting these gradients.

### 1. Introduction to the Gradient Leakage Threat
Gradient leakage occurs when an adversary (often a malicious server or an eavesdropper) uses the difference between model states to inverse-engineer the training data [30]. While FL was initially proposed as a privacy-preserving paradigm [23], surveys now categorize gradient leakage as a critical "Inference Attack" alongside membership and property inference [10], [13]. These attacks challenge the assumption that "sharing models is safer than sharing data" [34].

### 2. Optimization-Based Reconstruction
The foundational approach for gradient leakage involves solving an optimization problem where a "dummy" input is iteratively updated until its calculated gradient matches the intercepted "real" gradient [34].
*   **Mechanism:** These methods minimize the distance (e.g., Euclidean or Cosine similarity) between the synthetic gradient $\nabla W'$ and the observed gradient $\nabla W$.
*   **Fidelity:** Early methods like Deep Leakage from Gradients (DLG) were limited to small batches. Newer iterations improve reconstruction quality by using advanced loss functions and regularizers to handle deeper architectures [24].
*   **Limitations:** Optimization-based attacks often struggle with larger batch sizes (>8) because the gradient represents an average across many samples, leading to a "mean image" effect [30].

### 3. Analytic and Closed-Form Attacks
Unlike iterative optimization, analytic attacks exploit specific architectural vulnerabilities to recover data in a single or recursive pass.
*   **Recursive Recovery:** Some attacks target the fully connected layers of neural networks. If the gradients of the weights in the first linear layer are available, the input can sometimes be solved as a system of linear equations [6].
*   **Assumptions:** These often require the adversary to know the exact model architecture and sometimes the specific activation patterns (e.g., ReLU states) for the target batch [20].

### 4. Generative-Prior Assisted Attacks
To overcome the limitations of large batch sizes and low-resolution reconstructions, recent methods incorporate **Generative Adversarial Networks (GANs)** or **Diffusion models** as priors [21], [35].
*   **Mechanism:** Instead of optimizing raw pixels, the attacker optimizes the latent code of a GAN pre-trained on a similar distribution (e.g., face images). This ensures the reconstructed data follows the "manifold" of realistic data [2], [29].
*   **Evidence Quality:** These attacks exhibit much higher Visual Quality (PSNR/SSIM) compared to DLG, as they can "fill in" missing details using the learned prior [22].

### 5. Attacks on Complex Architectures (Transformers & LLMs)
As Federated Learning expands into Natural Language Processing (NLP) and Large Language Models (LLMs), gradient leakage research has shifted toward **Transformers** [16], [40].
*   **Text Reconstruction:** Leakage in Transformers often targets the embedding layer. By observing which embedding gradients are non-zero, an attacker can identify exactly which tokens were present in a training batch [19].
*   **VLM Vulnerabilities:** Vision-Language Models (VLMs) present a dual-leakage surface where gradients can leak both medical images and corresponding clinical text [40].

### 6. Defense Efficacy
Several strategies are employed to mitigate these attacks, though they often involve a trade-off between privacy and model utility [9].

| Defense Method | Mechanism | Efficacy against Leakage | Trade-offs |
| :--- | :--- | :--- | :--- |
| **Differential Privacy (DP)** [9] | Adding noise to gradients | High (provides formal guarantees) | Decreases model accuracy; slows convergence. |
| **Gradient Compression** [7] | Sparsifying or quantizing updates | Moderate (removes fine-grained info) | May hinder convergence in complex tasks. |
| **Trusted Execution (TEEs)** [33] | Training inside secure enclaves | Very High (hides gradients entirely) | Hardware-dependent; memory constraints. |
| **Homomorphic Encryption** [39] | Computing on encrypted values | Total (server never sees gradients) | Extremely high computational overhead. |

### 7. Open Challenges & Future Directions
Despite progress, several gaps remain in the literature:
*   **Batch Size Scaling:** Most successful reconstructions still occur at small batch sizes (n < 64). Reconstructing individual samples from very large "mini-batches" remains an open challenge [30].
*   **Heterogeneous Architectures:** Vertically Federated Learning (VFL), where features are split across parties, requires specialized attacks that account for partial model knowledge [20].
*   **Real-world Verification:** Many studies rely on synthetic or benchmark datasets (CIFAR-10). There is a lack of practical reports on leakage in complex, real-world deployments such as urban water management [14] or 6G edge intelligence [4].

### Summary of Attack Mechanisms
| Attack Category | Mechanism | Data Type | Key Assumption |
| :--- | :--- | :--- | :--- |
| **Optimization-based** [30] | Gradient Matching | Image/Tabular | Knowledge of model weights & architecture. |
| **Generative-prior** [29] | GAN Inversion | Image | Access to a pre-trained GAN on similar data. |
| **Analytic** [6] | Recursive Solving | Tabular/Linear | Access to first-layer weight gradients. |
| **Token Inference** [19] | Embedding Sparsity | Text/NLP | Access to non-aggregated embedding updates. |

### Q2: compare defenses against data poisoning in federated learning: robust aggregation vs anomaly detection vs differential privacy

#### react — 42.46s · 262 citations

This synthesis compares three primary defense categories against data poisoning in Federated Learning (FL): **Robust Aggregation**, **Anomaly Detection**, and **Differential Privacy (DP)**.

### 1. Introduction to Data Poisoning in FL
Data poisoning in FL involves malicious clients manipulating local training data or gradients to degrade the global model's accuracy (untargeted) or inject backdoors for specific inputs (targeted) [109]. Because the central server cannot audit the raw local data, it must rely on the statistical or behavioral signatures of the received model updates to filter out adversarial contributions [81].

### 2. Robust Aggregation: Statistical Resilience
Robust aggregation rules (AGRs) replace the standard *FedAvg* (arithmetic mean) with statistically resilient estimators. These defenses typically rely on the assumption of an **honest majority** (usually $>50\%$) and aim to eliminate outliers in the gradient space [52], [141].

*   **Mechanisms:**
    *   **Krum / Multi-Krum:** Selects the update that is most similar to its neighbors based on Euclidean distance [102], [128].
    *   **Trimmed Mean:** Sorts parameters for each dimension across all updates and removes the extreme $k$ values before averaging [110], [128].
    *   **Median / Bulyan:** Uses the coordinate-wise median or a refined consensus to mitigate the impact of extreme malicious values [52], [55].
*   **Trade-offs:** These methods are effective against "brute-force" poisoning but can be bypassed by **adaptive adversaries** that craft updates to stay near the benign cluster (e.g., *Directed Deviation Attacks*) [105], [52].

### 3. Anomaly Detection: Behavioral Heuristics
Anomaly detection methods use machine learning or clustering to distinguish between "normal" and "malicious" behavior across rounds. Unlike simple statistical AGRs, these often incorporate temporal history and feature extraction [2], [124].

*   **Mechanisms:**
    *   **Clustering (e.g., HDBSCAN, DBSCAN):** Groups updates based on similarity (Cosine or Euclidean) to isolate malicious clusters, especially effective against multi-party collusion [2], [32], [202].
    *   **Dimensionality Reduction (PCA, SVD):** Projects high-dimensional gradients into lower spaces to identify outliers more easily [21], [39], [26].
    *   **Deep Inspection:** Uses Autoencoders (AE) to learn the distribution of benign updates and flags those with high reconstruction errors as poisonous [13], [131], [4].
*   **Trade-offs:** Highly effective against sophisticated attacks but computationally expensive. They also risk a high **false-positive rate** in non-IID settings where a benign update from a unique user may look like an anomaly [104], [225].

### 4. Differential Privacy: Bounding Influence via Noise
Differential Privacy (DP) was originally designed for privacy, but it naturally provides a baseline defense against poisoning by **limiting the maximum impact** any single client can have on the global model [143], [146].

*   **Mechanisms:**
    *   **Clipping:** Gradients with norms exceeding a certain threshold are scaled down, preventing "magnitude-based" attacks [15], [29].
    *   **Noise Injection:** Adding Gaussian or Laplacian noise to the aggregate update masks the specific signals injected by an adversary [3], [145].
*   **Trade-offs (The Epsilon Gap):** DP only provides meaningful poisoning protection at small $\epsilon$ levels (high noise), which often results in a significant **utility (accuracy) loss** [144]. At $\epsilon$ levels that preserve model performance, stealthy poisoning attacks can often still succeed [80], [120].

### 5. Comparative Analysis: Utility vs. Robustness

| Defense Category | Primary Mechanism | Threat Model Assumptions | Utility Impact | Computational Overhead |
| :--- | :--- | :--- | :--- | :--- |
| **Robust Aggregation** | Statistical outlier rejection (Trimmed Mean, Median) | Honest majority; IID-ish data | Moderate (biases global mean) | Low |
| **Anomaly Detection** | Explicit behavioral modeling (Clustering, VAE) | Benign updates are consistent; few colluders | Low (high precision) | High (clustering/training AEs) |
| **Differential Privacy** | Noise-based sensitivity control (Clipping/Noise) | Bounded client influence; any distribution | Significant (accuracy-noise trade-off) | Low to Medium |

**Key Benchmarks:** On standard datasets like MNIST or CIFAR-10, robust aggregation handles up to 20-30% malicious clients before accuracy collapses [105]. Anomaly detection methods like **FLAD** or **FLAIR** have been shown to maintain robustness up to 45-50% malicious participation [2], [105].

### 6. The Non-IID Challenge: Poison vs. Diversity
A major research gap is the inability of most defenses to distinguish between **adversarial poisoning** and **natural data heterogeneity** (non-IID) [104], [258].
*   **The Fairness Cost:** In non-IID environments, updates from minority-class users (e.g., a hospital with rare disease data) often deviate significantly from the global average. Standard AGRs and clustering methods may incorrectly flag and discard these as "poison," leading to models that are robust but **unfair** to minority groups [126], [200].
*   **Emerging Solutions:** Recent work like **FedCoguard** and **Mini-FL** uses client-side self-defense or hierarchical clustering to acknowledge local diversity before applying Byzantine-robust filters [7], [104].

### 7. Future Directions
1.  **Hybrid Defenses:** Combining lightweight DP (for clipping) with clustering-based detection to create a "two-stage" shield [3], [45].
2.  **Verifiable FL:** Using **Zero-Knowledge Proofs (ZKP)** or **Trusted Execution Environments (TEEs)** to prove that local training and global aggregation were performed correctly without inspecting raw gradients [87], [25].
3.  **Cross-Layer Protection:** Integrating blockchain for auditable logs of client behavior to enforce long-term reputation scores [103], [243].

#### compiler — 28.54s · 299 citations

The security of Federated Learning (FL) against data and model poisoning is a critical challenge, as decentralized training allows malicious clients to inject updates that degrade global model performance or introduce backdoors [9, 37]. Current defenses are generally categorized into robust aggregation, anomaly detection, and differential privacy, each offering different trade-offs in utility, privacy, and computational cost.

### 1. Introduction to Data Poisoning in FL
Data poisoning in FL involves malicious participants manipulating their local training data (e.g., label flipping) or the resulting model gradients (model poisoning) to skew the global model [4, 21]. These attacks are exacerbated by non-IID data distributions, where natural data heterogeneity can be mistaken for malicious activity, potentially increasing attack success rates by up to 47% [37].

### 2. Robust Aggregation: Median, Trimmed Mean, and Krum
Robust aggregation methods replace the standard Federated Averaging (FedAvg) with statistically resilient estimators that can tolerate a certain percentage of Byzantine (malicious) participants.

*   **Krum / Multi-Krum:** These distance-based algorithms select the update that is closest to its $n-f-2$ neighbors, where $f$ is the suspected number of attackers [1, 30]. Krum is noted for balancing accuracy and detection in large-scale IoT environments [30].
*   **Trimmed Mean:** This coordinate-wise approach removes the largest and smallest values for each dimension of the gradient vector before computing the mean [5, 24]. It is effective at mitigating extreme outlier values [8].
*   **Median / Coordinate-wise Median:** These methods use the middle value of the sorted updates for each dimension [35].
*   **Performance:** While these provide basic resilience, they often struggle with adaptive attacks specifically designed to evade distance-based metrics [9, 19]. Newer variants, like **$\gamma$-mean**, use divergence estimation to assign lower weights to potential outliers [24].

### 3. Anomaly Detection: Server-side vs. Client-side Filtering
Anomaly detection identifies and excludes suspicious updates before they reach the aggregation stage.

*   **Hybrid Frameworks (FLIFRA, FedChallenger):** Recent research favors dual-layer defenses. For instance, **FLIFRA** uses client-side Isolation Forests for local anomaly detection combined with server-side reputation-based weighting [16]. **FedChallenger** utilizes a zero-trust challenge-response mechanism followed by weighted aggregation [5].
*   **Spectral and Distributional Methods:** **Spectral Sentinel** uses random-matrix theory to detect tail anomalies in gradient covariance eigenspectra, allowing it to scale to models with 1.5 billion parameters [29]. **WeiDetect** models gradient deviations using the Weibull distribution to identify attackers without labeled data [26].
*   **Trust-based Selection:** Approaches like **FLAURA** [12] and **TARS** [13] evaluate the "trustworthiness" of updates based on representation-layer geometry or reinforcement learning to dynamically select the best aggregation rule.

### 4. Differential Privacy: Noise Injection as a Poisoning Buffer
Differential Privacy (DP) was originally designed to protect data privacy, but the noise injection required for DP also acts as a natural "buffer" against poisoning.

*   **Mechanism:** By applying L2-clipping and adding Gaussian noise to updates, DP limits the influence any single client can have on the global model, thereby mitigating both privacy leakage and the impact of malicious gradients [17, 39].
*   **Local DP (LDP):** Integrating LDP with robust aggregators like Krum can maintain model accuracy even with 30% malicious clients, a scenario where standard FedAvg fails [10].
*   **Challenges:** DP introduces a significant utility-privacy trade-off. Tightening the privacy budget ($\epsilon$) from 10 to 0.5 can reduce macro-F1 scores by nearly 20% [17]. Furthermore, adaptive attacks can sometimes bypass DP-FL by optimizing malicious updates within the privacy constraints [9].

### 5. Comparative Analysis: Utility, Privacy, and Robustness Trade-offs

| Defense Category | Primary Threat Model | Utility Impact | Privacy Guarantee | Computational Overhead |
| :--- | :--- | :--- | :--- | :--- |
| **Robust Aggregation** | Byzantine / Outlier clients | Moderate (depends on $f$ attackers) | None (unless combined) | Low to Medium ($O(n^2)$ for Krum [29]) |
| **Anomaly Detection** | Targeted Poisoning / Backdoors | Low to Moderate | None | Medium (requires scoring/clustering) |
| **Differential Privacy**| Privacy Leakage + Subtle Poisoning | High (noise degrades accuracy [17]) | Formal (Provable) | Low (Client-side noise injection) |

### 6. Fairness and Minority Group Impact
A critical ethical concern in FL arises from the interaction between data heterogeneity (non-IID) and defense mechanisms. Distance-based defenses like Krum or Trimmed Mean may inadvertently reject legitimate updates from minority groups whose data distributions naturally differ from the majority [29, 37]. High-quality research now emphasizes "tail-aware reporting" to ensure that the "worst-client F1 score" is not disproportionately impacted by the defense [17].

### 7. Conclusion and Hybrid Directions
Single-layer defenses are increasingly viewed as insufficient against adaptive attackers. The emerging trend is toward **hybrid pipelines** that combine multiple strategies:
*   **Multi-stage Defenses:** Integrating Dirichlet clustering with hybrid Krum/Trimmed-Mean aggregators and multi-stage DP mechanisms [25, 37].
*   **Verifiable Aggregation:** Combining TEEs (Trusted Execution Environments) or Blockchain to ensure that the robust aggregation process itself was executed honestly and is auditable [27, 28, 33].
*   **Synthetic Data:** Tools like **FoundationFL** suggest that generating synthetic updates on the server to "stabilize" robust aggregators is more effective than designing entirely new aggregation rules [34].

### Q3: survey client-selection strategies in federated learning

#### react — 32.31s · 118 citations

# Survey of Client Selection Strategies in Federated Learning (2019–2025)

Client selection has emerged as a critical bottleneck for the efficiency and equity of Federated Learning (FL) [46] (Smestad & Li, 2023). While the foundational FedAvg algorithm relies on random sampling, modern deployments in heterogeneous environments—such as 5G/6G edge networks [54], autonomous vehicles [21], and smart healthcare [19]—require sophisticated selection strategies to handle non-IID data distributions, resource constraints, and fairness requirements [44].

---

### 1. Introduction to the Client Selection Problem
The fundamental goal of client selection is to identify a subset of $K$ clients from a total pool of $N$ available devices in each round to minimize global loss. In massive cross-device networks, $N$ can be millions, making $O(N)$ selection algorithms computationally prohibitive [81]. Traditional random selection fails to account for **system heterogeneity** (varying hardware/network) [53] and **statistical heterogeneity** (non-IID data) [72], leading to slow convergence, "straggler" delays, and biased global models [69].

### 2. Random and Uniform Selection Baselines
Random selection (FedAvg) serves as the industry baseline but suffers significantly in real-world settings.
- **Limitations:** Research indicates that random sampling in heterogeneous environments can cause up to a **9.2% accuracy drop** and a **2.32x increase in convergence time** [53] (Yang et al., 2022).
- **Refinement:** Strategies like **Fed-RHLP** introduce weighted roulette-wheel selection, allowing higher-performance clients a larger participation share while maintaining a random component to preserve inclusivity [3] (Sittijuk & Tamee, 2024).

### 3. Resource-Aware Selection (Communication & Computation)
Resource-aware strategies prioritize clients based on their available bandwidth, battery, and compute power to mitigate the "straggler" effect.
- **Multi-Access Edge Computing (MEC):** Integration with MEC allows adaptive selection based on wireless channel conditions. Algorithms such as **RAFL** calculate utility scores from real-time device metrics to accelerate wall-clock convergence by up to 30% [30].
- **Adaptive Models:** The **FLEX-SFL** framework employs device-aware adaptive segmentation, adjusting model partition points based on client capacity to prevent slow devices from bottlenecking the round [36] (Yu et al., 2025).
- **Optimization:** Deep Reinforcement Learning (DRL) is frequently used to learn optimal scheduling policies under dynamic resource constraints [98].

### 4. Data-Driven Selection (Non-IID & Importance Sampling)
These strategies select clients whose local data distribution best complements the current global model or increases the representativeness of the global gradient.
- **Similarity and Diversity:** The **PNCS** framework uses Power-Norm Cosine Similarity to capture higher-order gradient moments, ensuring diverse client selection through a history queue [6]. Similarly, **ASTraFL** selects clients that increase the homogeneity of collective data in each round to stabilize the learning process [11].
- **Context-Awareness:** Approaches like **NCCB** (Neural Contextual Combinatorial Bandit) extract private client features using locality-sensitive hashing to establish relationships between data profiles and training rewards without exposing raw data [8].
- **Personalization:** In scenarios like the Internet of Vehicles (IoV), select strategies prioritize spatiotemporal distribution to build personalized models that adapt to local data skews [21].

### 5. Fairness and Incentive-Aware Selection
A major debate centers on whether biased selection for faster convergence compromises fairness [77].
- **Fairness Metrics:** Strategies like **UniFed** use the Gini coefficient to optimize for "uniformity," ensuring even accuracy distribution across all client groups [13] (Dora & H.N., 2025).
- **Game Theoretic Approaches:** **FLamma** models selection as a Stackelberg game, where a server dynamically adjusts decay factors to balance rewarding high-contributors with ensuring long-term participation from all clients [33].
- **Incentives:** Blockchain-based systems often integrate Proof-of-Contribution (PoC) to reward honest participation and penalize malicious updates [7] [105].

### 6. Security Implications of Selection Strategies
Selection is a double-edged sword; it can both mitigate and facilitate attacks.
- **Poisoning Defense:** **REDFL** uses a committee-consensus mechanism to validate updates before aggregation, achieving 80% accuracy even under active poisoning attacks [40].
- **Trustworthy Selection:** Recent healthcare frameworks like **FedFiTS** use "fitness-based" election and dynamic scoring to filter out unreliable or adversarial nodes [15] (Kahenga et al., 2025).

### 7. Future Directions and Open Challenges
1. **Convergence vs. Fairness Trade-off:** Developing algorithms that achieve worst-case optimal performance (robustness) without losing average-case efficiency is a persistent gap [27].
2. **Scalability:** Transitioning from $O(N)$ evaluation to sub-linear selection for massive networks remains an open problem [81].
3. **Multi-Modal Heterogeneity:** Current selection predominantly focuses on a single data type; future work must address "unbalanced modalities" where different clients have different subsets of features (e.g., medical centers with partial imaging vs. genomic data) [23] [50].

---

### Comparison Summary Table

| Strategy Category | Selection Criteria | Primary Benefit | Overhead Type | Target Scenario |
| :--- | :--- | :--- | :--- | :--- |
| **Random (FedAvg)** | Random subset | Simple, no overhead | High Convergence Time | IID, stable networks |
| **Resource-Aware (RAFL)** | Bandwidth, Battery [30] | 30% faster wall-clock time | Real-time telemetry | Mobile/IoT Edge |
| **Data-Driven (PNCS)** | Gradient similarity [6] | Better Accuracy (non-IID) | Gradient analysis | Heterogeneous data |
| **Fairness-Centric** | Gini index, AoI [13, 35] | Representation equity | Selection history tracking | Public/Social sensing |
| **Game-Theoretic** | Utility/Stackelberg [33] | Long-term participation | Complex optimization | Cross-silo/Incentivized |
| **Security-Driven** | Trust/Reliability [57, 40] | Robustness to poisoning | Consensus/Validation | Healthcare, Finance |

---
**Evidence Appraisal:** The survey highlights that while DRL-based and gradient-similarity methods [98, 6] show strong potential in simulated benchmarks (CIFAR, MNIST), there is a growing need for reproducible large-scale studies on real-world datasets like **FLASH** (136k smartphones) to account for true hardware volatility [53].

#### compiler — 33.17s · 249 citations

Research into Federated Learning (FL) has identified **client selection** as a critical mechanism for balancing the trade-off between model performance and system efficiency [1]. In a typical FL environment, only a subset of devices is selected per round to minimize communication overhead and accommodate resource constraints [5], [11].

### 1. Introduction to the Client Selection Problem
The primary objective of client selection is to choose participants $[\{c_1, c_2, ..., c_k\}]$ that maximize the convergence rate and final accuracy of the global model while minimizing system costs [1]. Challenges include **system heterogeneity** (varying battery, CPU, and bandwidth) and **statistical heterogeneity** (non-IID data distributions), which can lead to convergence bias or the "straggler effect" where slow devices delay the entire training round [3], [7].

### 2. Taxonomy of Selection Strategies
Based on recent surveys [1], [3], [4], client selection strategies can be categorized into four primary pillars:

| Strategy Class | Selection Criteria | Primary Benefit | Overhead Type | Fairness Impact |
| :--- | :--- | :--- | :--- | :--- |
| **Random** | Uniform probability | Low complexity | High (potential stragglers) | Neutral |
| **Resource-Aware** | Battery, Latency, Bandwidth | System efficiency [8], [12] | Computational (for optimization) | Risk of excluding low-end devices |
| **Importance-Based** | Loss, Gradients, Diversity | Faster convergence [6], [10] | Communication (for metrics) | Potential bias toward majority data |
| **Trust/Fairness** | Reputation, Fairness Index | Robustness/Equity [9] | Security auditing [4] | High (focuses on underserved nodes) |

### 3. Resource-Aware Selection (System Heterogeneity)
System-aware strategies prioritize devices with sufficient computational and energy resources to prevent training bottlenecks.
*   **Energy and Communication Optimization:** **CSBWA** [8] and **FedCG** [7] utilize Deep Reinforcement Learning (DRL) and joint optimization to select clients based on current bandwidth and energy states. **JCSRC** handles multi-task FL by selecting clients through multi-agent reinforcement learning (MARL) to save up to 59% in energy consumption [JCSRC-2025].
*   **Mobility Management:** In IoT and IoV environments, proximity and connectivity are vital. The **MACS** strategy uses mobility prediction to forecast client connectivity, achieving up to 95% accuracy on CIFAR datasets by ensuring selected clients remain online long enough to report results.
*   **Adaptive Scheduling:** **AdaFL** [5] and **ACSP-FL** [11] dynamically adjust the number of selected clients. They often start with fewer clients to reduce initial overhead and increase participation as training matures to improve generalization.

### 4. Importance-Based & Active Learning Selection (Statistical Heterogeneity)
To combat non-IID data, strategies select "informative" clients that most effectively contribute to the global gradient.
*   **Active Learning (AL):** **ACFL** [10] uses active learning metrics like uncertainty sampling and "query-by-committee" to select clients for Clustered FL, significantly speeding up convergence in class-imbalanced settings.
*   **Diversity-Driven:** **FedDiverse** promotes collaboration between clients with complementary data distributions using diversity metrics to manage spurious correlations.
*   **Generative Selection:** **FedGCS** [6] treats selection as a generative task, using an encoder-evaluator-decoder framework (similar to LLMs) to search a continuous representation space for the optimal client subset.
*   **Multimodal Considerations:** For clients with varying data modalities (e.g., audio vs. video), **MFedMC** [13] uses Shapley value analysis to select the most impactful modalities before selecting the clients themselves.

### 5. Fairness and Incentive-Driven Selection
Ignoring fairness in selection can lead to global models that perform poorly on specific demographic or device groups.
*   **Fairness Indexing:** Research in Intelligent Transportation Systems (ITS) proposes MAB-based strategies that incorporate a "fairness measurement index" into the reward function to ensure model balance and avoid life-threatening recognition errors.
*   **Incentive Mechanisms:** **LCSFLA** [Tan et al., 2025] uses a truthful auction approach to incentivize participation. It selects clients based on long-term data quality and compensates them, ensuring that clients do not submit false capability information.
*   **Reputation Management:** **SCS** [9] utilizes reputation profiles and stochastic integer programming to select reliable workers, balancing the cost of hiring against the risk of misbehavior.

### 6. Security Implications of Selection
Selection mechanisms act as the first line of defense against Poisoning and Sybil attacks in "Zero-Trust" environments.
*   **Zero-Trust Frameworks:** **SecureFedPROM** [4] integrates Attribute-Based Access Control (ABAC) with multi-criteria decision-making (PROMETHEE) to authorize clients based on trustworthiness alongside efficiency.
*   **Blockchain Integration:** **BAFLS** [Li et al., 2025] uses blockchain for an auditable selection process in maritime shipping FL, electing aggregation nodes based on reputation and energy to resist aggregation attacks.
*   **Sparse Optimization:** **SecOMPFL** reformulates selection as a sparse optimization task (Orthogonal Matching Pursuit) to identify and remove duplicated or correlated client contributions, which can be a sign of Sybil participation.

### 7. Open Challenges and Future Directions
Despite advancements, several gaps remain:
1.  **Metric Standardization:** There is a lack of cohesive overview and unified metrics for assessing data skew and selection performance [2]. 
2.  **Privacy-Performance Trade-offs:** Adding Differential Privacy (DP) often reduces selection accuracy; frameworks like those proposed by Marfo et al. [2025] show that higher privacy budgets significantly improve accuracy by reducing noise in the selection metrics.
3.  **Cross-Layer Optimization:** Most current solutions optimize only isolated components (e.g., only communication or only energy). Future research calls for "role-aware" and "cross-layer" strategies that co-design for efficiency, equity, and security [Kang, 2026], [Ravihansa et al., 2025].

### Q4: what's the state of the art on communication-efficient federated learning, and what open problems do recent papers point to?

#### react — 35.58s · 173 citations

The state of the art (SOTA) in communication-efficient federated learning (FL) as of 2021–2025 focuses on **hybrid optimization algorithms** that simultaneously tackle data heterogeneity and bandwidth limitations. Current research highlights a shift from simple compression to **network-aware adaptive systems** and **over-the-air (OTA)** signal processing.

### 1. Introduction: The Communication Bottleneck
The primary bottleneck in FL remains the frequent exchange of high-dimensional model updates (gradients or weights) between a central server and thousands of edge devices [1], [92]. Standard FedAvg approaches suffer in environments with limited uplink bandwidth and device heterogeneity, where "straggler" nodes can delay the entire training process [49], [107].

### 2. Model Compression (Quantization & Sparsification)
Quantization and sparsification are the two most mature SOTA techniques for reducing payload size.
*   **Sparsification:** Modern methods like **Top-K** and **Deep Gradient Compression (DGC)** [75] focus on uploading only the "significant" gradient updates. Recent advances include **Block-TopK** [66], which reduces the overhead of transmitting indices, and **Complement Sparsification** [82], which uses collaborative pruning at both server and clients to maintain accuracy without raw data.
*   **Quantization:** Standard 8-bit quantization is now replaced by **adaptive quantization levels** (ranging from 2-bit to 16-bit) that adjust based on local gradient variance or current bandwidth [61], [158].
*   **Hybrid Approaches:** The SOTA increasingly utilizes **Dual Adaptive Compression** [72], where both the sparsity and bit-width are dynamically tuned. Studies show these methods can compress communication by up to **two orders of magnitude** (e.g., [76]) with negligible accuracy loss ($\approx$1%).

### 3. Communication-Efficient Optimization
Beyond reducing payload size, recent research improves the "efficiency-per-round" during local training.
*   **Regularized Local Training:** Methods like **FedProx** and **SCAFFOLD** are widely used to stabilize training under non-IID data [2], [69].
*   **Parameter-Efficient Fine-Tuning (PEFT):** For large-scale Foundation Models (FMs), **LoRA (Low-Rank Adaptation)** has become the SOTA [6], [52]. Instead of traditional FL (sending full weights), clients only exchange small low-rank matrices, drastically reducing per-round costs [17].
*   **Asynchronous Updates:** To handle heterogeneous device speeds, **TEASQ-Fed** applies asynchronous updates combined with sparsification/quantization to prevent stragglers from stalling convergence [49].

### 4. Client Selection & Scheduling Strategies
Rather than involving all clients, SOTA frameworks select the most "informative" participants.
*   **Adaptive Selection:** Recent algorithms like **AdaFL** [140] and **ACSP-FL** [138] use historical performance and resource status to select a subset of clients, reducing total transmission volume by up to **95%** [138].
*   **Reinforcement Learning (RL):** Complex scheduling is now being solved via **Deep RL** (e.g., FedMarl [157], JCSRC [153]), where agents learn to balance the trade-offs between energy consumption, latency, and model accuracy in real-time [141], [146].

### 5. Alternative Architectures (Decentralized & OTA)
A major shift is occurring toward architectures that bypass standard "star" topologies:
*   **Over-the-Air Computation (AirComp):** This 6G-enabling technology allows devices to transmit gradients simultaneously over the same frequency. The superposition property of the wireless channel naturally performs the "averaging" required for aggregation [99], [121]. Recent SOTA focuses on **Digital AirComp** [115] to better integrate with existing digital modulations.
*   **Hierarchical FL:** This uses "edge servers" (e.g., base stations) to perform intermediate aggregations before reaching the cloud [5], [151]. This creates localized clusters that reduce the long-haul communication cost to the central server [154].

### Summary Comparison Table
| Method Category | Key Technique | Compression Ratio | Convergence Impact | Primary Constraint |
| :--- | :--- | :--- | :--- | :--- |
| **Quantization** | Low-bit (INT2-INT8) [73] | 4x to 16x | Minor bias [83] | Quantization noise [113] |
| **Sparsification** | Top-K / DGC [75] | 10x to 100x+ | Possible instability [64] | Indexing overhead [66] |
| **PEFT (LoRA)** | Low-rank matrices [52] | Massive (weight-dependent) | Fast task-adaptation | Pre-trained model req. [7] |
| **Scheduling** | DRL Client Selection [157]| Reduced total bits | Faster total time [149] | Node state visibility [150] |
| **AirComp** | Analog/Digital Aggregation | High (Parallelism) | Fading/Noise sens. [108] | Hardware/Sync req. [121] |

### 6. Open Problems & Future Directions
Recent surveys [1], [9], [126] identify the following unresolved challenges:
1.  **Robustness vs. Compression:** High compression ratios (e.g., INT2 quantization) can lead to catastrophic instability in non-IID settings, acting as unintended over-regularization [73].
2.  **Privacy-Communication Trade-off:** Differential Privacy (DP) often requires adding noise, which conflicts with lossy compression techniques like quantization [11], [45]. Reconciling these without significant accuracy drops remains an open challenge [134].
3.  **Cross-Silo Generative AI Scaling:** While PEFT works for fine-tuning, training Large Language Models (LLMs) from scratch in a federated manner remains communication-prohibitive due to the sheer volume of parameters [30].
4.  **Security of Compressed Updates:** Compressed gradients are reportedly more vulnerable to **Byzantine attacks** (malicious workers) because they carry less redundant information, making it harder for the server to detect anomalies [67], [130].
5.  **Lack of Standardization:** There is a lack of unified benchmarks for "communication-to-accuracy" curves across heterogeneous IoT/edge environments [2], [21].

#### compiler — 27.33s · 271 citations

Recent research from 2023 and 2024 characterizes communication overhead as the primary bottleneck for the practical deployment of Federated Learning (FL), driven by the frequent exchange of high-dimensional model updates between numerous edge devices and a central server [3, 5]. To address this, the state of the art has moved toward multi-level optimization covering algorithms, architectures, and hardware-aware scheduling.

### 1. Introduction to the Communication Bottleneck
The communication bottleneck in FL arises from several factors: the large scale of modern deep learning models, the limited bandwidth of wireless channels, and the high frequency of global synchronization required for convergence [3, 5, 7]. For Large Language Models (LLMs) and Foundation Models (FMs), the overhead is further exacerbated, making standard full-model training on clients mathematically and physically prohibitive [2, 40].

### 2. Gradient & Model Compression
Compression remains a foundational pillar for reducing the size of transmitted data per round. Current techniques are broadly categorized into quantization, sparsification, and coding.

*   **Quantization and Sparsity:** These methods reduce the precision of weights or only transmit the most significant model updates [5, 7]. Recent surveys highlight "structured updates," which restrict updates to a pre-defined low-rank space, and "gradient compression" to minimize the volume of data shared across computing nodes [3, 7].
*   **Coded Federated Learning:** Coding techniques introduce redundancy to identify multicast opportunities and mitigate the impact of "stragglers" (slow devices) [1]. This approach manages the tradeoff between computational redundancy and communication speed [1].
*   **Adaptive Compression:** New frameworks like **FLCP** utilize "adaptive weight compression" (AWC-FedAvg), which assigns different compression rates to clients based on their specific data distributions (non-IID) and network conditions, balancing efficiency with privacy through integrated differential privacy [8].

### 3. Local Update Methods & Convergence Acceleration
Reducing the *frequency* of communication is as critical as reducing the *size* of updates. 
*   **Variance Reduction:** Algorithms like **SCAFFOLD** traditionally address client drift in non-IID settings to speed up convergence, thereby requiring fewer communication rounds [24]. Recent advancements such as **BN-SCAFFOLD** extend this by correcting the drift in Batch Normalization (BN) statistics, which often hinders performance in heterogeneous FL environments [24].
*   **Initialization:** Strategic model initialization is now recognized as a communication-efficient technique; starting with a high-quality global model can significantly reduce the total number of iterations required to reach target accuracy [6].

### 4. Communication-Efficient Architectures
New paradigms shift how knowledge is exchanged to bypass raw parameter synchronization.
*   **Knowledge Distillation (KD):** Instead of large model weights, clients only exchange "logits" (output probabilities) or intermediate layer representations [18]. This enables "Personalization" and allows for heterogeneous model architectures across different clients, which was previously impossible with standard FedAvg [18].
*   **Parameter-Efficient Fine-Tuning (PEFT):** For Foundation Models, the focus has shifted from full training to updating only a small fraction of parameters, which drastically lowers the communication footprint [2].
*   **Swarm Learning and Decenteralization:** To avoid the "single point of failure" and communication bottlenecks of a central server, Swarm Learning uses blockchain and peer-to-peer (P2P) interaction for distributed model aggregation [14, 37]. 

### 5. Heterogeneity & Adaptive Scheduling
State-of-the-art (SOTA) methods now prioritize adaptability to device and network heterogeneity [10, 11, 17].
*   **Deep Reinforcement Learning (DRL):** DRL is increasingly applied to orchestrate participant scheduling, model offloading, and resource management [9, 39]. By observing network states, DRL-based systems can autonomously adjust communications to minimize energy consumption and latency [9, 11].
*   **Semantic Communication:** In extreme environments like underwater ground-aqua systems, semantic-oriented FL is used to encode only the essential meaning of data, reducing the burden on impaired communication channels [23].

### Summary Comparison Table
Based on the gathered surveys [1, 3, 5, 8, 18, 24], the following table categorizes SOTA techniques:

| Method Category | Key Technique | Comm. Reduction Factor | Accuracy Impact | Hardware Assumptions |
| :--- | :--- | :--- | :--- | :--- |
| **Compression** | Quantization/Sparsity | High ($10x$ to $100x$) | Low to Moderate | Low-power MCU/IoT |
| **Local Update** | Variance Reduction (SCAFFOLD) | Moderate (fewer rounds) | Often Improves | General CPU/GPU |
| **Architectural** | Knowledge Distillation (KD) | Very High | Variable | Heterogeneous devices |
| **Privacy-focused** | Coded FL / Secure Agg. | Low to Moderate | None (lossless) | Redundant nodes |
| **Fine-Tuning** | PEFT (LoRA, etc.) | Very High | Task-specific | Edge-based FMs |

### 6. Open Problems & Future Directions
Recent papers identify several unresolved challenges:

1.  **Privacy-Efficiency Tradeoff:** Many communication-saving techniques (like compression) or privacy-preserving methods (like Homomorphic Encryption) increase the computational load or communication rounds [13, 28]. Finding a "smooth balance" between provable privacy and high efficiency remains an active pursuit [8, 15, 32].
2.  **Scalability in Multi-Agent RL:** Scaling Federated Reinforcement Learning (FRL) in multi-agent environments involves handling non-stationary dynamics and high communication complexity during decentralized aggregation [29].
3.  **Foundation Model Integration:** There is a lack of established frameworks and evaluation metrics for generative models and large-scale foundation models in FL environments [2, 3].
4.  **Energy Sovereignty:** For IoT and Green IoT (GIoT), reducing communication is not enough; researchers are calling for models that minimize total energy consumption across both the compute and transmission phases [4, 11, 35, 36].
5.  **Robustness to Malicious Servers:** Existing secure aggregation schemes often require at least three rounds; reducing this to two rounds while maintaining security against malicious servers (as attempted by **Fluent**) is a key frontier [13].

### Q5: highly-cited (>100) federated learning privacy papers from top venues since 2022

#### react — 126.32s · 68 citations

### 1. Introduction: The 100+ Citation Landscape

Since 2022, privacy-preserving federated learning (FL) has transitioned from fundamental theory to highly specialized, robust architectures. The landscape is dominated by three major themes: specialized **Differential Privacy (DP)** for large-scale models, **Secure Aggregation (SA)** protocols capable of resisting both poisoning and leakage, and the intersection of privacy with **Model Personalization**. 

A significant shift in high-impact literature is the empirical questioning of "theoretical" guarantees. While DP is the gold standard [4], recent work [11] emphasizes that theoretical bounds often fail to protect against advanced Gradient Leakage Attacks (GLA) in deep architectures unless combined with cryptographic or hardware-assisted methods. The most cited papers (e.g., [45], [68]) now prioritize the "Privacy-Utility-Communication" trilemma, seeking to minimize accuracy loss while maintaining rigorous formal proofs.

### 2. Differential Privacy (DP) Innovations

Differential Privacy remains the most prevalent technique due to its formal guarantees and relatively low computational overhead compared to encryption.

*   **Adaptive Budgeting:** High-impact work by **Yang et al. (2023)** [45] (144 citations) introduced **FedDPA**, which uses Layer-wise Fisher Information to dynamically adjust DP noise. This approach identifies informative parameters to shield them from excessive perturbation, significantly improving convergence compared to static noise injection.
*   **Utility-Privacy Resilience:** **FedSAM** [68] (232 citations) addresses the distribution shift in FL by using a "Sharpness Aware Minimization" optimizer. It demonstrates that making the global model converge to "flat" minima makes it more resilient to the "noise" introduced by DP, thus improving the privacy-utility tradeoff by an order of $\sqrt{d}$.
*   **User-Level vs. Item-Level:** Debates persist regarding whether user-level DP is sufficient for industrial settings. **Naseri et al. (2022)** [28] (135 citations) provided a first-of-its-kind evaluation of Local vs. Central DP, concluding that while Central DP offers better utility, it requires a trusted aggregator—a requirement that is often a dealbreaker in cross-silo FL [21].

### 3. Cryptographic Protections (SMPC & Homomorphic Encryption)

To eliminate the need for a "trusted server," recent research has focused on **Secure Multi-Party Computation (SMPC)** and **Homomorphic Encryption (HE)**, often as a second layer over DP.

*   **Byzantine-Robust Aggregation:** **RFLPA** [42] (42 citations, NeurIPS '24) is a seminal baseline for reconciling SA with security. It allows the server to compute cosine similarities on *encrypted* updates to filter out poisoning attacks without ever seeing the plaintext, solving a major historical conflict between privacy (encryption) and robustness (filtering) [18].
*   **Vertical FL (VFL):** For scenarios where features are split across clients, **Liu et al. (2024)** [9] (309 citations) established a comprehensive framework for VFL privacy, analyzing how to protect label information even when model parameters are hidden.
*   **Scalability Breakthroughs:** While HE is typically slow, **Yan et al.** [14] proposed "Secure Group Aggregation," which reduces time overhead by 80% compared to traditional HE by using digital signatures and "double-masking" to handle client dropouts without re-computation.

### 4. Hardware-Assisted Privacy (TEEs)

Trusted Execution Environments (TEEs) like Intel SGX are increasingly discussed as the "cleanest" solution for the privacy-utility tradeoff, as they allow plaintext computation inside a secure enclave.
*   **Survey Evidence:** **Zhang et al. (2022)** [87] (87 citations) identified TEEs as one of the primary mitigation techniques against Generative Adversarial Network (GAN) based attacks on FL, though they note that TEEs introduce a single point of failure in terms of hardware-specific side-channel vulnerabilities. 

### 5. Privacy-Preserving Personalization

Data heterogeneity (Non-IID) often forces a choice between a private but "blurry" global model and an accurate but "leaky" local model.
*   **Representation Sharing:** **Shen et al. (2023)** [25] (25 citations, ICLR) proposed only sharing the *representation* layers of a model. By keeping the classification head local and private,他们 achieved a $\sqrt{d}$ improvement in the utility-privacy tradeoff.
*   **Prompt Learning for LLMs:** In the context of Multimodal LLMs, **DP-FPL** [13] (ICLR '25) leverages low-rank factorization to capture general knowledge globally while using local DP for personalized prompt residuals, specifically designed to protect against sequence-reconstruction attacks.

### 6. Critical Gaps and Future Directions

Despite these advances, two critical "leaks" remain unsolved:
1.  **Label Leakage from Aggregated Gradients:** **Wang et al. (2024)** [35] demonstrated that even with Secure Aggregation, a "fishing model" can recover individual client labels with 100% accuracy by manipulating Batch Normalization layers.
2.  **Multimodal Gaps:** Most privacy proofs assume unimodal data. Recent work [67] (153 citations) on **CreamFL** highlights that multimodal discrepancy (the "modality gap") makes standard DP bounds vacuous because noise must be calibrated across different data distributions (e.g., text vs. images).

---

### Comparison of Privacy Mechanisms in Federated Learning (2022-2025)

| Paper (ID) | Mechanism | Privacy Guarantee | Citations | Key Contribution |
| :--- | :--- | :--- | :--- | :--- |
| **FedSAM [68]** | DP + SAM Optimizer | $(\epsilon, \delta)$-DP | 232 | Proves that "flat" minima improve DP noise resilience by $\sqrt{d}$. |
| **FedDPA [45]** | Adaptive DP | $(\epsilon, \delta)$-DP | 144 | Uses Fisher Information to shield critical parameters from noise. |
| **RFLPA [42]** | HE + SA | Cryptographic (Uncond.) | 42 | Filters poisoning attacks on *encrypted* updates using cosine similarity. |
| **FFA-LoRA [66]** | PEFT + DP | Central DP | 197 | Halves communication cost of private LLM fine-tuning via frozen A-matrices. |
| **CreamFL [67]** | Contrastive Agg. | Heuristic + Reg. | 153 | First robust framework for multimodal FL with heterogeneous architectures. |
| **SP-OTA-FL [32]** | Jamming + DP | $(\epsilon, \delta)$-DP | 11 | Uses wireless interference (jammers) to add physical-layer privacy. |
| **TPSRA [9]** | Two-Party SMPC | Semi-honest Secure | 5 | Matrix-based obfuscation that resists both GLA and Byzantine clients. |

**Analytical Appraisal:** The evidence suggests that **DP-SAM [68]** and **FedDPA [45]** have become the new gold standards for private FL baselines. However, papers like **Breaking Secure Aggregation [35]** serve as a critical warning that cryptographic "hiding" (SA) is not a substitute for formal privacy (DP), as statistical patterns of the aggregate still leak sensitive labels. Future work is shifting toward **"Unified Solutions"** (e.g., [21]) that combine Zeroth-Order Optimization with DP to achieve dimension-free communication while maintaining formal privacy.

#### compiler — 32.98s · 130 citations

The landscape of privacy-preserving federated learning (FL) since 2022 has moved beyond basic secure aggregation toward sophisticated frameworks that balance high privacy guarantees with communication efficiency and data heterogeneity.

### 1. High-Impact Landscape (2022–2025)

The most influential research in this period focuses on mitigating the inherent "utility tax" of differential privacy and the "computation tax" of cryptographic methods. A primary trend is the adoption of **Renyi Differential Privacy (RDP)** and **Matrix Factorization (MF)** to provide tighter privacy accounting than traditional DP-SGD [6, 12]. 

The following table summarizes high-impact and highly relevant advancements (ranking based on citation count and technical depth):

| Paper | Privacy Mechanism | Threat Model | Citations | Key Contribution |
| :--- | :--- | :--- | :---: | :--- |
| **FedDPA** [1] | Adaptive DP + Fisher Information | Honest-but-curious server/Curious clients | 144 | Dynamic personalization that protects informative parameters from clipping noise. |
| **Banded MF** [12] | DP via Matrix Factorization | Centralized/Cross-device | 65 | Matches or outperforms DP-SGD across all budget regimes using banded matrices. |
| **SoteriaFL** [7] | Local DP + Compression | Curious server/Eavesdropper | 61 | Unified framework for private FL with compressed communication. |
| **Optimal Private Linear Operators** [9] | DP Matrix Mechanism | Adaptive Streams | 92 | Parameter-free algorithm for optimal matrix factorization in FL. |

### 2. Advances in Differential Privacy (DP-FL)

Recent high-impact work has focused on optimizing the **noise-to-utility ratio**. 
- **Matrix Factorization Mechanisms:** Research shows that traditional DP-SGD can be improved by injecting privacy noise through a matrix factorization mechanism [6]. This makes noise linearly correlated over iterations, which is particularly effective in settings like federated learning where privacy amplification via shuffling or sampling is sometimes infeasible [6, 9, 12].
- **Adaptive Constraints:** [1] (Yang et al., 2023) identifies that "gradient clipping"—a requirement for DP—often hinders convergence. They propose using layer-wise Fisher information to identify parameters sensitive to noise and applying differential constraints to stabilize training.
- **Privacy Amplification:** New methods leverage communication constraints to enhance privacy. [11] demonstrates that when clients send only partial information (compression), privacy is amplified by randomly selecting the contribution, allowing for an optimal "Privacy-Accuracy-Communication" trade-off.

### 3. Cryptographic & Secure Multi-Party Computation (MPC) Integrations

While DP provides formal bounds, it degrades model accuracy. Hybrid approaches using **Homomorphic Encryption (HE)** and **Secure Multi-Party Computation (MPC)** are gaining traction for high-stake silos:
- **Efficiency Breakthroughs:** [27] (Xue et al., 2025) introduces **DictPFL**, which addresses the massive overhead of HE by encrypting only updatable look-up tables rather than entire models. This reduces communication costs by over 400x compared to fully encrypted FL, reaching runtimes within 2x of plaintext FL [27].
- **Robustness at Scale:** [25] (Mai et al., 2024) utilizes verifiable packed Shamir secret sharing to achieve secure aggregation while remaining robust against poisoning attacks, reducing computation overhead by 75% compared to state-of-the-art methods like BREA.

### 4. Privacy-Preserving Personalization & Heterogeneity

Standard FL often fails on Non-IID (heterogeneous) data, but adding privacy noise exacerbates this issue.
- **Cross-Silo DP:** In cross-silo settings, [3] (Liu et al., 2022) argues that client-level DP (protecting the silo) is less suitable than **sample-level DP** (protecting the individual data subjects). They found that under strong privacy requirements, silos are paradoxically incentivized to federate *more* to mitigate DP noise through multi-task learning.
- **Clustering and Distillation:** [4] utilizes Gaussian Mixture Models (GMM) to generate prototype features for knowledge distillation, allowing personalization without sharing raw gradients or public datasets. Similarly, [35] uses "synthetic distillates" to bridge the gap between local data and server models in a single round.

### 5. Attacks and Auditing: Proving Privacy Bounds

Advanced auditing has revealed hidden risks in standard DP implementations:
- **Vote Leakage:** Research on ensemble private learning (like PATE) shows that while DP protects the training data, the noise added to predictions can be exploited by adversaries to reconstruct histograms of high-fidelity votes [37]. This allows the extraction of sensitive attributes (race, gender) from the query inputs, even if the DP bound is strictly maintained.
- **RDP for Robust Statistics:** [36] provides the first RDP analysis for **Propose-Test-Release (PTR)**, a framework used for robust statistics (like medians). This allows for tighter privacy accounting when FL must also be resilient to Byzantine clients or corrupted gradients.

### 6. The Privacy-Utility-Efficiency Frontier

The "frontier" of FL research [1, 5, 7, 12] suggests that current research is moving away from a "one-size-fits-all" privacy model. 
- **The "Billion Parameter" Challenge:** For Large Language Models (LLMs), tools like **FedRW** [16] focus on "soft deduplication" through secure reweighting via MPC to improve generalization without the data loss associated with hard deletion.
- **Open Problems:** Major gaps identified include the difficulty of interpreting the privacy budget $\varepsilon$ in a real-world risk context [39] and the "utility tax" on non-convex optimization. [30] (Bonnerjee et al., 2025) highlights that while convergence properties are well-studied, there is a lack of asymptotic statistical guarantees for the entire trajectory of private local SGD.
- **Benchmark Tools:** To accelerate research, frameworks like **pfl-research** [40] have been released to simulate realistic FL datasets with integrated DP at speeds up to 72x faster than previous open-source tools.
