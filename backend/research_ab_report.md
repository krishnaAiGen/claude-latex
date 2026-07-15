# Research A/B: ReAct vs LLMCompiler

model: `google/gemini-3-flash-preview` · project: `dd5e5689-a854-41e4-bdaa-477cb2af89ee`

| # | Query | ReAct s | Comp s | Speedup | ReAct cites | Comp cites |
|---|-------|--------:|-------:|--------:|------------:|-----------:|
| 1 | recent methods for gradient leakage attacks in f | 36.60 | 45.04 | 0.81x | 147 | 163 |
| 2 | compare defenses against data poisoning in feder | 31.36 | 29.20 | 1.07x | 142 | 195 |
| 3 | survey client-selection strategies in federated  | 32.71 | 51.16 | 0.64x | 194 | 195 |
| 4 | what's the state of the art on communication-eff | 30.13 | 39.86 | 0.76x | 40 | 213 |
| 5 | highly-cited (>100) federated learning privacy p | 25.00 | 41.96 | 0.60x | 1 | 12 |

---
## Answers (for the quality diff)

### Q1: recent methods for gradient leakage attacks in federated learning

#### react — 36.6s · 147 citations

### 1. Introduction to Gradient Leakage
Federated Learning (FL) is traditionally considered privacy-preserving because it shares model updates (gradients) rather than raw data [16]. However, recent research (2020–2025) has demonstrated that these gradients contain rich, unintended information that can be exploited by an honest-but-curious server or malicious participants to reconstruct training samples, infer labels, or extract latent properties [2], [23]. This "Deep Leakage from Gradients" (DLG) occurs because gradients of a neural network are mathematically tied to the input data through the chain rule, allowing an adversary to solve an inverse problem to recover the original inputs [1], [43].

### 2. Optimization-based Reconstruction (DLG & variants)
Optimization-based attacks define the reconstruction process as a minimization problem where dummy data is iteratively adjusted until its synthetic gradient matches the observed gradient [1], [58].

*   **Metric Evolution:** Early methods relied on Mean Squared Error (MSE), but newer attacks leverage **Wasserstein distance (WDLG)** [14] to improve convergence speed and image quality.
*   **Improvement in Initializations:** **iDLG** [1] significantly improved DLG by mathematically proving that the ground-truth label can be extracted from the sign of the gradients of the final layer, eliminating the need to optimize for labels simultaneously.
*   **Efficiency:** **FAST-iDLG** [12] utilizes spatial correlations in images and feedback blending to reduce the number of iterations required for reconstruction by up to 55%.
*   **Variability:** Recent studies highlight that these attacks are inherently unstable; single-run evaluations are often misleading due to a high sensitivity to random initialization [9].

### 3. Analytic & Recursive Inversion
Analytic attacks transform the leakage problem into a set of linear equations or recursive rules, often achieving exact reconstruction for specific layers.

*   **Recursive Rules:** In Federated Graph Learning, **GraphDLG** [8] demonstrates that once the graph structure is recovered, node features can be obtained through a closed-form recursive rule.
*   **Bias Leakage:** **LLBG** [15] introduces a label-leakage attack that specifically exploits bias gradients, making fewer assumptions about activation functions and proving more robust than traditional DLG.
*   **Architecture Mapping:** Research into the "source" of leakage suggests that architectural choices (e.g., lack of complexity in certain layers) dictate the ease of analytic inversion [43].

### 4. Generative & Prior-based Attacks
The most potent recent attacks (2022–2025) move beyond pure optimization by incorporating **generative priors** (GANs, Diffusion Models) to "fill in" missing information caused by defenses or large batch sizes.

*   **GAN-based Priors:** **GGL** (Generative Gradient Leakage) [57] and **GIFD** [66] use pre-trained GANs to restrict the search space to the manifold of realistic images. This allows reconstruction even when gradients are compressed or noisy.
*   **Diffusion Models:** **Deep Diffusion Gradients Leakage** [10] and **Gradient-Guided Diffusion Models** [64], [67] leverage the denoising capabilities of diffusion priors to reconstruct high-resolution images (up to $512 \times 512$ [64]) and bypass noise-based defenses (Differential Privacy) [67].
*   **Learned Priors:** **Inversion with Generative Image Prior** [80] demonstrates that if a prior is unavailable, an adversary can *learn* it from the sequence of gradients seen during FL training.

### 5. Impact of Model Architecture (CNN vs. Transformer)
Gradient leakage is highly sensitive to the target model's architecture.

*   **CNNs:** Highly susceptible due to the local connectivity of convolutional layers, which preserves spatial structure in early-layer gradients [19].
*   **Transformers:** Emerging research shows that transformer-based generators can be used to achieve more durable black-box attacks [62], though high-dimensional transformer models in FL still pose a challenge to analytic inversion compared to shallow CNNs.
*   **Graph Neural Networks (GNNs):** Leakage is complicated by the entanglement of structure and features; however, the graph structure itself is often the most vulnerable component [8].

### 6. Defense Effectiveness & Residual Leakage
Standard FL defenses face a critical trade-off between privacy and utility [40], [47].

| Defense Mechanism | Efficacy against DLG | Impact on Utility | Residual Leakage Risk |
| :--- | :--- | :--- | :--- |
| **Differential Privacy (DP)** | Moderate; reduces fidelity [16], [40], [44] | High; can degrade accuracy [16] | High-resolution priors can still recover data [10], [67] |
| **Gradient Compression** | Weak; HCGLA can attack 0.1% gradients [36] | Low | Generative priors compensate for information loss [57] |
| **Pruning/Masking** | Robust; Layer-wise pruning is highly effective [13], [21] | Low to Moderate | Incomplete; some gradients still leak spatial info [21] |
| **Homomorphic Encryption** | Strong; masks individual gradients | Very High (Computation) | Batch-level label inference is still possible [104], [127] |

*   **Adaptive Defenses:** **OUTPOST** [69] adaptively adds noise based on the Fisher Information Matrix, providing the best trade-off between convergence and protection.

### 7. Future Directions
*   **Large Batch Challenges:** Most successful attacks occur at batch sizes $< 64$. Extending reconstruction to batch sizes of 128+ remains a major research gap [24], [35].
*   **Multi-Modal & Video Data:** Early results show video leakage is viable, especially if the classifier lacks complexity [39].
*   **Production Realism:** Moving away from "ideal settings" (known seeds, known labels) to evaluate attacks in practical, asynchronous FL systems is critical for assessing true risk [24], [69].

### Summary Table of Key Attack Methods

| Attack Method | Mechanism | Batch Size Limit | Label Requirement | Key Limitation |
| :--- | :--- | :--- | :--- | :--- |
| **DLG** [1] | Optimization (MSE) | Very Small ($< 8$) | Optimizes dummy labels | Highly unstable; fails with noise |
| **iDLG** [1] | Analytic + Optimization | Small | extracted from gradients | Still sensitive to initialization |
| **GGL** [57] | GAN-guided Optim. | Medium ($\approx 32$) | Pre-trained GAN | Needs auxiliary dataset for GAN |
| **HCGLA** [36] | Obj. Redesign + Denoising | Small | Required | Targeted at compressed gradients |
| **LLBG** [15] | Bias Gradient Inversion | Model-dependent | None (extracted) | Restricted to models with bias terms |
| **Fed-Listing** [101] | Statistical Inference | Large (global task) | N/A | Only infers distribution, not raw data |

#### compiler — 45.04s · 163 citations

Recent research has demonstrated that Federated Learning (FL), once considered a privacy-preserving paradigm because it keeps raw data on-device, is vulnerable to **Gradient Leakage Attacks (GLAs)**. These attacks allow a malicious server or participant to reconstruct sensitive training data by inverting the shared gradients or model updates.

### 1. Introduction to Gradient Leakage
Gradient leakage occurs because the gradients of a neural network are mathematical functions of the input data and labels. A malicious actor can intercept these gradients during the aggregation phase and reverse-engineer the original inputs [5, 40]. Modern research classifies these attacks into three primary paradigms: **Optimization-based**, **Analytic/Linear Equation Solver**, and most recently, **Generative** methods [19, 26, 40].

### 2. Optimization-based Reconstruction (DLG and Variants)
Deep Leakage from Gradients (DLG) and its descendant, iDLG (improved DLG), form the foundation of optimization-based attacks. These methods iteratively optimize "dummy" data and labels until the gradients they produce match the intercepted "real" gradients [19, 30].

*   **Verifiable Attacks:** Recent methods like **VGIA** (Verifiable Gradient Inversion Attack) address the lack of success certification. VGIA uses a geometric approach to isolate specific records in the input space, providing an algebraic certificate of correctness for reconstructed tabular records [8] (Diana et al., 2026).
*   **Explainability-Guided Inversion:** **iDLG-IG** incorporates Integrated Gradients (IG) attribution maps into the loss function, accelerating convergence and improving reconstruction quality for complex images compared to standard iDLG [30] (Sani & Salman, 2025).
*   **Distance Metrics:** **WDLG** replaces standard Euclidean distance with Wasserstein distance to better capture distribution similarities, leading to faster convergence and higher image fidelity [32] (Wang et al., 2023).

### 3. Generative & Prior-based Attacks
Generative models (GANs and Diffusion Models) are increasingly used to overcome limitations like large batch sizes or noisy gradients that typically cause optimization-based attacks to fail.

*   **Diffusion-based Attacks:** **Gradient-guided conditional diffusion models** have been developed to reconstruct images even when gradients are perturbed by noise. These models leverage the denoising capability of diffusion to circumvent defenses like Differential Privacy [24] (Meng et al., 2025).
*   **SGAN and GenDRA:** **SGAN-based** reconstruction is used in asynchronous FL to exploit "subcontact" leakage [1]. Similarly, **GenDRA** (Generative Data Reconstruction Attack) uses GenAI to produce high-fidelity "fake" samples that are visually indistinguishable from the actual training data [16] (Zhao et al., 2025).
*   **Duplicate Label Handling:** **GLAD** (Gradient Leakage Attack against Duplicate labels) addresses a classic failure case (duplicate labels in a batch) by formalizing the relationship between model outputs and inputs, enabling reconstruction of $224 \times 224$ images from batches as large as 256 [6] (Xiang et al., 2026).

### 4. Modality-specific Attacks (NLP vs. CV)
While most studies focus on Computer Vision (CV), recent work has expanded to other modalities:

*   **Large Language Models (LLMs):** Research indicates that Transformer-based LLMs are susceptible to textual recovery from gradients during fine-tuning. However, some studies claim these threats may be exaggerated in practical FL settings due to implementation errors in earlier attack code [13] (Wang & Li, 2024).
*   **Graph Data:** **GLG** (Graph Leakage from Gradients) targets Graph Neural Networks (GCNs, GraphSAGE) to reconstruct both node features and the underlying graph structure [27] (Sinha et al., 2024).
*   **Tree-based Models:** **TimberStrike** targets federated gradient boosting systems (e.g., FedTree), exploiting the discrete nature of decision paths to reconstruct $73\%$ to $95\%$ of target datasets [3] (Di Gennaro et al., 2025).
*   **Tabular & Attributes:** **ARA** (Attribute Reconstruction Attack) demonstrates that even after a full epoch of training (rather than a single batch), sensitive attributes can still be recovered via "cos-matching" gradient objectives [2] (Chen et al., 2024).

### 5. Defensive Countermeasures & Robustness
Defenses aim to break the link between gradients and data without destroying model utility.

*   **Differential Privacy (DP):** DP-SGD and local DP (LDP) clip and perturb gradients. While widely regarded as effective [38], newer attacks like **HCGLA** and specialized LDP-reconstruction attacks demonstrate that these defenses can still be bypassed through denoising or exploiting highly compressed gradients (down to $0.1\%$ sparsity) [19, 37].
*   **Adaptive & Selective Defenses:**
    *   **OUTPOST:** Selectively adds noise based on the Fisher Information Matrix and iteration-based decay [35] (Wang et al., 2024).
    *   **TSD (Target Semantic Dissolution):** Encrypts only the top $10\%$ of gradient values that impact human visual formation [16].
    *   **Shadow Models:** Uses an interpretable "shadow model" to identify and protect only the most sensitive image areas, minimizing the drop in model accuracy [36] (Jiang et al., 2025).

### 6. Comparison Table of Recent Reconstruction Attacks

| Attack Method | Mechanism | Data Modality | Max Batch / Resolution | Key Limitation |
| :--- | :--- | :--- | :--- | :--- |
| **GLAD** [6] | Output Reconstruction | CV (Images) | Batch 256 / $224 \times 224$ | Requires knowledge of model parameters. |
| **VGIA** [8] | Subspace Verification | Tabular | Large Batches | Optimized for ReLU-based architectures. |
| **GLG** [27] | Feature/Structure Inversion | Graphs | N/A (Node/Graph) | Sensitive to graph sparsity. |
| **HCGLA** [19] | compressed-gradient matching | CV (Images) | $0.1\%$ compression | Requires ad hoc denoising model training. |
| **TimberStrike** [3] | Decision Path Inversion | Tabular (Trees) | Dataset Level | Performance degrades with high DP noise. |
| **MGradInv** [12] | Multi-step Constraints | Recommenders | Multi-step gradients | Less effective as the model converges. |

### 7. Current Benchmarks and Open Challenges
Current research suggests significant gaps in "production-grade" attacks:
*   **Batch Size Scaling:** While optimization attacks often fail at batch sizes $>8$, generative methods like **GLAD** have reached batch size 256 [6].
*   **Practicability:** Many attacks assume the malicious actor can access the global model at the start of training (early stages), where gradients are most informative [12, 35].
*   **Secure Aggregation:** Attacks are often thwarted by cryptographic secure aggregation, but **VFL** (Vertical Federated Learning) remains highly vulnerable during the inference/prediction phase where intermediate features are exchanged [4, 22].
*   **Reliability:** DLG-based methods exhibit high variability; identical runs with different random seeds can produce vastly different reconstruction qualities [29] (Fallatah et al., 2025).

### Q2: compare defenses against data poisoning in federated learning: robust aggregation vs anomaly detection vs differential privacy

#### react — 31.36s · 142 citations

In Federated Learning (FL), data poisoning and its variant, model poisoning (Byzantine attacks), exploit the decentralization of the training process to inject malicious updates into the global model. Defenses generally fall into three categories: **Robust Aggregation**, **Anomaly Detection**, and **Differential Privacy (DP)**. Each operates on different mathematical assumptions and historical observations of client behavior, leading to distinct trade-offs in security, utility, and privacy.

### 1. Introduction to Data Poisoning in FL
Data poisoning involves manipulating local training data (e.g., label flipping or feature triggers), while model poisoning allows an adversary to send arbitrary malicious gradients [28] (Jalal Uddin et al., 2026). In FL, the server cannot inspect raw data, making it difficult to distinguish between **malicious updates** and **benign heterogeneity** (non-IID data) [137] (Li et al., 2023).

### 2. Robust Aggregation: Byzantine-Resilient Mean Estimators
Robust aggregation shifts the server’s role from a simple average (FedAvg) to a robust statistician. These methods assume that the majority of clients are honest and that malicious updates will appear as statistical outliers in the parameter space.

*   **Common Mechanisms:**
    *   **Krum & Multi-Krum:** Selects the update(s) with the minimum sum of squared distances to their nearest neighbors [17] (Saha et al., 2025).
    *   **Trimmed Mean & Median:** Coordinate-wise estimators that remove the $k$ most extreme values before averaging, mitigating the impact of large-scale gradient scaling attacks [137] (Li et al., 2023).
    *   **Bulyan:** A hybrid typically combining Multi-Krum and Trimmed Mean to provide stronger protection against "colluding" attackers [20] (Mavani et al., 2025).
*   **Strengths:** Proven resilience against specific Byzantine faults where the attacker’s budget is bounded (typically $<50\%$) [24] (Alharbi, 2025).
*   **Weaknesses:** Performance often degrades severely under **non-IID data**, where legitimate local updates from heterogeneous environments are misclassified as malicious, leading to significant utility loss [137] (Li et al., 2023).

### 3. Anomaly Detection: Predictive Filtering
Anomaly detection moves beyond static statistics to active modeling of "benign" behavior using historical trajectories, latent representations, or side information.

*   **Mechanisms:**
    *   **Clustering (e.g., DBSCAN, HDBSCAN):** Groups updates based on similarity; small or isolated clusters are discarded [15] (Sun et al., 2025).
    *   **Deep Learning Models (AE/VAE):** Models like Autoencoders (AE) or Variational Autoencoders (VAE) learn a latent representation of benign updates. Updates with high reconstruction errors are flagged as poisoned [43] (Krishna et al., 2025).
    *   **Trust-Aware Systems:** Use reputation scores or "proof of training" (loss trajectories) to weight client contributions over time [82] (Zhang et al., 2025).
*   **Trade-offs:** These methods are better at handling non-IID data by adaptive weighting but may introduce higher **computational overhead** and latency [107] (Karami et al., 2025).

### 4. Differential Privacy: Noise as a Deterrent
Differential Privacy (DP) was originally a privacy mechanism, but it acts as a defense by clipping and noising updates, which limits the sensitivity of the global model to any single client’s contribution [65] (Naseri et al., 2020).

*   **Backdoor Attenuation:** DP can effectively "wash out" the strong signal of a targeted backdoor attack, though it often requires high noise levels that destroy model utility [70] (Li et al., 2026).
*   **Utility-Security Tension:** Recent studies suggest a paradoxical "privacy-security gap": DP can actually **cloak** subtle malicious updates by making them indistinguishable from the added noise, allowing stealthy backdoors to persist longer [70] (Li et al., 2026).
*   **Adaptive Strategies:** New frameworks like **Joint-DP-FL** and **LaDP** (Layer-wise Adaptive DP) attempt to mitigate utility loss by dynamically adjusting noise based on the sensitivity of individual layers [61] (Yang et al., 2026), [73] (Li et al., 2026).

### 5. Comparative Analysis Table

| Defense Category | Threat Model | Utility Impact | Privacy Guarantee | Primary Weakness |
| :--- | :--- | :--- | :--- | :--- |
| **Robust Aggregation** | $f < 0.5$ malicious; Model poisoning | Moderate to High (esp. non-IID) | None (without DP) | Fails under high heterogeneity [137]. |
| **Anomaly Detection** | Targeted/Backdoor; Adaptive attackers | Low (Adaptive) | None | Sensitive to "camouflage" attacks [71]. |
| **Differential Privacy**| Membership/Attribute inference; stealthy backdoors | High (Noise injection) | Strong Theoretical $(\epsilon, \delta)$ | Masking effect can hide backdoors [70]. |

### 6. Open Challenges and Hybrid Directions
Modern research is converging on **multi-layer defenses** to solve the individual failures of each method:
*   **Privacy-Security Compatibility:** Using Homomorphic Encryption (HE) with anomaly detection (e.g., **BPFLH**) allows a server to filter malicious updates without ever seeing the plaintext gradients, bridging the gap between privacy and security [112] (Zhu et al., 2026).
*   **Non-IID Robustness:** Hybrid frameworks like **FedGuard** combine loss trajectory verification with anomaly detection to distinguish "unusual but honest" clients from attackers [82] (Zhang et al., 2025).
*   **Proactive Probing:** Newer "Active Defense" mechanisms like **SpecShield** use server-side perturbations to elicit distinctive response patterns from clients, moving away from purely passive observation [134] (Hu et al., 2026).

#### compiler — 29.2s · 195 citations

The following analysis compares three primary defense strategies against data poisoning in Federated Learning (FL): **Robust Aggregation**, **Anomaly Detection**, and **Differential Privacy (DP)**. These defenses aim to mitigate the impact of malicious clients who submit "poisoned" updates to degrade model accuracy or inject backdoors.

### 1. Introduction to the FL Poisoning Threat Model
Federated Learning is vulnerable to participants who manipulate local training to corrupt the global model. Threat models typically involve:
*   **Data Poisoning:** Manipulating local training data (e.g., label flipping) [35].
*   **Model Poisoning:** Directly altering the weights or gradients sent to the server [1].
*   **Byzantine Clients:** General adversarial behavior where nodes send arbitrary updates [5].
*   **Adaptive/Sybil Attacks:** Sophisticated attackers who simulate a large group of clients or adapt their updates to bypass specific known defenses [17, 24].

### 2. Robust Aggregation: Statistical Resilience to Outliers
Robust aggregation functions replace the standard Federated Averaging (FedAvg) with statistically resilient estimators.

*   **Distance-based Aggregators:** **Krum** and **Multi-Krum** select updates that are closest to their neighbors in Euclidean space, effectively excluding outliers [1, 22].
*   **Coordinate-wise Aggregators:** **Median** and **Trimmed Mean** process each dimension of the model update independently. Trimmed Mean removes the largest and smallest values before averaging [3, 11].
*   **Median-based variants:** New mechanisms like **Weighted Median Aggregation (WMA)** [3] and **FedMedian** [36] combine distance-based weighting with median aggregation to improve resilience against Byzantine attacks, achieving up to 85% accuracy under attack conditions [3].

**Weakness:** These methods often assume a specific fraction of malicious clients (e.g., $<50\%$) and can struggle with non-IID (heterogeneous) data, where honest updates may appear as statistical outliers [31, 37].

### 3. Anomaly Detection: Identifying Malicious Model Updates
Anomaly detection focuses on identifying and filtering out malicious clients before aggregation, often using historical behavior or sophisticated statistical modeling.

*   **Geometric and Spectral Analysis:** **SpectralKrum** fusses spectral subspace estimation with geometric selection, assuming benign updates concentrate near a low-dimensional manifold [14]. **FedLAD** uses linear algebra optimization to identify independent linear combinations, filtering out redundant Sybil updates [24].
*   **Distributional Modeling:** **WeiDetect** uses the Weibull distribution to characterize gradient deviations, distinguishing benign heterogeneity from malicious updates [8]. **FLIFRA** utilizes **Isolation Forests (iForest)** for client-side anomaly detection paired with reputation-based weighting [20].
*   **Hybrid Reputation Systems:** **HRA (Hybrid Reputation Aggregation)** combines geometric anomaly detection with momentum-based reputation tracking to penalize unreliable clients over time [10]. **FedChallenger** uses a zero-trust challenge-response layer followed by Trimmed-Mean based on Median Absolute Deviation (MAD) [11].

### 4. Differential Privacy: Obfuscating Poisoning via Noise
Differential Privacy (DP) is primarily a privacy tool but serves as a defense by adding stochastic noise that can "mask" the specific perturbations introduced by poisoning.

*   **Trade-off Complexity:** DP-based defenses like **DP-CAKA** [5] and **RFLP** [7] add noise to local gradients. While this protects against information leakage, it often degrades model accuracy. **DP-CAKA** improves accuracy by 7.4% over Krum by carefully selecting optimal local gradients to aggregate despite the noise [5]. 
*   **Adaptive Noise Scheduling:** Some frameworks use exponential decay for noise variance (e.g., $\sigma _{r} = 0.30\exp (-0.01\,r)$) to balance early-stage robustness with late-stage convergence [33].
*   **Vulnerability to Adaptive Attacks:** Recent research shows that DP-FL protocols remain vulnerable to model poisoning tailored to maximize global training loss while staying within the privacy budget's noise constraints [15].

### 5. Comparative Analysis: Utility vs. Robustness vs. Privacy

| Defense Category | Primary Threat Model | Utility Impact | Privacy Guarantee | Computational Overhead |
| :--- | :--- | :--- | :--- | :--- |
| **Robust Aggregation** | Model Poisoning / Byzantine | Moderate (high in non-IID) | None (unless encrypted [7]) | Low ($O(N^2 \cdot D)$ for Krum [22]) |
| **Anomaly Detection** | Data Poisoning / Sybils | Low (high detection rate) | None | Moderate (requires historical tracking) |
| **Differential Privacy**| Data Leakage / Poisoning | High (accuracy loss) | Formal $(\epsilon, \delta)$ guarantee | Low (local noise addition) |

**Synthesis of Performance:**
Research indicates no single defense is universally optimal. **FedStrategist** [6] and **TARS** [19] use meta-learning and reinforcement learning to dynamically select the best defense based on real-time diagnostic metrics. For example, TARS achieves 97.7% accuracy on MNIST with 20% Byzantine clients by adaptively switching rules [19].

### 6. Open Challenges and Future Directions
*   **The Non-IID "Fairness" Gap:** Robust aggregators often misclassify benign clients with unique local data (non-IID) as malicious [31]. This creates an ethical concern in sectors like healthcare, where minority data sources might be excluded, harming model fairness [32].
*   **Adaptive Adversaries:** Attackers who "steer" their updates to stay within the thresholds of Krum or Trimmed Mean (e.g., DDA attacks) can still bypass most defenses [17, 27].
*   **High-Dimensionality:** As models reach billions of parameters, geometric-median methods become computationally prohibitive. New "sketched" methods like **Spectral Sentinel** seek to use random matrix theory to maintain scalability for models up to 1.5B parameters [23].
*   **Privacy-Robustness Conflict:** Distinguishing benign from poisoned gradients is difficult when updates are masked by cryptographic protocols or DP noise [38]. Hybrid frameworks like **RankFL** attempt to perform sorting and filtering directly on ciphertexts to bridge this gap [38].

### Q3: survey client-selection strategies in federated learning

#### react — 32.71s · 194 citations

This survey reviews client-selection strategies in Federated Learning (FL), focusing on optimizing convergence speed, model fairness, and resource efficiency under heterogeneous conditions.

### 1. Introduction to the Client Selection Problem
Standard Federated Learning (e.g., FedAvg) typically employs random client selection, which is suboptimal in real-world scenarios due to **statistical heterogeneity** (Non-IID data) and **system heterogeneity** (varying hardware, battery, and connectivity) [4, 10]. Poor selection leads to "stragglers" (slow devices) that bottleneck training, or "biased models" that fail to generalize to underrepresented data distributions [10, 82]. 

### 2. Random Selection & Baselines
The **FedAvg** baseline remains a standard for its simplicity, yet it suffers from wide performance gaps in heterogeneous networks [82]. **Power-of-Choice (PoC)** [145] (Cho et al., 2020) is a seminal baseline that biases selection toward clients with higher local loss, theoretically and empirically accelerating convergence by up to $3\times$ while enabling a tunable trade-off between speed and bias [145].

### 3. Efficiency-Driven Selection (Straggler Mitigation)
To prevent slow clients from delaying model aggregation, several strategies optimize for "wall-clock" time:
*   **Latency-Aware Scheduling:** **LESSON** allows clients to participate at different frequencies, with faster clients contributing more often to mitigate the straggler effect [98]. Similarly, **MACS** uses mobility prediction and resource evaluation to assess eligibility based on predicted latencies [28].
*   **Asynchronous Frameworks:** **Polaris** uses a geometric optimization perspective to handle staleness and heterogeneity in asynchronous FL, outperforming synchronous baselines in wall-clock time [150].
*   **Communication-Specific Optimization:** Over-the-air (OTA) FL strategies like **SEC-OMPFL** use compressed sensing to identify correlated model parameters, reducing communication overhead by nearly 40% compared to typical importance-based methods [40].

### 4. Data-Driven Selection (Importance Sampling & Convergence)
These strategies prioritize clients whose data is most "informative" for the global model:
*   **Loss-Based Importance:** Methods following the **Oort** philosophy prioritize clients with high training loss and system utility [25, 171]. **FedCLF** refines this by using "calibrated loss" to adjust sampling frequencies dynamically [180].
*   **Active Learning (AL):** **ACFL** and **ALFL** apply active learning metrics—such as uncertainty sampling or entropy—at the cluster or client level to select the most informative data updates, reducing convergence rounds by up to 44% [14, 39, 146].
*   **Correlation & Diversity:** **FedCorr** models loss correlations between clients using a Gaussian Process to select a subset that maximizes the reduction in expected global loss [137]. **FedDiverse** specifically promotes collaboration between clients with complementary data distributions to manage imbalance [147].

### 5. Fairness and Incentive-Aware Selection
A major debate involves the trade-off between selecting high-performing clients for speed and maintaining representation fairness [10, 52]:
*   **Equitable Opportunity:** **FairEquityFL** introduces a "sampling equalizer" to ensure all clients have an equitable opportunity to participate, regardless of their hardware [163]. **FairFedDRL** uses Deep Reinforcement Learning with Jain’s fairness index to balance selection frequency with diversity [67].
*   **Preference & Incentive:** Mechanisms like **SBRO-FL** integrate reputation modeling with dynamic bidding, ensuring that clients are compensated fairly for high-quality data contributions [193]. **JSAM** optimizes joint selection and privacy compensation, revealing that privacy-tolerant clients should be prioritized to maximize budget efficiency [99].

### 6. Resource-Constrained Selection (Communication & Energy)
Selection for IoT and edge environments must account for battery and bandwidth limits:
*   **Energy-Awareness:** **FedLE** extends the lifespan of edge IoT networks by reducing the selection probability of low-battery clients [19]. **RBPS** uses a game-theoretic approach to compute a "payoff" based on battery, privacy needs, and model accuracy [32].
*   **Joint Optimization:** **FedCG** and **FedHSC** jointly optimize client selection and gradient compression ratios to meet strict communication delay requirements [45, 185]. **FedAECS** balances energy efficiency with defense against poisoning attacks [105].

### 7. Summary Comparison of Strategies

| Strategy | Selection Criterion | Primary Goal | Heterogeneity Handled | Complexity |
| :--- | :--- | :--- | :--- | :--- |
| **FedAvg** [4] | Uniform Random | Baseline | None | Low |
| **Power-of-Choice** [145] | Highest Local Loss | Convergence Speed | Statistical | Low |
| **Oort** [25] | Loss + System Utility | Efficiency / Speed | Joint (Data + System) | Moderate |
| **FedCorr** [137] | Loss Correlation (GP) | Fast Convergence | Statistical | High |
| **FedLE** [19] | Battery + Similarity | Network Lifespan | System (Energy) | Moderate |
| **FairFedCS** [52] | Reputation + History | Fairness | Statistical | Moderate |
| **FedGCS** [125] | Generative Scores | Multi-objective | Joint (Data + System + Energy) | High |

### 8. Future Directions & Open Challenges
*   **Scalability of Multi-Criteria Selection:** Systems like **SecureFedPROM** [18] and **FedPROM** [114] utilize PROMETHEE (multi-criteria decision making), but their scalability in million-device networks remains a question.
*   **Green Federated Learning:** Integrating carbon-intensity data into selection (e.g., **Green FL** [76]) is an emerging field that balances model accuracy with actual environmental impact [13, 76].
*   **Privacy-Fairness Tensions:** Future work is needed to reconcile differential privacy (which adds noise) with fairness interventions (which require clear data signals for bias correction) [51, 78].

#### compiler — 51.16s · 195 citations

The problem of client selection in Federated Learning (FL) is a critical optimization challenge that determines the efficiency, security, and fairness of distributed model training. While traditional FL (e.g., FedAvg) often assumes participation from all clients or a random subset, heterogeneous data and limited device resources (battery, bandwidth, compute) make intelligent selection essential for practical deployment [1, Baker & Kashmola 2025].

### 1. Taxonomy of Client Selection Strategies

The current landscape of selection strategies can be categorized by their primary optimization objective:

| Strategy Class | Selection Criterion | Primary Benefit | Complexity | Non-IID Robustness |
| :--- | :--- | :--- | :--- | :--- |
| **Random** | Uniform probability | Low overhead | Very Low | Low (Model drift) |
| **Resource-Aware** | Power, latency, bandwidth | Energy efficiency | Moderate | Variable |
| **Data-Driven** | Loss, gradient similarity | Faster convergence | High | High |
| **Fairness-Based** | Participation history | Equitable outcomes | Moderate | High |
| **Security-Aware** | Reliability, reputation | Attack resilience | High | Moderate |

---

### 2. Random and Static Selection Baselines
Basic strategies like **Random Sampling** (used in FedAvg) provide a simple baseline but often lead to suboptimal performance in heterogeneous environments [Baker & Kashmola 2025]. Random selection fails to account for "stragglers" (slow devices) or the statistical value of local data, often resulting in slower wall-clock convergence and potential accuracy degradation when data is non-IID [1, FedCLF 2025].

---

### 3. Resource-Aware Selection (Communication & Energy)
To mitigate the "communication bottleneck" in wireless FL, researchers focus on joint orchestration of network and compute resources:
*   **Energy & Latency Optimization:** Approaches like **HEPS-ML** and **HEPS-SCA** use supervised and metaheuristic algorithms to select clients based on battery levels and computational resources, reporting 65%–80% energy savings [Trindade & Fonseca 2026].
*   **Infrastructure-Assisted:** Utilizing Software-Defined Networking (SDN) controllers allows the server to consider end-to-end delays and programmable network states to improve selection efficiency [Mahmod et al. 2025].
*   **Joint Power Allocation:** Frameworks like **Clipper** solve stochastic network optimization problems using Lyapunov-based solutions to balance power allocation with client sampling under time-varying wireless channels [Xu et al. 2024].

---

### 4. Data-Driven & Importance Sampling Strategies
These methods select participants based on the "informativeness" of their local data to accelerate global model convergence:
*   **Stochastic & Probabilistic Tools:** **FL-DP3S** utilizes Determinantal Point Process (DPP) sampling to diversify the training dataset in each round while maintaining privacy [Zhang et al. 2023]. Similarly, **PECO** adaptively assigns selection probabilities based on a client's contribution to a small validation set [Yang et al. 2025].
*   **Similarity-Based Filtering:** In decentralized settings or unlabeled data scenarios, frameworks like **DFLStar** and **MosaicUFL** use cosine similarity of model weights or last-layer similarity to select informative neighbors, improving accuracy by up to 10.84% over random baselines [Soltani et al. 2024, Yang et al. 2026].
*   **Calibrated Feedback:** **FedCLF** introduces calibrated loss as a utility metric paired with a feedback control loop to adjust sampling frequency, specifically tailored for heterogeneous Internet of Vehicles (IoV) networks [Wijethilake et al. 2025].

---

### 5. Fairness and Incentive-Aware Selection
Standard optimization often ignores the "fairness" of the resulting model across different subgroups:
*   **Equitable Participation:** **FairEquityFL** employs a "sampling equalizer" module to ensure all clients have an equitable opportunity to participate, which is crucial in dynamic environments like IoV [Islam et al. 2025].
*   **Submodular Maximization:** Strategies such as **SUBTRUNC** and **UNIONFL** reformulate selection as a submodular maximization problem to ensure client dissimilarity is minimized, leading to more balanced global models [Jiménez et al. 2024].
*   **Incentive Mechanisms:** Since clients may be reluctant to share resources, [2] (Wu et al. 2024) proposes a **Stackelberg game** model combined with importance sampling to provide financial or utility-based offers that motivate participation.

---

### 6. Security Implications of Selection
Client selection is a double-edged sword that can both mitigate and enable attacks:
*   **Reputation-Based Defense:** **RepuFL** and **Reputation-Aware** systems track historical accuracy and behavioral consistency to filter out malicious actors [Sagar & Mahmood 2025, HaghighiFard & Coleri 2024].
*   **Vulnerability to Forgery:** Selection processes can be a target; the **AirTrojan** attack demonstrates that malicious clients can manipulate Channel State Information (CSI) to increase their selection probability, facilitating model poisoning [Lyu et al. 2024].
*   **Adversarial Server Protection:** **Lotto** uses verifiable randomness to prevent an *adversarial server* from strategically selecting only compromised clients to undermine secure aggregation [Jiang et al. 2024].

---

### 7. Future Directions and Open Challenges
Current research points toward several emerging trends:
*   **Multi-Model FL (MMFL):** Jointly selecting participants and learning topologies for multiple concurrent FL models to improve resource utilization in edge clouds [Wei et al. 2024, Zhang et al. 2025].
*   **Carbon-Awareness:** The introduction of "Eco-Private" learning (e.g., **FedEPL+**) which uses MAB schedulers to match training rounds with low-carbon energy windows [Ricon et al. 2026].
*   **Bridging Security & Selection:** Integrated frameworks like **Grace** attempt to resolve the conflict between traditional selection and backdoor defenses through combinational class representations [Zhang et al. 2025].

### Q4: what's the state of the art on communication-efficient federated learning, and what open problems do recent papers point to?

#### react — 30.13s · 40 citations

The state of the art in communication-efficient Federated Learning (FL) between 2022 and 2025 has transitioned from simple compression to **adaptive, multi-modal optimization**. Researchers are increasingly focusing on the interplay between non-IID (non-independent and identically distributed) data, edge heterogeneity, and the "staleness" effect in asynchronous systems.

### 1. Introduction to the Communication Bottleneck
The primary bottleneck in FL remains the high-dimensional exchange of model updates between the server and potentially thousands of clients. Recent work identifies that as models grow more complex, the cost of communicating gradients [14] and even metadata (like sparse masks) [13] can exceed the benefits of collaborative training. The state-of-the-art approach to this is no longer just "reduction" but "joint optimization," where compute, communication, and model accuracy are balanced in real-time [2, 10].

### 2. Model Compression & Quantization
Modern techniques have moved beyond basic 8-bit quantization to **1-bit adaptive quantization** and **shared sparse masks**.
*   **Joint Sparsification & Quantization:** New frameworks like **FedSparQ** [8] and **FedSQ** [3] combine adaptive thresholds for sparsification with low-precision quantization. Notably, FedSQ achieves up to **97.98% compression** without significant accuracy loss by using error compensation to balance parameters between rounds [3].
*   **Layer-Wise Adaptation:** Researchers have found that "one size fits all" quantization is inefficient. **QD-Compressor** uses layer-based local-sensitive quantization that adapts to the specific value distribution and entropy of each layer, achieving 11x–15x higher compression ratios for residual models [14].
*   **Bit Freezing:** **FedBiF** [20] introduces a "bit-by-bit" update strategy where clients update only a single bit of a multi-bit parameter representation per round, maintaining high precision with the equivalent of 1-bit-per-parameter uplink.

### 3. Local Update & Momentum Methods
Standard FedAvg is being replaced by adaptive optimizers that handle "heavy-tailed noise" in non-IID settings.
*   **Sketched Adaptive Methods:** **SAFL** (Sketched Adaptive Federated Learning) [5] uses sketching techniques (like CountSketch) with adaptive optimizers (Adam). It provides theoretical convergence guarantees where communication cost depends only logarithmically on the model dimension, rather than linearly.
*   **Sparse Momentum:** **FedAdam-SSM** [6] reduces the overhead of transmitting first and second moment estimates by using a **Shared Sparse Mask (SSM)**, ensuring that only the most critical updates are exchanged, outperforming quantized baselines by 14.5% in accuracy.

### 4. Asynchronous & Peer-to-Peer Topologies
To address the "straggler" problem (slow devices), research has shifted toward asynchronous and decentralized peer-to-peer (P2P) learning.
*   **Asynchronous Convergence:** Algorithms like **FedFa** [33] and **AREA** [31] eliminate the global synchronization barrier entirely. **AREA** corrects the bias induced by uneven participation without requiring prior knowledge of client latencies, achieving optimal convergence rates in non-convex settings [31].
*   **Decentralized (P2P) Efficiency:** **AsyDFL** [27] and **YOGA** [40] remove the central server. **YOGA** adaptively performs layer-wise aggregation based on learning speed and peer status, reducing communication costs by 45% while providing up to 3.5x speedup on physical devices [40].

### 5. Hardware-Aware & Over-the-Air (OtA) FL
A significant 2024-2025 trend is **Over-the-Air Computation**, where the wireless channel itself performs the aggregation through simultaneous transmissions.
*   **1-Bit OtA Aggregation:** Recent schemes like **SOBAA** [1] and **EFOBDA** [9] use one-bit analog/digital aggregation. By integrating power control with error-feedback, these methods characterize a strict trade-off between wireless channel fading and learning performance, accelerating convergence even in complex datasets [1].

### 6. Comparison Table of State-of-the-Art Methods

| Method Category | Key Technique | Comm. Reduction | Impact on Accuracy | Primary Constraint |
| :--- | :--- | :--- | :--- | :--- |
| **Quantization** | **FedBiF** [20] | Extreme (~1 bpp uplink) | High accuracy (FedAvg parity) | Requires multi-bit frozen state |
| **Sparsity** | **FedSQ** [3] | **97.98%** | +25% improvement (non-IID) | Parameter reuse overhead |
| **Optimizers** | **SAFL** [5] | Logarithmic dim scaling | Competitive with SOTA | Non-IID noise sensitivity |
| **Async FL** | **FedFa** [33] | 6x speedup (time) | Retains high accuracy | Buffer management on server |
| **Decentralized**| **YOGA** [40] | 45% Reduction | No performance sacrifice | Peer discovery / P2P bandwidth |

### 7. Open Problems & Future Directions
Recent papers [4, 7, 11] point to several unresolved challenges:
1.  **The Staleness Effect vs. High Sparsity:** While error correction helps, pushing sparsity to extreme levels (e.g., >99%) often leads to "staleness" where local updates become irrelevant to the global model before they are ever transmitted [4].
2.  **Compatibility with Secure Aggregation (SA):** Many compression techniques (like Top-K sparsity) are incompatible with standard SA protocols because the server cannot find the "top" updates without looking at individual client data. Developing "privacy-preserving compression" remains a major gap [34].
3.  **Cross-Layer Error Propagation:** In deep networks, quantization errors in early layers can magnify in later layers. Modern techniques like **QAFeL** attempt to hide this error in "hidden states" [26], but the optimal balance for non-IID data remains theoretically elusive.
4.  **Hardware-Algorithm Co-design:** Most simulations assume uniform energy costs, but real-world "joint optimization" [10] shows that the energy spent on aggressive compression can sometimes exceed the energy saved by reduced transmission.

#### compiler — 39.86s · 213 citations

Recent research through 2024 and 2025 emphasizes that the primary bottleneck in Federated Learning (FL) is the communication overhead caused by the frequent exchange of large model updates between decentralized devices and a central server [5, 7, 32].

### 1. Introduction to the Communication Bottleneck
In large-scale distributed deep learning, communication efficiency is often the limiting factor for high performance [3]. As models grow into the realm of Foundation Models (FMs), training full models on clients becomes infeasible due to limited bandwidth and energy resources [2, 4]. The mismatch between the computational capabilities of edge devices and the high latency of wireless channels necessitates strategies that reduce the volume or frequency of transmitted data without compromising model convergence [10, 11].

### 2. Model Compression & Quantization Techniques
State-of-the-art (SOTA) compression methods focus on reducing the size of each communication round's payload.
*   **Coded Federated Learning:** This approach introduces redundancy via coding to address "stragglers" (slow nodes) and identify multicast opportunities, balancing a trade-off between computation and communication costs [1].
*   **Knowledge Distillation (KD):** KD has emerged as a robust solution for communication efficiency by having clients and servers exchange lightweight "logits" (model outputs) rather than full model weights [18].
*   **Adaptive Compression:** Novel frameworks like **AWC-FedAvg** (Adaptive Weight Compression) provide client-specific compression rates based on the local data distribution (non-IID) and network conditions, optimizing the bandwidth-to-accuracy trade-off [8].
*   **Secure Aggregation Efficiency:** Newer protocols like **Fluent** reduce communication rounds to just two in the collection phase by reusing secret shares across iterations, improving communication overhead by at least 25% for normal clients [12].

### 3. Local Update & Adaptive Aggregation Strategies
Rather than communicating after every training step, SOTA methods optimize the frequency and timing of updates.
*   **Parameter-Efficient Fine-Tuning (PEFT):** For large-scale models, FL focuses on PEFT rather than full model training, significantly reducing the number of trainable parameters transmitted between nodes [2].
*   **Drift Control:** Algorithms like **BN-SCAFFOLD** address the "client drift" caused by heterogeneous data. By extending drift correction to Batch Normalization statistics, it achieves high accuracy without the high linear communication costs associated with previous methods like FedTAN [24].
*   **Deep Reinforcement Learning (DRL):** DRL is increasingly used to autonomously manage aggregation policies and model offloading, allowing systems to self-organize based on real-time network states [9].

### 4. Client Selection & Scheduling for Efficiency
Efficiency is also gained by being selective about *which* participants communicate.
*   **Resource-Aware Selection:** Modern strategies prioritize clients based on their energy levels and channel quality to avoid wasted communication rounds [4, 11].
*   **Selective Agent Communication:** In Multi-Agent Federated Reinforcement Learning (MA-FRL), communication efficiency is achieved by identifying critical agents for selective communication rather than all-to-all broadcasting [29].

### 5. SOTA Performance Comparison
Based on recent surveys and empirical evaluations [8, 12, 18, 24, 30], the following table illustrates the trade-offs in current communication-efficient methodologies:

| Method | Optimization Type | Compression Ratio | Accuracy Impact | Key Constraint |
| :--- | :--- | :--- | :--- | :--- |
| **AWC-FedAvg** [8] | Adaptive Quantization | High (Adaptive) | Minimal | Requires non-IID data estimation |
| **Fluent** [12] | Secure Aggregation | 25% Reduction | None | Marginal increase in server CPU |
| **KD-based FL** [18] | Knowledge Distillation | Very High | Variable | Requires public dataset or logit pool |
| **BN-SCAFFOLD** [24]| Variance Reduction | Moderate | Positive | Complexity increases with depth |
| **PEFT in FL** [2] | Sparsity / Fine-tuning | >90% | Task-specific | Primarily for Foundation Models |

### 6. Open Problems & Future Directions
Recent literature from 2024 identifies several remaining hurdles in achieving communication efficiency:

*   **Interplay of Privacy and Efficiency:** Many communication-efficient techniques (like quantization) can conflict with privacy techniques (like Differential Privacy or Homomorphic Encryption). Finding a "smooth balance" that provides provable privacy with minimal bandwidth is a primary open challenge [8, 13, 32].
*   **Theoretical Lower Bounds:** While empirical progress is swift, there is a lack of unified theoretical frameworks that establish fundamental lower bounds for communication complexity in the presence of extreme data and hardware heterogeneity [3, 24].
*   **Foundation Model Readiness:** Evaluating generative models and FMs in a federated setting remains difficult because current FL frameworks are often optimized for small models; how to efficiently fine-tune billion-parameter models over constrained IoT links is an active research area [2, 5].
*   **Decentralized Coordination (Swarm Learning):** Moving away from a central server to a peer-to-peer "Swarm Learning" model (using blockchain) solves the single-point-of-failure issue but introduces massive new communication and energy overheads for consensus protocols [36, 37].
*   **Dynamic Environments:** Most current algorithms assume relatively static client participation. Handling high-mobility scenarios (like V2X) where nodes join and leave unpredictably remains an open scheduling problem [19, 20].

### Q5: highly-cited (>100) federated learning privacy papers from top venues since 2022

#### react — 25.0s · 1 citations

The landscape of privacy-preserving federated learning (FL) since 2022 has been defined by the pursuit of the "Privacy-Utility-Efficiency" trilemma. Recent high-impact research focuses on mitigating the vulnerabilities of "vanilla" FL—specifically gradient leakage and poisoning attacks—through the integration of Differential Privacy (DP), Secure Multi-Party Computation (SMPC), and Trusted Execution Environments (TEE).

### 1. High-Impact Landscape (2022-2025)
Research in this period has moved beyond basic privacy guarantees to address **auditable and verifiable systems**. Influential work such as [1] (Yazdinejad et al., 2024) emphasizes that "privacy-preserving" is no longer enough; systems must also be *auditable* to ensure fairness and transparency in sensitive sectors like healthcare.

### 2. Differential Privacy (DP) Innovations
DP remains the gold standard for formal privacy guarantees ($\epsilon, \delta$). Recent advances focus on **Adaptive DP** and **Hybrid DP**.
*   **Local DP (LDP) vs. Central DP:** While LDP offers stronger protection by perturbing data before it leaves the client, it often suffers from excessive noise that degrades accuracy [10] (Hussain et al., 2025). 
*   **Adaptive Budgeting:** High-impact papers now frequently use adaptive noise injection where the privacy budget is dynamically allocated based on the importance of the gradient update to maintain a relative utility above 97% under strict budgets [21] (Ramana et al., 2025).

### 3. SMPC & Cryptographic Advances
SMPC and Homomorphic Encryption (HE) provide "zero-noise" privacy by allowing computations on encrypted data.
*   **Secret Sharing:** New frameworks like *FedShare* utilize additive secret sharing to achieve 557% faster execution compared to previous state-of-the-art cryptographic solutions while maintaining zero accuracy loss [2] (Khojir et al., 2023).
*   **Multi-Key HE:** There is an emerging trend toward multi-key HE that allows heterogeneous clients to participate without a single shared key, though this typically incurs a performance penalty of ~20% in execution time [16] (Haripriya et al., 2025).

### 4. Trusted Execution Environments (TEE) in FL
TEEs (e.g., Intel SGX) are being deployed on the server-side to resolve the utility gaps of DP.
*   **Oblivious Aggregation:** Research such as [8] (Kato et al., 2022) identifies a critical vulnerability where memory access patterns in TEEs can leak sensitive information when gradients are sparsified for efficiency. They propose "oblivious" aggregation to mask these patterns.
*   **Hardware-Assisted Health-Fed:** TEEs are increasingly combined with blockchain for tamper-resistant identity management and verifiable model updates [9] (Zhu et al., 2023).

### 5. Privacy-Utility Trade-off Analysis
Recent benchmarks illustrate a clear hierarchy of trade-offs:
*   **HE/SMPC:** Highest accuracy (comparable to non-private FedAvg) but highest communication/computation overhead [26] (Jain et al., 2025).
*   **DP:** Lowest overhead but significant accuracy drops when the privacy budget $\epsilon$ is small (e.g., $\epsilon < 1$).
*   **TEE:** Mid-range trade-off, offering ~90% accuracy with less than 10% overhead, though reliant on trust in hardware manufacturers [3] (Sharma et al., 2025).

### 6. Emerging Threats & Future Frontiers
*   **Sybil & Reconstruction Attacks:** Even "hardened" FL (DP + Secure Aggregation) is vulnerable to malicious servers that introduce Sybil devices to isolate and reconstruct individual user data [28] (Boenisch et al., 2023).
*   **Future Directions:** The frontier is shifting toward **Zero-Trust (ZT) Federated Learning**, which assumes no participant (including the server) is inherently trusted, using zero-knowledge proofs to verify model integrity without seeing the data [11] (Li et al., 2025).

### Summary Table of High-Impact Papers

| Paper | Mechanism | Threat Model | Citations | Key Contribution |
| :--- | :--- | :--- | :--- | :--- |
| **AP2FL** [1] | TEE + Personalized FL | Malicious Clients/Servers | 107 | First auditable framework for healthcare FL. |
| **Boenisch et al.** [28] | DP + SA (Analysis) | Malicious Server (Sybil) | 35 | Proved that Sybil attacks can bypass DP/SA. |
| **Olive** [8] | TEE (Oblivious) | Side-channel (Memory) | 17 | Fixed memory leakage in sparsified TEE-FL. |
| **FedShare** [2] | Additive Secret Sharing | Honest-but-curious | 16 | 5x speedup over state-of-the-art SMPC. |
| **ZTFed** [11] | ZK-Proofs + DP | Zero-Trust / Adversarial | 6 | Verifiable privacy without a trusted server. |

*Note: Citations for very recent (2024-2025) papers may be lower but represent the current technical frontier.*

#### compiler — 41.96s · 12 citations

Based on the provided research papers from top-tier venues (such as the Conference on Neural Information Processing Systems) published since 2022, the following synthesis highlights high-impact works and emerging trends in privacy-preserving federated learning (FL). 

Special attention is given to **FedDPA [1]**, the only paper in the provided set explicitly crossing the 100-citation threshold, while other highly cited works (60–95 citations) are included to provide a comprehensive view of the current state of the art in Differential Privacy and Secure Aggregation.

### 1. High-Impact Privacy Trends (2022–2025)
The recent literature shows a shift from general-purpose privacy mechanisms toward **context-aware** and **adaptive** strategies. High-impact works are increasingly addressing the tension between privacy and the non-IID (non-independent and identically distributed) nature of decentralized data through personalization [1, 3]. There is also a significant trend toward integrating privacy with communication efficiency, ensuring that mechanisms like sketching or compression do not compromise privacy guarantees [5, 7, 11].

### 2. Differential Privacy (DP) Innovations
Differential Privacy remains the dominant paradigm for providing formal privacy guarantees in FL.
*   **Adaptive and Dynamic Mechanisms:** **FedDPA [1] (Yang et al., 2023)** introduces layer-wise Fisher information to measure parameter sensitivity. This allows for dynamic personalization while applying adaptive differential privacy constraints, specifically mitigating the convergence issues caused by standard gradient clipping in private FL.
*   **Optimal Private Operators:** Performance improvements are being achieved through matrix factorization. **Denisov et al. [9] (2022)** developed a parameter-free fixed-point algorithm for optimal matrix mechanisms in adaptive streams, leading to significant utility gains in user-level DP for FL. This is further unified in **[12] (Choquette-Choo et al., 2023)**, which uses banded matrices to support practical device participation schemas and privacy amplification.
*   **Privacy Amplification via Compression:** New theoretical frameworks demonstrate that communication constraints can actually *enhance* privacy. **Chen et al. [11] (2023)** show that when clients send only partial information (compression), privacy is amplified, allowing for optimal mean estimation with significantly fewer bits.

### 3. Secure Multi-Party Computation (SMPC) & Encryption
While DP protects against information leakage from the final model, SMPC and Homomorphic Encryption (HE) focus on securing the aggregation process itself.
*   **Efficiency Breakthroughs:** HE-based FL has historically suffered from extreme overhead. **DictPFL [27] (Xue et al., 2025)** addresses this by using a "Decompose-for-Partial-Encrypt" (DePE) module, which keeps static weights local and only encrypts an updatable lookup table. This reduces communication costs by over 400x compared to fully encrypted FL.
*   **Dual Defense Systems:** **DDFed [15] (Xu et al., 2025)** utilizes Fully Homomorphic Encryption (FHE) to reconcile the conflict between secure aggregation and anomaly detection. It allows the server to detect poisoning attacks on encrypted updates without needing access to plaintext data.

### 4. Privacy-Utility Trade-off Analysis
The core challenge in these high-impact works is the "Privacy-Utility-Communication" trilemma. 

| Paper | Privacy Mechanism | Venue | Citations | Key Contribution | Primary Trade-off |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **FedDPA [1]** | Adaptive Differential Privacy | NeurIPS 2023 | 144 | Layer-wise Fisher information for dynamic personalization. | Improved utility vs. complex local computation. |
| **Improved DP-SGD [9]** | Matrix Mechanism / DP | NeurIPS 2022 | 92 | Optimal matrix factorization for adaptive data streams. | High utility vs. sensitivity to stream order. |
| **SoteriaFL [7]** | DP + Compression | NeurIPS 2022 | 61 | Unified framework for compressed private gradients. | Comm. efficiency vs. potential utility loss from noise. |
| **Banded Matrix [12]** | Banded Matrix MF | NeurIPS 2023 | 65 | Unified approach for cross-device FL participation. | Stronger privacy vs. requires specific participation schema. |
| **FedLLM-Bench [24]** | Benchmarking (Var. DP/SMPC) | NeurIPS 2024 | 50 | Realistic testbed for private LLM instruction tuning. | Benchmark accuracy vs. computational cost. |

### 5. Open Challenges in High-Impact FL Research
Despite the success of methods like **FedDPA [1]**, several gaps remain:
1.  **Interpretability of the Privacy Budget:** There is ongoing debate regarding how to set $\epsilon$ (epsilon) in real-world deployments. As argued in **[39] (Cyffers, 2025)**, the difficulty is not in the definition of DP but in estimating context-specific risks.
2.  **Vulnerability to New Leakage Forms:** Even with noise added for DP, **[37] (Wang et al., 2022)** demonstrates that stochasticity can be exploited to extract high-fidelity vote histograms from ensemble models (PATE), potentially leaking sensitive attributes like race or gender.
3.  **Cross-Silo vs. Cross-Device DP:** Standard client-level DP is often unsuitable for cross-silo FL. **Liu et al. [3] (2022)** highlight the need for silo-specific sample-level DP, where individual silos set their own privacy targets.
4.  **Robustness vs. Privacy:** Secure aggregation often hides malicious updates, making poisoning defense difficult. While frameworks like **RFLPA [25]** and **DDFed [15]** attempt to bridge this, the computational overhead remains a hurdle for massive-scale deployment.

### 6. Reproducibility and Benchmarking
The emergence of frameworks like **pfl-research [40]** and **FedLLM-Bench [24]** indicates a community push toward reproducibility. **[40]** offers a 7-72x speedup over previous simulators, enabling the evaluation of private algorithms on more realistic, large-scale datasets, which is essential for validating the performance of DP mechanisms like those proposed in **[1]** and **[9]**.
