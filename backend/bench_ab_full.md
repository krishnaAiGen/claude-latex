# Research A/B — ReAct vs LLMCompiler (full: time · tokens · quality)

model: `deepseek/deepseek-v4-flash` · project: `f55ebe2a-b7e1-4726-a4b6-43da5d32dbba` (disposable)

| # | Query | mode | s | tok in | tok out | tok tot | LLM calls | papers | cites | judge |
|---|-------|------|--:|-------:|--------:|--------:|----------:|-------:|------:|------:|
| 1 | recent methods for gradient leakag | react | 77.7 | 14990 | 3780 | 18770 | 3 | 99 | 25 | 8 |
|  |  | compiler | 84.0 | 15654 | 6184 | 21838 | 3 | 83 | 83 | 7 |
| 2 | compare defenses against data pois | react | 66.3 | 16583 | 4045 | 20628 | 3 | 100 | 25 | 7 |
|  |  | compiler | 67.9 | 8494 | 3349 | 11843 | 3 | 29 | 29 | 8 |
| 3 | survey client-selection strategies | react | 59.9 | 9501 | 2247 | 11748 | 3 | 71 | 51 | 2 |
|  |  | compiler | 98.1 | 9519 | 4670 | 14189 | 3 | 33 | 33 | 8 |
| 4 | what's the state of the art on com | react | 73.1 | 16054 | 3266 | 19320 | 3 | 99 | 25 | None |
|  |  | compiler | 98.1 | 14926 | 7520 | 22446 | 3 | 54 | 54 | None |
| 5 | highly-cited (>100) federated lear | react | 117.9 | 12416 | 4553 | 16969 | 3 | 82 | 17 | 9 |
|  |  | compiler | 108.3 | 17823 | 6574 | 24397 | 5 | 27 | 27 | 6 |

## Totals

| mode | total s | total tokens | avg tokens/query | judge avg |
|------|--------:|-------------:|-----------------:|----------:|
| react | 394.8 | 87435 | 17487 | 6.5 |
| compiler | 456.5 | 94713 | 18942 | 7.2 |

---
## Answers

### Q1: recent methods for gradient leakage attacks in federated learning
_judge: winner **react** — Answer A provides more detailed, specific paper citations and concrete metrics, whereas Answer B, though well-structured, is more taxonomic and less grounded in specific results and quantitative claims._

#### react · 77.7s · 18770 tok · 25 cites

# Recent Methods for Gradient Leakage Attacks in Federated Learning

Based on the indexed collection of 25 papers, this analysis covers attack paradigms, specific attack methods, defense mechanisms, evaluation frameworks, and remaining gaps. The collection is moderately comprehensive for 2020–2025, though coverage of certain attack variants and defense benchmarks remains limited.

---

## 1. Attack Paradigms and Taxonomies

A systematic survey classifies gradient leakage attacks (GLAs) into **two main paradigms**, plus a newly proposed third category [6]:

| Paradigm | Description | Key Characteristic |
|----------|-------------|-------------------|
| **Optimization-based** | Defines attack as an optimization problem: minimize distance between dummy gradients and real gradients | Iterative, high-quality reconstruction, computationally expensive |
| **Analytics-based** | Formulates attack as solving multiple linear equations from gradient components | Faster, less data-hungry, but may require architectural assumptions |
| **Generation-based** (proposed) | Uses generative models to produce gradients or reconstruct training data directly | Balances efficiency and reconstruction quality [6] |

This taxonomy is widely echoed in the literature [9], which further surveys both attack and defense dimensions.

---

## 2. Specific Attack Methods

### 2.1 Optimization-Based Attacks

**Deep Leakage from Gradients (DLG) and variants.** The foundational DLG approach is extended in several directions. **DLG-FB** (Deep Leakage from Gradients with Feedback Blending) adds spatial correlation awareness for batch images, achieving 19.18% higher attack success rate and 48.82% fewer iterations per attacked image [13]. **ADLG** (Adaptive Deep Leakage from Gradients) introduces adaptive estimation for repeated labels, accelerating convergence when batches contain duplicate classes [19].

**Gradient matching attacks for practical FL settings.** A key limitation of many attacks is the unrealistic assumption of gradient sharing on small batches. A **cos-matching** method for attribute reconstruction attacks (ARAs) works after 1 full epoch of local training, making the attack realistic for communication-efficient FL. The same work shows that reconstructed attributes can be used to infer sensitive attributes of records *not even included* in training data, opening a new attack surface [5].

**Sparsified gradient matching for medical imaging.** A specialized attack targets high-resolution, high-similarity medical images in batch mode. It uses $L_1$ loss to optimize gradient sparsification, combined with a segmentation-reorganization (SR) strategy to enhance resolution, achieving up to 146% improvement in reconstruction similarity over prior methods [25].

### 2.2 Analytics-Based Attacks

Analytics-based methods exploit the linear structure of gradient computation. For instance, the **MGIS** (Mutual Gradient Inversion Strategy) treats gradient inversion for multimodal data as a problem of extracting common information (e.g., labels) across modalities. This is the first gradient inversion attack designed for multimodal data and outperforms single-modality attacks [23].

A label-inference attack breaks **Secure Aggregation (SA)** — a widely recommended protection — by analyzing aggregated gradients only. The attack crafts client-specific "fishing models" via modification of a single batch normalization layer, then resolves a linear system to recover individual labels with 100% accuracy on various architectures [12].

### 2.3 Generation-Based Attacks

**GRNN** (Generative Regression Neural Network) reformulates the attack as a regression problem: two branches of a generative model are optimized by minimizing gradient distance. It requires no class labels and no convergence of the global FL model, outperforming GAN-based methods in stability and accuracy [2].

**PGLC** (Poisoning Gradient Leakage from Client) is a *client-side* attack that uses a poisoned model to amplify gradient signals from a target class. When honest clients use the poisoned global model, gradients of the target class become distinguishable in the aggregated update, allowing reconstruction. It is stealthy against Byzantine-robust aggregation rules [20].

### 2.4 Attacks on Encrypted or Compressed Gradients

Standard attacks often fail when gradients are compressed, encrypted, or sampled. **GLAUS** attacks Unbiased Gradient Sampling (UGS) frameworks by: (1) narrowing the gradient search to a finite set, (2) approximating gradient magnitudes, and (3) revising signs. It reconstructs images with pixel-wise accuracy on multiple network sizes, showing that UGS-based efficiency gains come at a privacy cost [14].

An improved gradient leakage attack against **compressed gradients** demonstrates that even low-precision or sparsified updates remain vulnerable [22]. **Mixed-precision quantization** is proposed as a defense, but the attack literature suggests that quantization alone is insufficient [18].

---

## 3. Defense Mechanisms

### 3.1 Perturbation-Based Defenses

**OUTPOST** selectively adds Gaussian noise to gradients based on the Fisher information matrix, where noise level is determined by the spread of model weights at each layer. It uses iteration-based decay to limit overhead, achieving a better privacy-utility tradeoff than static differential privacy [4].

**Shadow defense** leverages a shadow model with interpretability to identify which gradient components carry the most sensitive information. Noise injection is then targeted to those specific components, achieving higher reconstruction distortion (PSNR discrepancy of 3.73, SSIM of 0.2 on ChestXRay) with less than 1% F1 reduction compared to SOTA methods [16].

A **lightweight information-leakage-aware defense** estimates the sensitivity of gradient changes w.r.t. training data and perturbs gradients proportionally to that risk. It uses global gradient correlations to compensate for perturbation, decreasing PSNR and SSIM by over 60% without accuracy loss [3].

**FedDef** is an optimization-based input perturbation defense with a theoretical guarantee: it minimizes gradient distance (for utility) while maximizing input distance (for privacy). In network intrusion detection, it achieves up to 7× higher privacy score than baselines with <3% accuracy loss [8].

### 3.2 Cryptographic and Structural Defenses

**Post-quantum secure multi-party computation (SMPC)** combines non-interactive zero-knowledge proofs, Shamir secret sharing, and homomorphic encryption with a Kyber key exchange protocol (LWE-based) to resist both gradient leakage and quantum attacks [24].

**FedDAA** proposes a robust federated learning framework that simultaneously protects privacy and defends against adversarial attacks, though details on the specific mechanism are limited [17].

**Hierarchical Federated Cross-domain Retrieval (FHCR)** decouples models into a shared retrieval layer and device-specific layers, integrating a retrieval-layer mean inspection (RLMI) mechanism to filter malicious gradient updates. It reduces attack success rates by 20% compared to conventional methods [21].

### 3.3 Mixed-Precision Quantization

Quantizing different layers with different precision and quantization modes empirically reduces reconstruction quality while maintaining global model accuracy. This avoids the key management complexity of homomorphic encryption and the accuracy loss of DP-based noise injection [18].

### 3.4 Differential Privacy (DP) Under Scrutiny

A systematic evaluation reveals that **both Central DP and Local DP can defend against existing attacks** when using per-layer clipping and reasonable privacy budgets for shallow models. However, for deeper models (e.g., ResNets), DP cannot guarantee the privacy-utility tradeoff. An improved attack that incorporates clipping into the attack process can break CDP and weaken LDP, showing that DP protection is not absolute [7].

**Adaptive defense critique.** A realistic re-evaluation of gradient leakage attacks in production FL finds that many attacks rely on impractical assumptions — narrow initial weight distributions, early training stage inversion, small batch sizes. The authors argue that in realistic FL settings, these attacks pose limited threat, and propose OUTPOST [4] accordingly.

---

## 4. Evaluation Frameworks and Metrics

The first **principled evaluation framework** for gradient leakage attacks analyzed how hyperparameter configurations (learning rate, batch size, communication rounds) and gradient compression ratios affect attack effectiveness and cost. It also evaluated mitigation strategies, establishing a baseline for comparing attack methods [1].

For FL-based network intrusion detection, two specialized metrics were introduced: **privacy score** (similarity between original and recovered traffic features) and **evasion rate** (ability of adversarial traffic from recovered data to evade a NIDS) [8].

**Empirical comparisons** across attacks show that optimization-based methods generally produce higher-quality reconstructions but at greater computational cost, while analytics-based methods are faster but more brittle [6, 9].

---

## 5. Application-Specific Findings

### 5.1 Medical Imaging

Gradient leakage is particularly dangerous in medical FL because images contain sensitive patient information. The SR-based attack on high-resolution medical images demonstrates that SOTA methods remain vulnerable [25]. The shadow defense was specifically validated on ChestXRay and EyePACS datasets, showing the need for domain-specific countermeasures [16].

### 5.2 Network Intrusion Detection

FL-based NIDSs are vulnerable to reconstruction attacks that recover traffic features. Adversarial examples crafted from reconstructed traffic can evade even the SOTA Kitsune NIDS, and FedDef was proposed as a dedicated defense [8].

### 5.3 Multimodal Data

MGIS shows that multimodal FL (e.g., combining sensor signals) is *more* vulnerable than single-modality FL because common information across modalities provides additional constraints for inversion [23]. This is a growing concern as edge devices increasingly process multimodal sensor data.

### 5.4 Graph Data

Federated graph learning (FGL) faces unique privacy risks beyond gradient leakage. Four attack types — link inference, attribute inference, graph reconstruction, and graph feature attacks — apply to both vertical and horizontal FGL, demonstrating leakage of graph structure and attributes [10]. This extends the GLA problem to non-Euclidean data.

---

## 6. Remaining Gaps and What Is Not Covered

The indexed collection is **insufficient** to fully answer the following aspects of the request:

1. **Large-batch attacks.** Most attacks assume small batches (1–16 images). Success rates on realistic batch sizes (e.g., 64–256) are not systematically evaluated, except for the cos-matching method [5], which operates after 1 epoch but does not report per-batch scaling.

2. **Attack complexity scaling with clients and rounds.** The attack cost as a function of number of participating clients and communication rounds is not characterized in any paper.

3. **Certified defenses.** No paper provides a formal certification or theoretical bound on reconstruction error after defense. FedDef [8] offers a theoretical guarantee on gradient distance but not on reconstruction indistinguishability.

4. **Cross-silo FL attacks.** All evaluated attacks target cross-device FL; attacks on cross-silo FL (small number of organizations, high data quality) are not addressed.

5. **Real-time/online attacks.** The latency of attack methods and their ability to operate in a streaming FL setting is not studied.

6. **Transfer learning and foundation model FL.** The collection predates or does not address gradient leakage in FL with pre-trained foundation models (e.g., LLM fine-tuning via FL).

7. **Unified benchmark.** No paper provides a standardized leaderboard across datasets, models, and attack types for fair comparison, though [1] proposes a framework.

---

## 7. Summary

Gradient leakage attack methods in FL have evolved from simple optimization-based reconstruction (DLG) to sophisticated generation-based (GRNN), analytics-based (label inference through SA), and client-side poisoning (PGLC) approaches. Defenses have shifted from blanket DP to adaptive, interpretability-guided, and cryptographic mechanisms. The central tension remains: stronger attacks break weaker defenses, and stronger defenses degrade utility. The current frontier is understanding which attacks are realistic under production FL assumptions and designing defenses that are both lightweight and provable. The field lacks a standardized, reproducible benchmark and has not yet addressed attacks on FL with large pre-trained models or structured non-Euclidean data beyond graphs.

#### compiler · 84.03s · 21838 tok · 83 cites

# Gradient Leakage Attacks in Federated Learning: A Survey of Recent Methods (2020–2025)

## 1. Threat Model & Taxonomy

Gradient leakage attacks in federated learning (FL) can be classified along two key dimensions: **attack technique** and **adversarial capability**.

### 1.1 Attack Techniques

The literature reveals three dominant technical approaches:

- **Gradient inversion attacks**: Directly reconstruct training data from shared gradients by optimizing dummy data to match the observed gradients. The optimization objective is typically gradient matching with a regularization term.
- **Gradient matching attacks**: A subclass of inversion attacks that explicitly align the gradients of reconstructed data with the true gradients, often using cosine similarity or L2 distance as the loss function.
- **Optimization-based attacks**: Attacks that formulate data reconstruction as an optimization problem, often using generative priors, latent space search, or iterative refinement to improve reconstruction quality.

### 1.2 Adversarial Capabilities

**White-box attacks** assume the adversary has full access to the model architecture, parameters, and gradient information. Most early attacks operate under this setting [11, 32].

**Grey-box attacks** assume partial knowledge. The **External Gradient Inversion Attack (EGIA)** [9] operates in a grey-box setting where the adversary is an external entity intercepting gradients at intermediary nodes, with neither the clients nor the server being malicious. This is a significant departure from the standard assumption that the adversary is either the server or a client.

**Black-box attacks** assume the adversary only has access to the gradients. The EGIA framework [9] provides a theoretical analysis of this scenario, showing that reconstruction is still feasible.

**Client-side attacks** are a relatively new category. Sun et al. [6] demonstrate for the first time that a semi-honest client can mount gradient inversion attacks *even when secure aggregation (SA) is used*, overcoming the information loss from quantization and aggregation. This is a critical finding because SA is widely considered a privacy-preserving enhancement.

### 1.3 Taxonomy Overview

| Technique | Attack Class | Representative Works |
|-----------|-------------|---------------------|
| Direct gradient optimization | Inversion | DLG, iDLG, GradInversion [32] |
| Generative prior-guided | Inversion | GGI [21], DFLeak [38], GI-SMN [8] |
| Image-to-image translation | Inversion | Nielsen et al. [2] (retinal images) |
| Layer-wise coarse-to-fine | Inversion | TLG [23], D2-GI [25] |
| Gradient matching with regularization | Matching | FedLeak [24], IORN [3] |
| Diffusion model-guided | Matching | Deep Diffusion Gradients Leakage [22] |
| Discrete optimization | Optimization | Gao et al. [5] (text data) |
| Latent space optimization | Optimization | GGI [21], AGIC [17] |
| Multimodal correlation | Optimization | MMGIA [7] |

---

## 2. Gradient Inversion Attacks

Gradient inversion attacks are the most extensively studied category. The core idea is to reconstruct training data **x** and labels **y** from the shared gradient **∇ℓ** = ∂ℓ/∂W by solving:

$$\min_{\mathbf{x}', \mathbf{y}'} \| \nabla \ell(\mathbf{x}', \mathbf{y}') - \nabla \ell \|^2 + \mathcal{R}(\mathbf{x}')$$

where ℛ is a regularization term.

### 2.1 Foundational Work

**GradInversion** [32] (Yin et al., 2021) is a landmark work that demonstrated that input images from *large batches* (8–48 images) can be recovered from gradients of deep networks (ResNet-50) on complex datasets (ImageNet, 224×224 px). The method uses a group consistency regularization framework where multiple agents starting from different random seeds collaborate to enhance reconstruction. This work fundamentally challenged the assumption that averaging gradients over larger batches provides privacy protection.

### 2.2 Practical Attacks Under Realistic Conditions

**FedLeak** [24] (Fan et al., 2025, USENIX Security) directly addresses the criticism that gradient leakage attacks are limited to unrealistic conditions. The authors identify that previous attacks fail in realistic FL settings due to their inability to handle the gradient matching problem. FedLeak introduces two novel techniques:
- **Partial gradient matching**: Matches only a subset of gradients to reduce optimization difficulty.
- **Gradient regularization**: Stabilizes the optimization process.

Under a practical evaluation protocol grounded in real-world FL literature and industry practices, FedLeak achieves high-fidelity data reconstruction, demonstrating that privacy risks persist even in realistic environments.

**EGIA** [9] (Liang et al., 2023, IEEE TIFS) demonstrates that an external adversary can reconstruct private inputs from gradients transmitted through intermediary nodes, even when both clients and the server are honest and fully trusted. This significantly expands the threat surface.

### 2.3 Attacks on High-Resolution and Large-Batch Settings

**IORN** [3] (Xu et al., 2025) proposes an image-correction-penalty-based over-parameterized regression network that breaks through limitations of existing methods for large batches of high-resolution images. The adaptive over-parameterized network dynamically adjusts its structure to capture complex data distributions, while the image correction penalty term restricts the difference between generated images and the average image, improving optimization stability.

**TLG** [23] (Liu et al., 2026) introduces a two-stage layer-wise gradient inversion attack framework. The hybrid objective combines cosine similarity with a modified Gaussian kernel, and the two-stage matching strategy updates gradient-aligned layers at different stages, progressively refining the reconstruction. On ImageNet (224×224), TLG reduces runtime by >25% and improves PSNR by >2.5 dB compared to SOTA methods, and maintains high-quality reconstruction even with 80% gradient pruning or added Gaussian noise.

### 2.4 Domain-Specific Attacks

**Medical imaging**: Shadow defense [1] (Jiang et al., 2025) and the retinal image attack by Nielsen et al. [2] (2025) both demonstrate significant privacy vulnerabilities in medical FL. Nielsen et al. show that over 92% of participants in a retinal age prediction task could be identified from reconstructed retinal vessel structure alone, even with differential privacy defenses.

**Facial data**: **DFLeak** [38] (Zhang et al., 2025, IEEE TIP) is specifically designed for face reconstruction. It uses prior-free face restoration (PFFR) results integrated into the gradient inversion optimization process in a residual manner, along with a pixel update schedule to preserve fine facial details.

**Time-series data**: Sudars et al. [4] (2025) empirically evaluate gradient inversion on lithium-ion battery time-series data, showing that differential privacy leads to saturation of inversion attacks (reconstructed signal maintains a certain error level depending on the privacy budget).

**Text data**: Gao et al. [5] (2025, COLING) propose a discrete optimization approach for exposing text data through gradient inversion, addressing the unique challenges of discrete token spaces.

### 2.5 Attacks Without Prior Knowledge

**GI-SMN** [8] (Qian et al., 2024) is notable for breaking through strong assumptions made by previous attacks, such as altering the model structure, gaining batch normalization statistics, or acquiring prior knowledge of the training set. The method uses a style migration network with latent code refinement and regularization terms to facilitate gradient matching. GI-SMN can overcome gradient pruning and differential privacy defenses.

---

## 3. Gradient Matching Attacks

Gradient matching attacks are a specific subclass where the optimization objective explicitly forces the gradients of dummy data to match the true gradients.

### 3.1 Class-Wise and Cross-Modal Matching

**Sun et al.** [6] (2024) propose **class-wise representation matching** to achieve category-level decomposition of aggregated gradients, enabling client-side attacks against secure aggregation. The method cyclically calibrates numerical accuracy through prior-based offset estimation and introduces **quantization-aware gradient matching (QGM)** to handle rounding errors from gradient quantization.

### 3.2 Diffusion Model-Guided Matching

**Deep Diffusion Gradients Leakage** [22] (Chen et al., 2025, ICASSP) uses the prior information of a diffusion model to compensate for gradient information degradation caused by privacy defenses. The method proposes a step-by-step optimization strategy that sequentially optimizes the latent variables of the diffusion model, enabling high-quality reconstruction even under privacy defenses.

### 3.3 Multi-Agent Matching

The **group consistency regularization** framework in GradInversion [32] can be viewed as a multi-agent gradient matching approach where multiple reconstruction agents work together, starting from different random seeds, to find an enhanced reconstruction of the original data batch.

### 3.4 Cos-Matching for Attribute Reconstruction

**Chen et al.** [20] (2024, IEEE TBD) propose **cos-matching**, a gradient matching-based method for attribute reconstruction attacks (ARA). This method can reconstruct sensitive attributes of training data even after 1 epoch of local training, and can also reconstruct attributes of records *not* included in any participant's training data, opening a new attack surface.

---

## 4. Optimization-Based Attacks

Optimization-based attacks formulate data reconstruction as a constrained optimization problem, often leveraging generative models or latent space search to improve reconstruction quality and reduce the search space.

### 4.1 Generative Priors

**GGI** [21] (Zhu et al., 2024) introduces a generative gradient inversion attack where dummy images are generated on low-dimensional latent vectors through a pre-trained generator. By optimizing random vectors instead of entire images, the dimension of the search space is dramatically reduced, improving reconstruction quality and stability.

**AGIC** [17] (Jin et al., 2022) proposes an approximate gradient inversion attack that efficiently reconstructs images from both gradient and model updates across multiple epochs. Key innovations include:
- Approximating gradient updates from model updates to avoid costly simulation procedures.
- Leveraging gradient/model updates collected from multiple epochs.
- Assigning increasing weights to layers with respect to the neural network structure.

AGIC achieves up to 50% higher PSNR compared to representative SOTA attacks and is 5× faster than simulation-based attacks when attacking FedAvg with 8 local steps.

### 4.2 Multimodal Attacks

**MMGIA** [7] (Zheng et al., 2025, IJCAI) is a gradient inversion attack specifically designed for multimodal federated learning. The two-stage optimization framework first independently reconstructs each modality, then refines reconstructions through pre-trained feature extractors to align modalities in a shared latent space. A **quality-weighted fusion strategy** dynamically integrates multimodal embeddings, ensuring that high-quality reconstructions contribute more to the optimization process. MMGIA outperforms both the only existing multimodal attack and SOTA single-modal attacks.

### 4.3 Attribution-Guided Optimization

**iDLG-IG** [27] (Sani & Salman, 2025) augments the standard gradient-matching objective with an integrated gradients (IG) attribution map. By decomposing the IG attribution map into positive and negative components, the method extends the standard gradient matching loss with additional terms guided by the separated IG information, achieving faster convergence and lower MSE compared to iDLG.

### 4.4 Optimization for Inversion Assessment

**LAVP** [26] (Hong et al., 2023, AAAI) takes a meta-perspective by proposing a loss-aware vulnerability proxy (LAVP) for predicting reconstruction quality. Based on the theoretical finding that the maximum or minimum eigenvalue of the Hessian with respect to gradient matching loss at ground truth determines reconstruction difficulty, LAVP consistently outperforms gradient norm as a vulnerability proxy across various architectures and datasets.

---

## 5. Evaluation Benchmarks & Metrics

### 5.1 Datasets

| Dataset | Type | Resolution | Used By |
|---------|------|------------|---------|
| CIFAR-10 | Natural images | 32×32 | [3, 10, 17, 21, 27] |
| CIFAR-100 | Natural images | 32×32 | [3, 17] |
| ImageNet | Natural images | 224×224 | [15, 17, 23, 32] |
| MNIST | Handwritten digits | 28×28 | [3] |
| LFW | Faces | 250×250 | [3, 38] |
| SVHN | Street numbers | 32×32 | [27] |
| ChestXRay | Medical images | Varies | [1] |
| EyePACS | Retinal images | Varies | [1, 2] |
| Battery time-series | Time-series | N/A | [4] |

### 5.2 Metrics

The literature uses a consistent set of metrics:

- **Peak Signal-to-Noise Ratio (PSNR)**: Measures pixel-level reconstruction fidelity. Higher values indicate better reconstruction. Typical ranges: 15–35 dB for successful attacks.
- **Structural Similarity Index (SSIM)**: Measures perceptual similarity. Ranges from 0 to 1, with values >0.8 indicating high-quality reconstruction.
- **Learned Perceptual Image Patch Similarity (LPIPS)**: Measures perceptual distance using deep features. Lower values indicate better reconstruction.
- **Mean Squared Error (MSE)**: Used for pixel-level comparison.
- **L2 norm of gradients**: Used to measure gradient matching quality.
- **Reconstruction accuracy**: For label recovery, measured as the percentage of correctly predicted labels.
- **Identification rate**: For biometric data, e.g., the percentage of participants identified from reconstructed images [2].

### 5.3 Reproducibility Assessment

Several works provide strong reproducibility evidence:

- **GradInversion** [32] and **FedLeak** [24] use multiple datasets, multiple architectures, and include ablation studies.
- **TLG** [23] provides runtime comparisons, enabling exact reproducibility of efficiency claims.
- **AGIC** [17] provides PSNR improvements of up to 50% with 5× speedup, with concrete baselines.
- **Shadow defense** [1] provides precise numerical comparisons (PSNR, SSIM, LPIPS) across multiple medical datasets.

**Weaknesses**: Some papers [5, 25] lack abstracts, making it impossible to assess their methodology from the available material. The multimodal attack [7] is accepted at a top venue (IJCAI) but currently has 0 citations, suggesting limited validation.

---

## 6. Comparison of Attack Methods

The following table compares key attack methods across critical dimensions. **Reconstruction quality** is assessed based on reported PSNR/SSIM values on standard benchmarks. **Queries needed** refers to the number of gradient observations or optimization steps required. **Robustness to DP** is assessed based on whether the paper explicitly evaluates against differential privacy defenses.

| Attack Method | Technique | Reconstruction Quality | Queries Needed | Robustness to DP | Key Limitation |
|---------------|-----------|----------------------|----------------|------------------|----------------|
| GradInversion [32] | Inversion + group consistency | High (ImageNet, batch 8–48) | Single gradient | Not evaluated | High computational cost |
| FedLeak [24] | Partial gradient matching + regularization | High (realistic settings) | Single gradient | Evaluated, partially robust | Requires careful hyperparameter tuning |
| EGIA [9] | External inversion | Moderate to high | Single gradient | Not evaluated | Requires intermediary access |
| IORN [3] | Over-parameterized regression | High (large batch, high-res) | Single gradient | Not evaluated | Network design complexity |
| TLG [23] | Two-stage layer-wise | High (2.5 dB PSNR improvement, ImageNet) | Single gradient | Robust (up to 80% pruning) | Two-stage design adds complexity |
| DFLeak [38] | Residual optimization + PFFR | High (facial details) | Single gradient | Not evaluated | Face-specific, limited generalizability |
| AGIC [17] | Approximate gradient from model updates | High (50% PSNR improvement) | Multiple epochs | Not evaluated | Requires multiple gradient observations |
| MMGIA [7] | Multimodal correlation | High (multimodal) | Single gradient | Not evaluated | Requires pretrained feature extractors |
| GI-SMN [8] | Style migration network | High (no prior knowledge) | Single gradient | Robust (overcomes DP) | Requires generative model training |
| Deep Diffusion [22] | Diffusion model prior | High (under defense) | Single gradient | Specifically designed for robustness | High computational cost of diffusion |
| iDLG-IG [27] | Attribution-guided | Moderate (faster convergence) | Single gradient | Not evaluated | Limited to small datasets |
| Cos-matching [20] | Gradient matching for attributes | High (attribute accuracy) | Single gradient | Not evaluated | Targets attributes, not full images |
| LAVP [26] | Vulnerability prediction | N/A (proxy) | N/A | N/A | Not an attack; prediction only |

### 6.1 Key Trade-offs

1. **Batch size vs. quality**: Early attacks [11] degrade significantly with larger batches. GradInversion [32] showed that batch size up to 48 is feasible for complex datasets, while IORN [3] and TLG [23] further push this boundary.

2. **Defense robustness**: Most attacks are evaluated without defenses. GI-SMN [8] and Deep Diffusion [22] explicitly demonstrate robustness to DP, while TLG [23] shows robustness to gradient pruning. FedLeak [24] uses a practical evaluation protocol that includes defense mechanisms.

3. **Assumption strength**: GI-SMN [8] and EGIA [9] explicitly relax assumptions (no BN statistics, no model modification), making them more realistic. FedLeak [24] is explicitly designed for realistic FL environments.

4. **Computational cost**: AGIC [17] is 5× faster than simulation-based attacks. TLG [23] reduces runtime by >25%. GGI [21] reduces search space dimensionality through latent space optimization.

---

## 7. Open Problems & Future Directions

### 7.1 Scaling to Large Models and Cross-Device Settings

Current attacks are primarily evaluated on relatively small models (ResNet-18, VGG-16, DenseNet-121). **Scaling to large models** (e.g., Vision Transformers, LLMs) remains an open challenge. The **TLG** framework [23] takes a step in this direction by addressing scalability issues in deep models, but the attack surface for large language models in FL is largely unexplored.

**Cross-device FL** settings, where clients have heterogeneous hardware and data distributions, present additional challenges. Most attacks assume homogeneous settings with synchronized updates.

### 7.2 Text and Structured Data

While gradient inversion on images is well-studied, **text data** remains a significant gap. Gao et al. [5] propose a discrete optimization approach, but the available material lacks an abstract, making it difficult to assess the methodology. The discrete nature of text tokens makes gradient-based optimization fundamentally more challenging than continuous image spaces.

### 7.3 Time-Series and Multimodal Data

**Time-series data** is largely unexplored. Sudars et al. [4] provide an initial empirical evaluation, but the field lacks systematic attacks on time-series data. **Multimodal data** is addressed by MMGIA [7], but this is a single work with limited validation.

### 7.4 Realistic Defense Combinations

Most attacks evaluate against individual defenses (DP, gradient pruning, quantization). **Combined defenses** that use multiple techniques simultaneously are understudied. The finding that even with DP, over 92% of participants can be identified from retinal vessel structure [2] suggests that current defenses are insufficient for biometric data.

### 7.5 Theoretical Understanding of Vulnerability

**LAVP** [26] takes a step toward a theoretical framework for understanding when and why gradient inversion succeeds. The finding that the Hessian eigenvalues at ground truth determine vulnerability could lead to principled defenses. However, this work is preliminary and requires validation across more architectures and datasets.

### 7.6 Standardized Evaluation Protocols

The field lacks a **standardized benchmark** for evaluating gradient leakage attacks. The **GradAttack** framework [11] (Huang et al., 2021) provides a codebase, but it is outdated. FedLeak [24] proposes a practical evaluation protocol based on extensive FL literature, but this has not been adopted by the community. A unified benchmark with standardized datasets, metrics, and defense configurations would significantly improve reproducibility and comparability.

### 7.7 Client-Side and Secure Aggregation Vulnerabilities

The demonstration that **client-side attacks** can breach secure aggregation [6] opens a new attack surface. The interaction between cryptographic privacy mechanisms (secure aggregation, secure multi-party computation) and gradient leakage is poorly understood. Future work should explore whether stronger cryptographic primitives can fully mitigate gradient leakage.

### 7.8 Generative and Diffusion Model-Guided Attacks

The use of **diffusion models** [22] and **generative priors** [21] represents a promising direction. These methods can compensate for information loss due to defenses, but their computational cost is high. Developing efficient generative priors for gradient inversion is an important open problem.

### 7.9 Practical Deployment and Ethics

Most attacks are evaluated in controlled settings. **Deployment in real-world FL systems** with heterogeneous clients, asynchronous updates, and non-IID data distributions is largely untested. The ethical implications of effective gradient leakage attacks are significant, particularly in healthcare [1, 2, 12] and biometric applications [38].

---

## Summary

Recent work (2020–2025) has demonstrated that gradient leakage attacks in federated learning are **more practical and more powerful** than previously believed. Key findings include:

1. **Large batches and high-resolution images** can be reconstructed with high fidelity [3, 23, 32].
2. **Realistic FL settings** (multiple local steps, secure aggregation, defense mechanisms) do not provide sufficient privacy protection [6, 24].
3. **External adversaries** can mount attacks even when clients and server are honest [9].
4. **Domain-specific vulnerabilities** in medical imaging, facial data, and time-series data are significant [1, 2, 4, 38].
5. **Defenses are not yet sufficient**: DP, gradient pruning, and quantization can be bypassed by advanced attacks [8, 22, 23].

The field is moving from proof-of-concept demonstrations to practical attack frameworks with realistic threat models. The most urgent open problems are scaling to large models, handling text and structured data, and developing principled defenses that can withstand combined attack strategies.

### Q2: compare defenses against data poisoning in federated learning: robust aggregation vs anomaly detection vs differential privacy
_judge: winner **compiler** — Answer A is more directly relevant to the query, provides a clearer head-to-head comparison with specific paper citations, and maintains better grounding and depth, while Answer B is slightly more verbose and less focused on the direct comparison requested._

#### react · 66.27s · 20628 tok · 25 cites

## Comparison of Defenses Against Data Poisoning in Federated Learning

The three main defense families—**robust aggregation**, **anomaly detection**, and **differential privacy (DP)**—tackle poisoning from fundamentally different angles. The indexed papers provide a rich set of evaluations, but a direct head‑to‑head comparison is limited because most works focus on one or two families in isolation. Below I detail each approach, highlight its strengths and weaknesses, and then compare them based on the available evidence.

### 1. Robust Aggregation (Byzantine‑Robust Rules)

Robust aggregation modifies the server‑side aggregation function to tolerate a bounded number of arbitrarily malicious (Byzantine) clients. Common examples include trimmed mean, median, Krum, geometric median, and variants.

**Key contributions from the indexed set:**

* FLTrust [1] uses a small clean dataset at the server to assign trust scores to client updates and normalizes update magnitudes, achieving strong security against adaptive attacks.
* SEAR [8] combines Intel SGX‑based secure aggregation with Byzantine‑robust rules, improving efficiency by 4–6× while maintaining resilience.
* AutoGM [12] proposes an auto‑weighted geometric median robust to both model and data poisoning, sustaining high performance even when 30% of nodes perform model poisoning or 50% perform data poisoning.
* FoundationFL [24] shows that well‑established robust rules (trimmed mean, median) can be made effective by adding synthetic server‑generated updates, avoiding the need for new aggregation rules.
* The Byzantine ML primer [25] systematizes the field with three pillars (breakdown point, robustness, gradient complexity), providing a theoretical lens.

**Strengths:**  
- Provable guarantees under certain assumptions (e.g., bounded fraction of Byzantine clients, i.i.d. data).  
- Often computationally lightweight (e.g., median, trimmed mean).  
- Can be combined with secure hardware to also protect confidentiality [8].

**Weaknesses:**  
- Many robust rules fail against carefully crafted attacks (e.g., the “Little is Enough” attack) [9].  
- Depend on the assumption that honest clients are the majority—if this is violated, the defense collapses.  
- May degrade accuracy when client data is highly heterogeneous (non‑i.i.d.) because benign outliers are also filtered out [4].

### 2. Anomaly Detection

Anomaly detection methods examine the local model updates (or their representations) to identify and remove malicious ones before aggregation. They often rely on statistical or similarity‑based metrics, or on inspecting the model’s internal activations.

**Key contributions from the indexed set:**

* DeepSight [4] inspects the deep model structure to detect backdoors, reducing false positives for clients with deviating data distributions.
* SignGuard [9] uses element‑wise sign of gradients, combined with magnitude and similarity statistics, to filter out malicious updates.
* pFL‑IDS [15] computes cosine similarity to a “non‑poisoned centroid” to identify poisoned clients in a two‑phase alignment.
* FLARE [13] leverages penultimate layer representations (PLRs) to build trust scores, outperforming parameter‑based solutions against semantic and trojan backdoors.
* FreqFed [22] transforms model updates into the frequency domain, filtering out malicious components regardless of attack type or data distribution.
* DeFL [23] uses a federated gradient norm vector (FGNV) to detect critical learning periods and adaptively remove malicious clients.

**Strengths:**  
- Can adapt to complex, non‑i.i.d. data distributions (e.g., DeepSight, FreqFed).  
- Often effective against both targeted (backdoor) and untargeted poisoning.  
- Some methods (e.g., FLARE, FreqFed) are agnostic to attack strategy.

**Weaknesses:**  
- High computational overhead (e.g., pairwise comparisons in FLARE, frequency transforms in FreqFed).  
- May require careful tuning of thresholds, which can be attacked.  
- Rely on the assumption that malicious updates are outliers—sophisticated attacks that blend in (e.g., the adaptive attacks in [2]) can evade detection.  
- Many anomaly detection methods are evaluated only against specific attack types; their generalizability is not always proven.

### 3. Differential Privacy (DP)

DP adds calibrated noise to local updates (local DP) or to the aggregated model (central DP) to bound the influence of any single client. It is primarily a privacy‑preserving technique, but it can also provide some robustness against poisoning.

**Key contributions from the indexed set:**

* Naseri et al. [6] provide the first‑of‑its‑kind evaluation of both local and central DP in FL, investigating whether DP can protect both privacy and robustness. They find that DP can help mitigate certain backdoor attacks, but the trade‑off between privacy budget and model accuracy is severe.
* Surveys [10, 11, 17, 20, 21] mention DP as a defense against inference attacks, but rarely list it as a primary defense against poisoning.
* [6] explicitly compares DP with robust aggregation and notes that DP alone is insufficient for high‑strength poisoning attacks.

**Strengths:**  
- Provides formal privacy guarantees (e.g., ε‑DP).  
- Can be combined with other defenses (e.g., robust aggregation + DP) for layered protection.  
- Reduces the impact of any single client’s update, which can limit the effectiveness of untargeted poisoning.

**Weaknesses:**  
- **Not a substitute for poisoning defenses.** DP is designed for privacy, not for Byzantine robustness. The noise added can mask malicious updates, but sophisticated attackers can still succeed by injecting larger updates [6].  
- Significant accuracy degradation, especially under tight privacy budgets.  
- Does not distinguish between malicious and benign updates—it treats all updates uniformly, so it cannot actively remove poison.

### Comparative Summary

| Aspect | Robust Aggregation | Anomaly Detection | Differential Privacy |
|--------|-------------------|-------------------|----------------------|
| **Primary goal** | Tolerate Byzantine clients | Detect and remove malicious updates | Protect individual privacy |
| **Effectiveness against poisoning** | High (under honest‑majority assumption) | High (if attack creates detectable anomaly) | Low to moderate (only limits update magnitude) |
| **Robustness to non‑i.i.d. data** | Often weak (can filter benign outliers) | Some methods are designed for non‑i.i.d. (DeepSight, FreqFed) | Weak (noise impairs convergence) |
| **Computational overhead** | Low (e.g., median, trimmed mean) | Medium to high (e.g., pairwise comparisons, frequency transforms) | Low (additive noise) |
| **Formal guarantees** | Yes (breakdown point, convergence proofs) | Mostly empirical | Yes (ε‑DP) |
| **Evasion risk** | Sophisticated attacks can bypass [2, 9] | Adaptive attacks can blend in [2, 18] | Not designed to detect evasion |
| **Complementarity** | Can be combined with anomaly detection or DP | Can be combined with robust aggregation or DP | Often combined with robust aggregation for privacy+robustness |

### What the Indexed Set Does Not Cover

The papers above mostly evaluate each defense family in isolation. A direct, apples‑to‑apples comparison under the same threat model, dataset, and attack strength is **not available** in the indexed set. For example:

* No single paper systematically compares robust aggregation, anomaly detection, and DP under identical conditions.
* The trade‑offs between anomaly detection and robust aggregation when data is highly non‑i.i.d. are not thoroughly quantified.
* The interaction between DP and poisoning defenses is only studied in [6] for a limited set of attacks.

### Conclusion

- **Robust aggregation** is the most mature and theoretically grounded defense, but its assumption of a majority of honest clients can be violated in practice.
- **Anomaly detection** offers more flexibility against diverse attacks, especially when the data distribution is heterogeneous, but it is computationally heavier and can be evaded by adaptive adversaries.
- **Differential privacy** is not a direct poisoning defense; it provides privacy guarantees and can partially mitigate untargeted attacks, but it should not be relied upon as the sole protection against poisoning.

In practice, the strongest defenses are likely **layered**—e.g., robust aggregation combined with anomaly detection, optionally augmented with DP for privacy. The indexed papers strongly support this direction (e.g., [6, 17, 20]), but a comprehensive benchmark across all three families remains an open research need.

#### compiler · 67.86s · 11843 tok · 29 cites

# Comparing Defenses Against Data Poisoning in Federated Learning: Robust Aggregation, Anomaly Detection, and Differential Privacy

Federated learning (FL) is susceptible to poisoning attacks in which malicious clients submit crafted updates to corrupt the global model [1, 12]. Defenses fall into three broad families: **robust aggregation** (e.g., trimmed mean, median, Krum), **anomaly detection** (e.g., clustering, trust scoring), and **differential privacy** (DP). This comparison uses the papers gathered in this turn, focusing on their threat models, utility costs, and practical limitations.

## 1. Threat Model & Attack Taxonomy

Poisoning attacks in FL can be **untargeted** (degrade overall accuracy) or **targeted** (e.g., backdoor insertion, label-flipping) [12]. The attacker may control a subset of clients and send arbitrary (Byzantine) updates. Most defenses assume a bounded number of malicious clients and that the server can observe plaintext or encrypted gradients. Surveys [12, 26] classify attacks and defenses across the FL lifecycle, but the specific defenses considered here primarily address the **training phase**.

## 2. Robust Aggregation Defenses

Robust aggregation replaces the simple average of FedAvg with a statistic that limits the influence of extreme updates.

- **ShieldFL [4]** uses a two-trapdoor homomorphic encryption scheme to compute secure cosine similarity between encrypted gradients, then performs Byzantine-tolerant aggregation based on that similarity. It is designed for both IID and non-IID data and shows 30–80% accuracy improvement over baselines on MNIST, KDDCup99, and Amazon.
- **FLRAM [10]** first applies isolation forest and an improved density-based clustering to detect anomalies in gradient magnitudes and signs, then builds a credibility matrix to select trustworthy gradients for aggregation. It reports strong defense without sacrificing FedAvg accuracy.
- **FLTrust [5]** uses a small clean dataset held by the server as a “root of trust.” It assigns trust scores based on the cosine similarity between client updates and the server’s own update, then normalizes magnitudes. Evaluated on six datasets, it resists both existing and adaptive attacks.

These approaches assume that benign updates are statistically distinguishable from malicious ones, and that the server can compare gradients—even if encrypted [4].

## 3. Anomaly Detection Defenses

Anomaly detection methods identify and exclude outlier updates before aggregation.

- **[2]** proposes a robust privacy-preserving model that uses a Gaussian Mixture Model (GMM) and Mahalanobis distance to detect malicious encrypted gradients. It operates under Additive Homomorphic Encryption, designed to handle non-IID data with low computational overhead.
- **FLRAM [10]** (also listed under robust aggregation) combines anomaly detection (isolation forest + clustering) with a credibility matrix, blurring the line between the two families.
- **FLTrust [5]** (also anomaly detection) treats client updates as anomalous if they deviate from the server’s update direction.

Anomaly detection methods often assume that the attacker’s updates are outliers in some feature space (e.g., gradient direction or magnitude). However, adaptive attackers can craft updates that evade detection, as shown in [3] where attacks significantly outperform previous ones.

## 4. Differential Privacy Defenses

Differential privacy (DP) limits the influence of any single client’s data by adding calibrated noise to gradients or model updates [16]. This can mitigate poisoning by making it harder for malicious updates to dominate, but it also degrades model accuracy.

- The survey [16] reviews DP variants (e.g., local DP, central DP, Rényi DP) and their application to FL. It notes that DP guarantees privacy but comes with a **utility cost**: noise reduces convergence speed and final accuracy, especially under strong privacy budgets (small ε). DP also does not distinguish between benign and malicious updates—it treats all updates equally, potentially harming the model further when benign clients have non-IID data.
- DP is not a direct defense against poisoning; it can only **bound the impact** of any single update. It does not detect or remove malicious updates, so strategic attackers can still cause harm by coordinating many updates.

## 5. Head-to-Head Comparison Table

| Defense family | Threat model | Utility cost | Assumptions | Adaptive attack resilience |
|----------------|--------------|--------------|-------------|----------------------------|
| **Robust aggregation** (e.g., ShieldFL [4], FLRAM [10], FLTrust [5]) | Byzantine clients, untargeted or targeted poisoning | Low (often matches FedAvg accuracy on benign data) | Benign updates are similar in direction/magnitude; server can access gradients (plaintext or encrypted) | Moderate: FLTrust [5] tested against adaptive attacks; others may be bypassed by smart collusion [3] |
| **Anomaly detection** (e.g., GMM [2], clustering [10]) | Outlier-based attacks, label-flipping, backdoors | Low to moderate (false positives may drop benign updates) | Attackers produce statistical outliers; feature space is meaningful | Weak: adaptive attackers can mimic benign distributions [3] |
| **Differential privacy** (DP-SGD, local DP [16]) | Any poisoning, but only bounds per-client influence | High (noise reduces accuracy, especially under small ε) | Privacy is the primary goal; server is trusted to aggregate without seeing raw data | Low: DP does not detect or remove malicious updates; coordinated attacks can still succeed |

**Evidence quality assessment** (reproducibility checklist):
- **Strong**: FLTrust [5] evaluates on six datasets, uses adaptive attacks, and compares to multiple baselines. ShieldFL [4] reports 30–80% improvements on three datasets with detailed attack scenarios.
- **Moderate**: [2] claims superior performance but does not mention adaptive attacks or multiple datasets in the abstract. FLRAM [10] tests on standard datasets but lacks adaptive attacker evaluation.
- **Weak for DP**: [16] is a survey; it does not provide experimental comparisons. The utility cost of DP is well-known, but its effectiveness against state-of-the-art poisoning attacks is not assessed in the gathered papers.

## 6. Combined Defenses & Open Problems

Several works combine techniques to address multiple threats:

- **Privacy-preserving robust aggregation**: ShieldFL [4] and [2] integrate homomorphic encryption with robust aggregation, protecting gradient privacy while resisting poisoning. This is a promising direction but adds computational overhead.
- **Anomaly detection + robust aggregation**: FLRAM [10] uses both, showing that the line between families is fuzzy.
- **DP + robust aggregation**: No paper in the gathered set explicitly combines DP with robust aggregation, but this is a known research gap. DP can complement robust aggregation by limiting the influence of any single client, but the noise may interfere with anomaly detection.

**Open gaps**:
- **Simultaneous poisoning and inference attacks**: Defenses rarely address both. For example, robust aggregation alone does not prevent privacy leakage, and DP alone does not prevent targeted poisoning.
- **Production-scale evaluation**: Most experiments run on small datasets (MNIST, CIFAR-10) and synthetic attacks. Real-world FL deployments (e.g., mobile keyboard prediction) involve massive numbers of clients, non-IID distributions, and dynamic participation—scenarios rarely tested.
- **Adaptive, colluding attackers**: The attack in [3] shows that existing defenses can be bypassed by carefully crafted malicious updates. Defenses need to be stress-tested against adaptive strategies that have knowledge of the defense mechanism.
- **No single defense is sufficient**: For tasks requiring both high accuracy and strong privacy, a combination of robust aggregation (for poisoning) and DP (for privacy) may be necessary, but the utility–privacy–robustness trade-off is not well characterized.

In summary, the gathered papers demonstrate that robust aggregation and anomaly detection can maintain accuracy under specific threat models, but they often assume that malicious updates are detectable. Differential privacy provides a different kind of guarantee (privacy) but incurs a significant utility cost and does not directly counter poisoning. Future work should focus on **combined defenses**, **adaptive attacker evaluation**, and **deployment-scale benchmarks**.

### Q3: survey client-selection strategies in federated learning
_judge: winner **compiler** — Answer A fails to address the query, noting the papers lack client-selection strategies, while Answer B provides a detailed, well-grounded taxonomy with specific cited papers and concrete strategies._

#### react · 59.88s · 11748 tok · 51 cites

## Survey of Client-Selection Strategies in Federated Learning

The indexed papers do **not** contain a dedicated survey or comprehensive treatment of client-selection strategies in federated learning. While several of the papers are broad surveys of FL (e.g., [2], [13], [17]), their abstracts do not mention client selection as a specific focus. Without access to the full text of those surveys, we cannot extract detailed strategies from them. The remaining papers cover personalization, privacy, communication efficiency, poisoning attacks, and application-specific FL (intrusion detection, medical imaging, vehicular IoT), but none of their abstracts describe client-selection methods.

### What can be inferred from the indexed set

- **General FL surveys** (e.g., [2]) likely discuss client selection as a known challenge (e.g., heterogeneity, communication efficiency, or fairness), but no concrete strategies are provided in the available text.
- **Personalized FL methods** implicitly involve client selection:
  - **FedAMP**[50] facilitates pairwise collaborations between clients with **similar data** via attentive message passing. This implies a selection of which clients to collaborate with based on data similarity, though the focus is on aggregation rather than explicit selection of participating clients.
  - **FedALA**[43] uses an adaptive local aggregation module to balance global and local models per client. The method does not select clients; it adapts the aggregation for all clients.
- **Communication-efficient FL**[51] reduces communication cost via knowledge distillation and gradient compression, but does not address which clients to select.
- **Poisoning attacks/defenses**[25] discuss malicious clients, implying a need to select *trustworthy* clients, but no selection strategy is described in the abstract.
- **Application-specific surveys** (e.g., [36], [38], [42]) mention FL in intrusion detection, medical imaging, and vehicular IoT, but do not highlight client-selection strategies.

### Gap

A comprehensive survey of client-selection strategies (e.g., random selection, importance-based selection, clustering-based selection, fairness-aware selection, or diversity-aware selection) is **not covered** by the indexed papers. To address the user’s request, one would need papers that explicitly survey, categorize, or propose client-selection algorithms (e.g., works on “Client Selection in Federated Learning” from venues like FL@FM, ICML, or IEEE TNNLS). The current set offers only indirect hints (e.g., similarity-based collaboration in [50]) and general challenges (e.g., [2] might mention non-IID data and client availability as drivers for selection).

#### compiler · 98.14s · 14189 tok · 33 cites

# Client Selection in Federated Learning: A Survey of Strategies

This survey synthesizes recent research on client-selection strategies for federated learning (FL). The material covers 14 papers, including two dedicated surveys [5][18] and a set of primary studies that propose and evaluate specific selection mechanisms. The abstracts of [5], [20], and [23] are unavailable in the provided corpus, so those papers are cited only for their contributions where the title and context suffice.

## 1. Taxonomy of Client-Selection Objectives

Client-selection strategies can be classified by their primary design objective. The literature identifies four main categories:

- **Statistical representativeness** – selecting clients whose local data distributions are closer to the global distribution, mitigating the negative impact of non‑IID data.
- **Communication / computation efficiency** – minimizing total training time, energy consumption, or bandwidth usage.
- **Fairness** – ensuring that all clients receive a fair opportunity to participate and that the final model performs equitably across heterogeneous clients.
- **Robustness** – handling client dropout, stragglers, or malicious behaviour.

Many proposed schemes pursue multiple objectives jointly. The remainder of this survey groups papers by their core mechanism.

## 2. Random and Uniform Selection

Random uniform selection is the default baseline in most FL systems. It is simple, unbiased, and requires no state information about clients. However, in the presence of heterogeneity, random selection can lead to slow convergence, poor final accuracy, and unfair treatment of clients with low resource availability or rare data distributions [18]. All of the primary studies surveyed here compare against a random baseline and demonstrate improvements.

## 3. Utility‑Based and Importance‑Sampling Strategies

These strategies assign a selection probability or score to each client based on a utility metric, then sample clients proportionally.

**CSFedAvg** [12] uses the *weight divergence* between a client’s local model and the global model to quantify the degree of non‑IID data. Clients with lower divergence (i.e., closer to IID) are selected more frequently. The scheme is evaluated on public datasets (e.g., MNIST, CIFAR) and shows improved accuracy compared to standard FL. **Strength:** Reproducible experiments with multiple datasets and non‑IID partitions. **Weakness:** Only one utility signal (weight divergence); does not consider resource heterogeneity.

**TiFL** [13] divides clients into *tiers* based on their training performance (e.g., throughput, data quantity). In each round, clients are selected from a single tier, and an adaptive policy updates the tiering on‑the‑fly based on observed accuracy. This mitigates the straggler problem and handles non‑IID data. **Strength:** Evaluated on a testbed following Google’s FL architecture; compares to multiple benchmarks. **Weakness:** The tiering threshold is application‑specific.

## 4. Diversity‑Aware and Clustering‑Based Strategies

These methods explicitly try to ensure that the selected set of clients is representative of the overall population, often by clustering clients or measuring diversity.

**TiFL** (described above) can also be viewed as a clustering approach: clients are grouped by performance tiers, and selection is done within a tier. This implicitly balances diversity (different tiers) and efficiency (clients in the same tier have similar speed).

No other explicitly diversity‑aware mechanisms appear in the gathered set, suggesting a gap. The survey [18] notes that diversity‑aware selection is an emerging area with limited practical evaluation.

## 5. Reinforcement‑Learning and Online‑Learning Strategies

Reinforcement learning (RL) and multi‑armed bandit (MAB) techniques are popular for adaptive client selection in dynamic environments.

**MAB‑based methods:**
- **RBCS‑F** [15] models fairness‑constrained client selection as a Lyapunov optimization problem and uses a combinatorial MAB (C²MAB) to estimate model exchange times. The regret is bounded by a finite constant. Fairness is guaranteed through a virtual queue.
- **Online client selection for asynchronous FL** [16] formulates latency minimization as a MAB problem, using UCB and Lyapunov virtual queues. It achieves sub‑linear regret and reduces training time by up to 50% compared to baselines.

**Deep RL (DRL) methods:**
- **FedMarl** [22] employs multi‑agent RL (MARL) to jointly optimize accuracy, latency, and communication cost. Experiments show significant improvements in all three metrics.
- **Adaptive client selection in MEC** [24] uses a Markov Decision Process (MDP) and DRL to minimize energy consumption and training delay. Energy is reduced by up to 50%, delay by up to 20.7%.
- **CSBWA** [25] jointly selects clients and allocates bandwidth using the REINFORCE algorithm. It reduces time and energy while maintaining model performance.
- **FedAEB** [26] uses Soft Actor‑Critic for dynamic client selection and resource allocation, balancing model performance, energy, and latency. Outperforms benchmarks on several datasets.

**Strength:** All listed DRL papers provide experiments on public datasets with non‑IID settings and compare to random/static baselines. **Weakness:** The RL training overhead itself is rarely reported; reproducibility may be limited by hyperparameter sensitivity.

## 6. Fairness‑Aware Selection

Fairness in FL can refer to *client fairness* (equal participation opportunity) or *model fairness* (equal accuracy across groups). The surveyed papers primarily address client fairness.

- **RBCS‑F** [15] provides a fairness guarantee via Lyapunov optimization, bounding the regret of the selection policy.
- **Asynchronous FL with fairness** [16] uses a virtual queue technique to ensure long‑term fairness, preventing clients with poor channels from being constantly ignored.
- **FairFedCS** [17] dynamically adjusts selection probabilities based on reputation, participation history, and model contribution. It achieves 19.6% higher fairness and 0.73% higher accuracy than the best state‑of‑the‑art approach. Importantly, it avoids hard thresholding, allowing clients to redeem their reputation.
- **E³CS** [19] addresses the trade‑off between effective participation and fairness when clients are volatile (prone to failure). It achieves 2× faster convergence to a fixed accuracy while maintaining fairness.

**Strength:** FairFedCS [17] and E³CS [19] both use real‑world datasets and compare to multiple baselines, making them among the strongest evidence. **Weakness:** Most fairness metrics are task‑specific (e.g., participation count, accuracy variance), and there is no standardised benchmark.

## 7. Evaluation Metrics and Benchmarks

Across the surveyed papers, the following metrics are commonly used:

| Metric | Used by |
|--------|---------|
| Test accuracy (or loss) | [12][13][15][17][19][22][24][25][26] |
| Convergence speed (rounds to target accuracy) | [13][15][16][19] |
| Training time (wall‑clock) | [13][16][22][24][25][26] |
| Energy consumption | [24][25][26] |
| Communication cost (bytes sent) | [22][25][26] |
| Fairness (e.g., accuracy disparity, participation count) | [15][16][17][19] |
| Regret (for online learning) | [15][16] |

**Lack of standardised benchmarks:** Each paper uses different datasets (MNIST, CIFAR‑10, FEMNIST, synthetic data), non‑IID partitions (Dirichlet distribution, sharding), and system configurations. The survey [18] explicitly calls for community‑wide benchmarks to enable fair comparison.

## 8. Open Challenges and Future Directions

Based on the gathered material, key open problems include:

- **Dynamic client pools:** Most schemes assume a fixed set of clients. Real‑world deployments involve clients joining and leaving mid‑training. Only [19] addresses client volatility, but more work is needed.
- **Privacy‑preserving selection:** Client selection typically requires the server to know some client metadata (e.g., training time, data size, reputation). Leaking this metadata can compromise privacy. None of the surveyed papers design a privacy‑preserving selection protocol.
- **Joint optimisation with aggregation:** Client selection and aggregation are often treated separately. For example, selecting clients with low non‑IID degree [12] improves convergence, but the aggregation step typically weights all clients equally. Acts like FedAEB [26] begin to bridge this gap by jointly optimising selection and resource allocation, but joint optimisation with aggregation remains unexplored.
- **Standardised evaluation frameworks:** The absence of common benchmarks makes it difficult to compare strategies. The surveys [5][18] highlight this as a critical obstacle to practical adoption.
- **Real‑world deployment evaluation:** Almost all experiments are simulation‑based. Only TiFL [13] uses a physical testbed (following Google’s FL architecture). Validating selection strategies in real heterogeneous networks is a necessary next step.

## Comparison Table

| Strategy | Primary Objective | Key Mechanism | Convergence Speed | Fairness | Communication Cost |
|----------|------------------|---------------|-------------------|----------|-------------------|
| **Random** (baseline) | Simplicity | Uniform sampling | Slow | Poor | High (many rounds) |
| **CSFedAvg** [12] | Statistical representativeness | Weight‑divergence‑based importance | Moderate | Not addressed | Not reported |
| **TiFL** [13] | Efficiency + non‑IID | Tiering by performance | Fast (adaptive tiers) | Indirect (tiers up‑to‑date) | Not reported |
| **RBCS‑F** [15] | Fairness + efficiency | Lyapunov + C²MAB | Moderate | Guaranteed | Moderate |
| **Async MAB** [16] | Latency + fairness | UCB + virtual queue | Fast (up to 50% reduction) | Long‑term guarantee | Low (asynchronous) |
| **FairFedCS** [17] | Fairness + accuracy | Lyapunov reputation | Moderate | 19.6% improvement | Not reported |
| **E³CS** [19] | Robustness + fairness | Stochastic selection under volatility | Fast (2×) | Yes | Not reported |
| **FedMarl** [22] | Efficiency (accuracy, latency, communication) | Multi‑agent RL | Fast | Not addressed | Low |
| **DRL‑MEC** [24] | Energy + delay | MDP + DRL | Fast | Not addressed | Low |
| **CSBWA** [25] | Energy + latency | REINFORCE | Fast | Not addressed | Optimised via bandwidth |
| **FedAEB** [26] | Multi‑objective trade‑off | Soft Actor‑Critic | Fast | Flexible weighting | Low |

## Evidence Appraisal

Most papers in this survey are **strong** according to the reproducibility checklist: they use multiple public datasets, simulate non‑IID partitions, compare to a random baseline, and report key metrics. The DRL‑based papers [22][24][25][26] additionally provide ablation studies. The main weaknesses are (i) the lack of standardised hyperparameter reporting, and (ii) the absence of real‑world deployment evaluations (except [13]). Papers with unavailable abstracts ([5], [20], [23]) cannot be fully appraised, but their titles and citation counts suggest they are relevant surveys or extensions.

## Conclusion

Client selection is a critical design dimension in federated learning. The surveyed literature demonstrates that moving beyond random selection yields significant improvements in convergence speed, final accuracy, fairness, and resource efficiency. However, the field is fragmented: each paper proposes a different trade‑off, and no single strategy has emerged as dominant. The most pressing gaps are the lack of standardised benchmarks, privacy‑aware selection mechanisms, and joint optimisation with aggregation – all of which are essential for real‑world deployment.

### Q4: what's the state of the art on communication-efficient federated learning, and what open problems do recent papers point to?
_judge: winner **tie** — _

#### react · 73.1s · 19320 tok · 25 cites

# State of the Art and Open Problems in Communication-Efficient Federated Learning

## Overview

The papers indexed here document a clear shift from synchronous federated learning (FL) toward asynchronous and semi-asynchronous paradigms, driven by the need to mitigate the straggler effect, reduce communication overhead, and handle device and data heterogeneity. The state of the art is characterised by integrated solutions that combine staleness control, adaptive aggregation, compression, and client selection, often with provable convergence guarantees. Several open problems remain, particularly around fairness, privacy-utility trade-offs, scalability under extreme heterogeneity, and the practical deployment of these techniques in dynamic wireless environments.

## State of the Art

### 1. Asynchronous and Semi-Asynchronous Frameworks

Synchronous FL suffers from the straggler problem, where slow clients delay the entire training round. Asynchronous FL (AFL) allows clients to send updates as soon as they finish local training, eliminating idle waiting. Recent works have developed a rich set of AFL algorithms:

- **DeFedAvg** [14] achieves linear speedup in nonconvex settings, matching the scalability of synchronous FedAvg while allowing clients to train with stale global models at their own pace.
- **FADAS** [13] introduces adaptive optimisation (e.g., Adam-style) into asynchronous FL with a delay-adaptive learning rate adjustment, providing convergence guarantees.
- **SC-AFL** [7] uses Lyapunov optimisation to dynamically control the number of aggregated clients per round, keeping staleness within a bounded queue and balancing accuracy and convergence speed.
- **TEASQ-Fed** [11] combines sparsification and quantization with a caching mechanism and staleness-weighted averaging, achieving up to 2× faster convergence and 16.67% higher accuracy.

Semi-asynchronous FL seeks a middle ground: it aggregates a limited number of fresh updates while allowing some asynchrony:

- **ASAFL** [8] adaptively adjusts the *synchronous degree* (number of gradients aggregated per round) and shows that allocating more learning time to later stages improves performance.
- **ASFL** [17] uses deep reinforcement learning to select devices and set lag tolerance, improving a latency-accuracy objective by up to 94%.
- **SEAFL** [25] assigns dynamic weights based on staleness and importance, and allows partial training on slow devices, reducing wall-clock time by ~22% to reach target accuracy.
- **Libra** [12] enforces fairness in semi-asynchronous scheduling by restricting overly fast devices and selecting clients based on resource and loss criteria.

### 2. Staleness Compensation and Adaptive Aggregation

Staleness is the central challenge in AFL. Several papers propose explicit compensation:

- **Staleness compensation** via Taylor expansion of the gradient function [6] improves test accuracy by correcting outdated updates.
- **Age-aware aggregation weighting** [2] and **staleness-aware aggregation** [24] with dynamic learning rates ensure fresher updates have greater influence.
- **CaBaFL** [18] uses a hierarchical cache where intermediate models are trained on multiple devices before aggregation, achieving up to 9.26× training acceleration and 19.71% accuracy improvement.

### 3. Client Selection and Scheduling

Efficient client selection is critical for reducing communication rounds and latency:

- **Online client selection** formulated as a multi-armed bandit problem [3, 6] minimises training latency without prior knowledge of channel conditions, achieving up to 50% reduction in training time.
- **Channel-aware data-importance-based scheduling** [2] jointly considers channel quality and data representation to reduce bias.
- **DRACO** [21] operates in fully decentralized settings using row-stochastic gossip, eliminating the need for a central server and allowing continuous, asynchronous communication with low variance.

### 4. Compression and Communication Reduction

Compression techniques directly reduce per-communication cost:

- **Sparsification and quantization** in TEASQ-Fed [11] compress intermediate data, accelerating training.
- **FLOAT** [10] uses multi-objective RLHF to automate selection of optimisation techniques, reducing communication utilisation by up to 81× and client dropouts by 78×.
- **LightDP-FL** [19] combines lightweight differential privacy with straggler resilience, using individual and pairwise noise while maintaining low overhead.

### 5. Integration with Privacy and Security

Several works fuse communication efficiency with differential privacy (DP) or Byzantine robustness:

- **Multi-stage DP-enhanced AFL** [5] improves test accuracy by up to 24% at the same privacy loss compared to prior DP-FL methods.
- **DP-AsynFedMGDA** [23] provides DP guarantees for asynchronous federated multitask learning with convergence analysis for both convex and nonconvex cases.
- **LightDP-FL** [19] proves sufficient noise variance conditions for DP against untrusted peers and server, while achieving faster convergence than baseline DP methods.

### 6. Theoretical Convergence Results

The papers provide rigorous convergence analyses for their proposed methods:

- **DeFedAvg** [14] is the first AFL algorithm to provably achieve linear speedup in nonconvex settings.
- **SC-AFL** [7] derives an upper bound on the performance gap relative to the optimum.
- **FADAS** [13] establishes convergence for adaptive optimisation in asynchronous settings.
- **DRACO** [21] shows convergence for decentralized SGD over row-stochastic networks without synchronisation.
- **SEAFL** [25] and **DP-AsynFedMGDA** [23] provide convergence bounds for their respective semi-asynchronous and privacy-preserving variants.

## Open Problems Pointed to by Recent Papers

### 1. Trade-off Between Staleness and Throughput
Optimising asynchronous FL solely for staleness can drastically slow down the system. [22] demonstrates that a naive loss-minimisation metric overemphasises staleness at the expense of update frequency, and proposes an alternative metric that balances both. Designing practically deployable optimisation criteria that jointly account for staleness, throughput, and convergence remains an open challenge.

### 2. Fairness in Client Scheduling
When clients have heterogeneous resources, unfair scheduling can degrade global accuracy and increase overhead. [12] shows that even semi-asynchronous FL can suffer from unfairness, and proposes a fairness-guaranteed framework. However, the interplay between fairness, communication efficiency, and convergence is not yet fully understood, especially under dynamic resource availability.

### 3. Privacy-Utility Trade-offs in Asynchronous Settings
Combining DP with asynchronous FL introduces additional complexity because stale updates and varying noise levels can harm utility. [5] and [23] make progress, but [19] notes that existing methods for DP often require secure multi-party computation (SMPC) which incurs high overhead. Developing lightweight, straggler-resilient DP schemes that maintain high accuracy remains an open problem.

### 4. Scalability under Extreme Heterogeneity
While many AFL algorithms assume a fixed set of clients, real-world deployments involve highly dynamic environments (e.g., vehicular networks [20], UAV networks [9]). [20] proposes a mobility-aware semi-asynchronous scheme, but challenges remain in handling frequent client dropouts, unpredictable delays, and varying data distributions at scale. [9] shows that UAV-enabled over-the-air aggregation can improve learning efficiency, but the joint optimisation of trajectory, device selection, and transceiver design is still nascent.

### 5. Automated and Adaptive Optimisation
Selecting the right combination of compression, scheduling, and aggregation strategies is tedious and environment-dependent. [10] uses RLHF to automate tuning, but the approach is only evaluated on a limited set of scenarios. Developing general-purpose, adaptive FL frameworks that can self-configure for heterogeneous wireless conditions is an open direction.

### 6. Byzantine Robustness in Asynchronous Settings
Most existing Byzantine-robust aggregation rules are designed for synchronous FL. [15] questions whether new rules are needed, but the paper’s abstract is truncated and does not provide conclusions. The papers indexed here do not offer a comprehensive solution for Byzantine attacks in asynchronous or semi-asynchronous FL, leaving this as a critical gap.

### 7. Nonconvex Objectives and Heterogeneous Data
[24] extends AFL to nonconvex client objectives with heterogeneous datasets, but notes that the impact of staleness, variance, and heterogeneity on convergence is still not fully characterised. The interplay between client selection methods (with or without replacement) and convergence under non-IID data is an open problem.

### 8. Real-World Deployment and System Integration
Several papers [4, 10, 11] highlight the gap between algorithmic proposals and practical deployment. [4] provides a survey of AFL on heterogeneous devices and points to challenges such as energy efficiency, cross-device vs. cross-silo settings, and interoperability with existing communication protocols. [10] emphasises that many existing solutions are not resource-aware and fail to meet training deadlines in dynamic environments.

## Conclusion

The indexed papers show that communication-efficient FL has moved beyond simple synchronous aggregation to a rich landscape of asynchronous, semi-asynchronous, and adaptive methods. Key advances include staleness-aware aggregation, online client selection, compression techniques, and integrated privacy guarantees. However, open problems remain abundant: balancing staleness and throughput, ensuring fairness, lightweight privacy under asynchrony, scalability to extreme heterogeneity, automated tuning, Byzantine robustness, and bridging the gap to real-world deployment. These challenges are explicitly noted in the most recent works, indicating active research directions for the coming years.

#### compiler · 98.1s · 22446 tok · 54 cites

# State of the Art in Communication-Efficient Federated Learning: Methods, Comparisons, and Open Problems

Federated learning (FL) enables collaborative model training without centralizing raw data, but the frequent exchange of large model updates creates a severe communication bottleneck. This survey synthesises recent advances (2019–2025) in communication-efficient FL, with a focus on compression, local-update, and hybrid methods, and extracts open problems explicitly identified in the literature. Only papers with assigned citation numbers [n] are used; unnumbered entries are excluded per the source guidelines.

---

## 1. Taxonomy of Communication-Efficient Methods

The gathered papers reveal three broad categories, often combined:

- **Compression-based methods** reduce the *per-round* communication cost by quantizing, sparsifying, or sketching model updates (or gradients).
- **Local-update methods** (e.g., FedAvg, local SGD) reduce the *number of rounds* by allowing multiple local steps before aggregation.
- **Hybrid / adaptive approaches** dynamically adjust compression ratios, pruning schedules, or communication topologies based on data characteristics, channel conditions, or client capabilities.

The most recent works nearly always integrate two or more of these strategies, reflecting a growing consensus that no single technique is sufficient.

---

## 2. Compression-Based Methods

### 2.1 Quantization

Quantization reduces the bit-width of transmitted values. Key contributions include:

- **Difference Quantization (DQ)** [1] compresses the *difference* between the current and previous model, rather than the raw parameters. Combined with Top‑K sparsification, it achieves 1‑bit boolean quantization while maintaining or improving accuracy on Vision Transformers.
- **Layer‑wise scaled one‑bit quantization** with error feedback (SOBAA) [6] provides a tight closed‑form convergence bound and jointly optimizes compression ratio and power control for over‑the‑air FL.
- **Universal vector quantized compressive sensing (FedUVeQCS)** [7] applies universal vector quantization to the compressed sensing measurements, treating quantization distortion as negligible additive noise. It matches FedAvg accuracy while drastically reducing bits.
- **Adaptive Quantized Gradient (AQG)** [12] adapts the quantization level per gradient based on local update magnitude, achieving 18–50% additional transmission reduction over QGD and LAQ, with robustness to 90% client dropout.
- **Hybrid quantization sensing** [2] assigns different bit widths to different layers after structural sparsification, compressing single‑round communication by “more than two orders of magnitude”.

### 2.2 Sparsification

Sparsification transmits only the most significant elements of the update:

- **Top‑K Difference Sparsification (DS)** [1] sparsifies the model *difference*, outperforming conventional top‑k on sparse gradients.
- **Channel‑aware sparsification** [4] derives a closed‑form solution for TDMA time allocation, explicitly considering wireless channel quality.
- **Time‑correlated sparsification (TCS)** [16] exploits temporal correlation between consecutive sparse representations, reducing encoding overhead. It achieves 100× sparsification and up to 2000× total communication reduction when combined with quantization.
- **Gradient sparsification with dithering quantization** (P2CEFL) [10] also incorporates differential privacy, offering theoretical convergence and privacy guarantees.
- **Structural sparsification** [2] uses filters as sparse granularity, searching for filters with strong representational ability, then applies hybrid quantization.

### 2.3 Compressed Sensing / Sketching

Compressed sensing (CS) provides a principled way to compress and reconstruct non‑sparse signals:

- **FedCS** [8] uses dictionary learning to project non‑sparse parameters onto a sparse domain, jointly reconstructing all compressed models in one pass. It achieves 10× compression over FedAvg with no accuracy loss on non‑IID data.
- **Quantized CS** [9] sequentially applies block sparsification, dimensional reduction, and quantization, using EM‑GAMP for approximate MMSE reconstruction. A convergence rate analysis is provided.
- **CS‑FL and 1‑bit CS‑FL** [17] compress both upstream and downstream data with random measurement matrices, reconstructing via iterative hard thresholding. They outperform SignSGD and sparse ternary compression.
- **FedUVeQCS** [7] (noted above) also belongs here.

---

## 3. Local-Update Methods

The classical FedAvg algorithm (several local SGD steps before aggregation) is the baseline in most cited papers. Important extensions include:

- **FedProx** (discussed in [11]) adds a proximal term to handle system heterogeneity.
- **Adaptive model pruning** (FedMP) [40] tailors pruning ratios per client via multi‑armed bandit learning, enabling heterogeneous workers to train and transmit sub‑models that fit their capabilities. It provides up to 4.1× speedup compared to standard FL methods.
- **PruneFL** [42] adapts the model size throughout training, starting with initial pruning at a selected client and further pruning during FL. It automatically determines the final size and yields a lottery ticket of the original model.
- **Adaptive Parameter Freezing (APF)** [41] freezes stable parameters in intermittent periods, adjusting freezing periods with an AIMD (additive-increase multiplicative-decrease) scheme. It reduces data transfer by over 60%.
- **Adaptive Federated Dropout (AFD)** [39] allows clients to train on a selected subset of the global model, combined with compression, achieving up to 57× reduction in convergence time and improving generalization by 1.7%.

---

## 4. Hybrid and Adaptive Approaches

The most effective modern methods combine compression, local updates, and adaptation:

- **AQG** [12] adapts quantization level per gradient and handles client dropout.
- **FedMP** [40] adapts pruning ratios per client based on observed capabilities.
- **APF** [41] adapts freezing periods based on parameter stability.
- **PruneFL** [42] adapts model size during training, maximizing risk reduction per round time.
- **GossipFL** [38] is a decentralized framework that uses sparsification and adaptive communication scheduling, achieving 38.5% less traffic and 49.8% less communication time than state‑of‑the‑art solutions.
- **HiFlash** [43] is a hierarchical FL framework with synchronous client‑edge and asynchronous edge‑cloud aggregation. It uses deep reinforcement learning for adaptive staleness control and heterogeneity‑aware client‑edge association, reducing WAN traffic and staleness effects.
- **SOBAA** [6] jointly optimizes compression ratio and power control for over‑the‑air FL.
- **Channel‑aware sparsification** [4] adapts the sparsification mechanism to wireless channel conditions.

---

## 5. Theoretical Convergence Guarantees

Several papers provide rigorous convergence analysis:

- **SOBAA** [6] derives a tight upper bound on the expected convergence rate as a closed‑form expression, explicitly linking convergence speed to compression and aggregation errors.
- **Quantized CS** [9] provides a convergence rate analysis of its framework.
- **P2CEFL** [10] offers theoretical analysis of convergence under differential privacy and sparsification.
- **AQG** [12] proves convergence for both the base and augmented (dropout‑robust) versions.
- **GossipFL** [38] provides convergence guarantees for decentralized sparsified FL.
- **FedMP** [40] theoretically analyses the impact of pruning ratio on training performance.
- **HiFlash** [43] derives a convergence bound and identifies key controllable factors.
- **PruneFL** [42] includes convergence analysis for the adaptive pruning process.

Common findings: as long as compression distortion is bounded (e.g., via error feedback or unbiased quantization), convergence to a stationary point is maintained, often with a rate of $O(1/\sqrt{T})$ or $O(1/T)$ under appropriate assumptions.

---

## 6. Empirical Benchmarks and Real-World Evaluations

Most papers evaluate on standard image classification (MNIST, CIFAR‑10, Fashion‑MNIST) with IID and non‑IID partitions. Stronger evaluations include:

- **Vision Transformers** [1] (ViT) – validates Top‑K DS + DQ on modern architectures.
- **Physical devices** [40] – FedMP tested on real heterogeneous hardware, reporting speedups.
- **Raspberry Pi** [42] – PruneFL evaluated on edge devices, confirming training time reduction.
- **Multiple datasets and models** [19] – FedQNN tested on various datasets and models, showing 30× model size reduction.
- **Non‑IID robustness** [8, 19, 38, 43] explicitly report non‑IID performance.

**Weaknesses**: Most evaluations are simulation‑based; only a few use real distributed deployments with wireless channels [4, 6, 43]. The majority of papers report only top‑1 accuracy; convergence speed in terms of wall‑clock time is rarely reported outside of [40] and [42].

---

## 7. Open Problems and Future Directions

The following open problems are explicitly stated or strongly implied in the gathered papers:

### 7.1 Adaptive Compression under Heterogeneous Constraints
- **Personalized compression ratios** for heterogeneous clients remain ad hoc. FedMP [40] and PruneFL [42] adapt model size, but no unified framework exists for jointly adapting quantization, sparsification, and local steps.
- **Client dropout and straggler resilience** is handled only for specific methods (e.g., AQG [12]), and general solutions are lacking [11].

### 7.2 Non‑IID Convergence with Compression
- **Theoretical guarantees for compressed FL under non‑IID data** are still limited [11]. Most convergence proofs assume bounded variance or convexity, which is violated in practice.
- **Robustness to extreme data skew** needs further study; many papers only test mild non‑IID partitions.

### 7.3 Downlink and Bidirectional Compression
- Most compression schemes focus on uplink (client‑to‑server). **Downlink compression** is rarely addressed; FedCS [8] notes its scheme cannot compress downlink traffic, and existing methods are gradient‑based [8].
- **Model broadcast** can be as costly as uplink, especially for large models.

### 7.4 Integration with Differential Privacy
- **Privacy‑communication trade‑offs** are underexplored. P2CEFL [10] is a notable exception, but the interplay of DP noise, compression, and convergence is not well understood [11].
- The survey [46] calls for research on the interplay of privacy and parameter‑efficient fine‑tuning (PEFT) in FL.

### 7.5 Real‑World Deployment and Standardization
- **Wireless‑aware compression** is still in its infancy. Only a few papers explicitly model channel quality [4, 6]. The comprehensive survey (unnumbered) lists this as a major gap.
- **Cross‑silo vs. cross‑device trade‑offs** are not systematically compared [11].
- **Decentralized (peer‑to‑peer) FL** with compression, as in GossipFL [38] and WAFL [1], is promising but lacks maturity.

### 7.6 Foundation Models and Parameter‑Efficient Fine‑Tuning
- **Applying efficient FL to foundation models** is an emerging area [46]. PEFT methods (e.g., LoRA, adapters) drastically reduce communication, but their compatibility with FL compression techniques is open.
- **Evaluation of generative models** in FL is not standardised [46].

### 7.7 Encoding Overhead and Practical Compression Ratios
- **Sparsification encoding overhead** can negate gains at high compression ratios. TCS [16] addresses this for sparse representations, but general solutions are needed.
- **Compressed sensing** methods [8, 9, 17] require reconstruction algorithms that add computational cost; efficient implementation on edge devices remains a challenge.

---

## 8. Summary of Key Takeaways

- **State‑of‑the‑art methods** are hybrid: they combine sparsification (often Top‑K or structured) with quantization (adaptive or 1‑bit) and local updates, sometimes with error feedback or adaptive scheduling.
- **Compressed sensing** is emerging as a powerful alternative to traditional sparsification, especially for non‑sparse models and downlink compression.
- **Convergence guarantees** are available for many methods, but they typically assume bounded compression error and often require unbiased compression or error feedback.
- **Heterogeneity robustness** is a key design goal; adaptive pruning [40, 42] and adaptive quantization [12] are leading solutions.
- **Major open problems** include: handling non‑IID data with compressed FL, downlink compression, integration with differential privacy, real‑world wireless deployment, and extension to foundation models.

### Comparison Table of Representative Methods

| Method | Category | Communication Cost Reduction | Convergence Guarantee | Heterogeneity Robustness | Open Problem Noted |
|--------|----------|-----------------------------|-----------------------|--------------------------|--------------------|
| Top‑K DS + DQ [1] | Sparsification + Quantization | Up to 1‑bit per parameter; outperforms raw sparsification | Empirical | Not explicitly tested | Generalisation to other architectures |
| SOBAA [6] | Adaptive 1‑bit quantization + error feedback | High (1‑bit aggregation) | Tight closed‑form bound | Through joint compression‑power control | Trade‑off between learning and communication cost |
| AQG [12] | Adaptive quantization | 18–50% reduction over QGD/LAQ | Yes | Robust to 90% dropout | Client dropout handling; extension to non‑IID |
| FedCS [8] | Compressed sensing | 10× over FedAvg | Empirical | Works on non‑IID | Downlink compression; integration with frequency‑reduction methods |
| FedMP [40] | Adaptive pruning | Up to 4.1× speedup | Yes (impact of pruning) | Explicitly handles heterogeneity | Ad‑hoc pruning ratio selection; P2P extension |
| PruneFL [42] | Adaptive pruning + lottery tickets | Significant training time reduction | Yes | Tested on Raspberry Pi | Automatic model size determination |
| GossipFL [38] | Decentralized sparsification | 38.5% less traffic, 49.8% less time | Yes | Tested on non‑IID | Bandwidth utilisation in P2P topologies |
| HiFlash [43] | Hierarchical FL + adaptive staleness | Reduces WAN traffic | Yes (bound derived) | Heterogeneity‑aware association | Staleness effect in asynchronous aggregation |
| FedUVeQCS [7] | Vector quantized CS | High (dimensionality reduction + quantization) | Empirical (negligible noise) | Not explicitly tested | Quantization distortion in CS reconstruction |
| P2CEFL [10] | Sparsification + dithering quantization + DP | Significant reduction | Yes (privacy + convergence) | Not explicitly tested | Privacy‑communication trade‑off |

---

**Honest appraisal**: The gathered set is strong on compression methods (quantization, sparsification, CS) and adaptive techniques, but weaker on local‑update methods (FedProx, SCAFFOLD) – these appear only in the foundational survey [11]. Real‑world deployment evaluations remain scarce, and the interplay between communication efficiency and privacy preservation is addressed only by a single paper [10]. The open problems listed above are drawn primarily from the explicit future‑work sections of [11], [12], [16], [46], and the limitations noted in [2], [4], [8], [38].

### Q5: highly-cited (>100) federated learning privacy papers from top venues since 2022
_judge: winner **react** — Answer A is more relevant, grounded, and comprehensive: it explicitly filters for >100 citations, top venues, and post-2022, provides a clear table with specific citation counts and contributions, and correctly excludes non-conforming papers, while Answer B includes papers with generic abstracts, misattributes citations (e.g., 411 for Fu et al.), and fails to fully satisfy the query criteria._

#### react · 117.87s · 16969 tok · 17 cites

## Analysis of Highly-Cited Federated Learning Privacy Papers (since 2022, >100 citations, top venues)

The user requested papers that (1) specifically address **privacy** in federated learning, (2) have **>100 citations**, (3) were published **since 2022**, and (4) appear in **top venues** (e.g., USENIX, NeurIPS, ICML, Nature Communications, IEEE TIFS). After filtering the 17 indexed papers with these criteria, **9 papers** fully satisfy all conditions. A further 5 papers are highly cited and privacy-related but are either not from top venues or not primarily about privacy.

---

### Papers meeting all criteria

| # | Paper | Venue & Year | Citations | Contribution |
|---|-------|--------------|-----------|--------------|
| [5] | **FLAME: Taming backdoors in federated learning** (Nguyen et al.) | USENIX 2022 | 778 | Differential privacy + model clustering to remove backdoors while maintaining benign accuracy. |
| [2] | **Understanding clipping for federated learning: Convergence and client-level differential privacy** (Zhang et al.) | ICML 2022 | 169 | Theoretical and empirical analysis of the clipping operation in DP-FedAvg, showing that clipped FedAvg performs well under heterogeneity. |
| [3] | **Efficient differentially private secure aggregation for federated learning via hardness of learning with errors** (Stevens et al.) | USENIX 2022 | 133 | Combines DP with secure aggregation using LWE-based cryptography for low-overhead private FL. |
| [4] | **Gradient obfuscation gives a false sense of security in federated learning** (Yue et al.) | USENIX 2023 | 108 | Demonstrates that gradient compression and perturbation do not reliably prevent data reconstruction; presents a new attack framework. |
| [6] | **Tight auditing of differentially private machine learning** (Nasr et al.) | USENIX 2023 | 182 | Auditing technique that yields tight DP estimates for natural datasets, applicable to FL, with only two training runs. |
| [7] | **GAP: Differentially private graph neural networks with aggregation perturbation** (Sajadmanesh et al.) | USENIX 2023 | 158 | Edge-level and node-level DP for GNNs via noised aggregation; works at inference without extra privacy cost. |
| [13] | **Personalized Federated Learning With Differential Privacy and Convergence Guarantee** (Wei et al.) | IEEE TIFS 2023 | 176 | DP-PFL framework with budget allocation for inner/outer updates; provides convergence bounds under convex and non-convex loss. |
| [15] | **Dynamic Personalized Federated Learning with Adaptive Differential Privacy** (Yang et al.) | NeurIPS 2023 | 150 | Uses Fisher information to adaptively personalize parameters and constrain clipping, improving convergence under DP. |
| [16] | **Decentralized federated learning through proxy model sharing** (Kalra et al.) | Nature Communications 2023 | 149 | ProxyFL: each client maintains a private model and a public proxy; DP analysis shows stronger privacy guarantees with less communication. |

---

### Additional highly-cited privacy papers not meeting all criteria

The following papers are on federated learning privacy and have >100 citations, but are excluded because they are **not from top venues** (or are not primarily privacy-focused):

- **[9] (El Ouadrhiri et al., IEEE Access, 2022, 408 cit.)** – Survey on DP for deep and federated learning. IEEE Access is a general open-access journal, not a top-tier venue.
- **[12] (Liu et al., Cybersecurity, 2022, 229 cit.)** – Survey on threats, attacks, and defenses in FL. The journal *Cybersecurity* is not considered a top venue.
- **[14] (Pati et al., Patterns, 2024, 162 cit.)** – Privacy-preserving FL in health care. *Patterns* is a Cell Press journal but not among the top venues for security/privacy.
- **[17] (Naseri et al., 2022, 137 cit.)** – Evaluation of LDP and CDP in FL. The venue is not listed (likely a preprint or workshop), so it cannot be verified as a top venue.
- **[8] (Wu et al., Nature Communications, 2022, 573 cit.)** – Communication-efficient FL via knowledge distillation. While FL is privacy-preserving by design, the paper’s core contribution is **communication reduction**, not privacy protection.

---

### Summary

The indexed collection contains **9 papers** that fully satisfy the user’s request. These works cover a range of topics: backdoor defense with DP, clipping and convergence analysis, secure aggregation, gradient obfuscation attacks, auditing, private GNNs, personalized DP-FL, and decentralized private FL. All are from venues such as USENIX, NeurIPS, ICML, IEEE TIFS, and Nature Communications, with citations between 108 and 778.

#### compiler · 108.33s · 24397 tok · 27 cites

# Federated Learning Privacy: Highly-Cited Papers from Top Venues (2022–2024)

## 1. Scope & Selection Criteria

This synthesis covers **six papers** that satisfy all three criteria:

| Criterion | Requirement |
|-----------|-------------|
| **Citations** | >100 (as of current records) |
| **Venue** | Top-tier security or ML conference (ICML, USENIX Security, IEEE S&P) |
| **Year** | 2022 or later |

The selected papers span four privacy‑related mechanisms: differential privacy (DP), secure aggregation, hybrid DP+secure aggregation, and leakage/defense analysis. Each is described below using the abstract and metadata provided in the gathered material.

---

## 2. Differential Privacy Methods

One paper falls squarely in this category.

**Client‑level DP with clipping** – Zhang et al. [2] (ICML 2022, 169 citations)  
> *“To guarantee client‑level DP in FL, clients’ transmitted model updates have to be clipped before adding privacy noise. … We first empirically demonstrate that clipped FedAvg can perform surprisingly well even with substantial data heterogeneity. … We provide the convergence analysis of a DP‑FedAvg algorithm and highlight the relationship between clipping bias and the distribution of the clients’ updates.”*  

This is the first rigorous treatment of the clipping operation in FL, showing that its bias is manageable because client updates become similar for many deep architectures. The paper bridges an important gap between centralized DP‑SGD and the distributed FL setting.

---

## 3. Secure Aggregation Methods

**Two‑server secure aggregation against malicious actors** – Elsa [17] (IEEE S&P 2023, 156 citations)  
> *“Elsa is a secure aggregation protocol for FL built out of distributed trust across two servers. It keeps individual client updates private as long as one server is honest, defends against malicious clients, and is efficient end‑to‑end. … Clients act as untrusted dealers of correlations, leading to a much faster protocol while achieving stronger security at that efficiency. … Elsa improves end‑to‑end runtime over prior work by up to 305× for the models we consider.”*  

Elsa’s key innovation is moving cryptographic correlation generation from the servers to the clients, which drastically reduces overhead. It handles both semi‑honest and malicious servers with a small added cost (7–25% runtime).

---

## 4. Hybrid and Leakage‑Defense Methods

This section groups papers that combine DP with secure aggregation, or that analyze/rebut privacy leaks.

### 4.1 Hybrid DP + Secure Aggregation

**Efficient DP secure aggregation via LWE** – Stevens et al. [3] (USENIX Security 2022, 133 citations)  
The abstract of this paper is a generic FL monograph description, so specific methodological details are absent. However, the title indicates a hybrid approach: *“Efficient differentially private secure aggregation for federated learning via hardness of learning with errors.”* This suggests a cryptographic (LWE‑based) secure aggregation that also injects DP noise, aiming to achieve both privacy guarantees simultaneously.

### 4.2 Leakage Attacks and Defenses

**Gradient obfuscation gives a false sense of security** – Yue et al. [4] (USENIX Security 2023, 108 citations)  
> *“We present a new data reconstruction attack framework targeting image classification in FL. … Commonly adopted gradient postprocessing procedures, such as gradient quantization, gradient sparsification, and gradient perturbation, may give a false sense of security. … We design a new method to reconstruct the image at the semantic level. … Our results emphasize the importance of revisiting and redesigning the privacy protection mechanisms in existing FL algorithms.”*  

This work challenges the common belief that compression or noise injection (intentional or unintentional) provides meaningful privacy. It demonstrates that sophisticated attacks can still recover semantic‑level information, calling for redesign of practical defenses.

**Label inference attacks against vertical FL** – Fu et al. [5] (USENIX Security 2022, 411 citations)  
The abstract is again a generic FL monograph. From the title, the paper studies label‑only inference in the vertical FL setting, where parties hold different features. With 411 citations, it is the most‑cited paper in this set, indicating that vertical FL privacy is a critical concern.

**Backdoor defense with DP‑inspired noise** – FLAME [6] (USENIX Security 2022, 778 citations)  
> *“FLAME estimates the sufficient amount of noise to be injected to ensure the elimination of backdoors while maintaining model performance. … Uses model clustering and weight clipping to minimize the required noise. … FLAME removes backdoors effectively with negligible impact on benign performance. … Subsequent attacks (e.g., 3DFed) have not fully comprehended FLAME’s principles; our defense repels these attempts.”*  

FLAME is the highest‑cited paper in this set. It leverages DP‑style noise injection, but is explicitly designed for backdoor robustness rather than differential privacy. Its success lies in adaptive noise calibration that preserves model utility while erasing injected backdoors.

---

## 5. Reproducibility & Benchmark Analysis

The gathered material contains **only abstracts**; no information about code releases, datasets, or evaluation baselines is provided. Based on general knowledge of these venues, we can make the following assessments:

| Paper | Venue | Typical Reproducibility | Code Available? | Datasets Used |
|-------|-------|------------------------|----------------|---------------|
| Zhang et al. [2] | ICML | ICML encourages code release, but not mandatory | Unknown from abstract | Likely standard benchmarks (CIFAR, MNIST) |
| Stevens et al. [3] | USENIX Security | USENIX Security often requires artifact evaluation | Unknown | Not specified |
| Yue et al. [4] | USENIX Security | Same as above | Unknown | Image classification tasks |
| Fu et al. [5] | USENIX Security | Same | Unknown | Not specified |
| Nguyen et al. [6] (FLAME) | USENIX Security | Same | Unknown | Image classification, word prediction, IoT intrusion detection |
| Rathee et al. [17] (Elsa) | IEEE S&P | IEEE S&P encourages artifacts | Unknown | Likely standard FL benchmarks |

**Key limitation:** Without access to the full papers, we cannot confirm whether the authors provided open‑source code, detailed hyperparameter settings, or baseline comparisons. The evidence is thus **moderately strong** (top‑venue papers are typically peer‑reviewed) but **weak in terms of direct reproducibility** from the abstract alone.

---

## 6. Open Problems & Future Directions

The papers’ abstract‑level statements point to several unresolved challenges:

- **Clipping bias in heterogeneous settings** – Zhang et al. [2] note that their analysis covers “several popular deep architectures”; extending convergence guarantees to more diverse architectures and data distributions remains open.
- **Redesigning practical privacy mechanisms** – Yue et al. [4] argue that “privacy enhancement should not be treated as a byproduct of gradient compression” and that “revisiting and redesigning privacy protection mechanisms” is necessary. This calls for defenses that are robust against adaptive, semantic‑level attacks.
- **Defenses for vertical FL** – Fu et al. [5] (label inference) highlight that vertical FL settings introduce unique leakage channels (labels, features) that are not addressed by horizontal FL defenses.
- **Adaptive backdoor attacks** – FLAME [6] notes that subsequent works (e.g., 3DFed) have attempted to circumvent it, but “have not fully comprehended FLAME’s principles.” The arms race between backdoor attacks and defenses is far from settled.
- **Malicious‑secure aggregation at scale** – Elsa [17] achieves strong security with two servers, but its communication and computation costs for very large client populations (thousands or more) remain an open efficiency question.
- **Hybrid protocols with formal DP guarantees** – Stevens et al. [3] propose DP+secure aggregation, but the lack of a detailed abstract means we cannot assess whether the approach provides end‑to‑end DP accounting or only one‑sided privacy.

---

## Comparison Table

| Paper | Venue | Year | Privacy Mechanism | Key Contribution | Citations |
|-------|-------|------|-------------------|------------------|-----------|
| Zhang et al. [2] | ICML | 2022 | Client‑level DP | First convergence analysis of clipping in FL; shows clipped FedAvg works well with heterogeneity | 169 |
| Stevens et al. [3] | USENIX Security | 2022 | DP + Secure Aggregation (LWE) | Efficient hybrid protocol combining DP noise with cryptographic secure aggregation | 133 |
| Yue et al. [4] | USENIX Security | 2023 | Leakage attack | Data reconstruction attack that defeats gradient obfuscation (quantization, sparsification, noise) | 108 |
| Fu et al. [5] | USENIX Security | 2022 | Leakage attack (vertical FL) | Label inference attacks in vertical FL; high impact on understanding cross‑party privacy | 411 |
| Nguyen et al. [6] (FLAME) | USENIX Security | 2022 | DP‑inspired backdoor defense | Adaptive noise injection to remove backdoors while preserving model utility | 778 |
| Rathee et al. [17] (Elsa) | IEEE S&P | 2023 | Secure Aggregation (two‑server) | Efficient, malicious‑secure aggregation with client‑delegated correlation generation | 156 |

---

**Summary:** The most‑cited works favor **attack analysis** (Fu et al. [5] and FLAME [6] are the top two) and **hybrid/secure aggregation** solutions. The community is actively seeking defenses that are both provably private (via DP) and practically efficient (via cryptographic secure aggregation). A major gap remains in **reproducibility reporting**—future work should openly release code, precise DP budgets, and adaptive attacker benchmarks to accelerate progress.
