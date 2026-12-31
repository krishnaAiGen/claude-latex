"""Edits people in each field ask for, as the exact (old, new) a correct AI would send.

Each list is applied in order without re-reading, then the paper must still compile.
"""
E = {
    "cs_ieee": [
        # The edit that was scrambled in production.
        (r"Table~\ref{tab:baselines} reports", r"Table~\ref{tab:baselines} (Fig.~\ref{fig:baselines}) reports"),
        ("\\end{tabular}\n\\end{table}\n",
         "\\end{tabular}\n\\end{table}\n\\begin{figure}[t]\n\\centering\\rule{4cm}{2cm}\n"
         "\\caption{Table~\\ref{tab:baselines} as bars}\\label{fig:baselines}\n\\end{figure}\n"),
        (r"$k$-NN ($k=15$) & 0.814 & 0.825 & 0.884 & 0.835 \\", r"$k$-NN ($k=15$) & 0.814 & 0.825 & \textbf{0.884} & 0.835 \\" "\nSVM & 0.829 & 0.850 & 0.891 & 0.846 \\\\"),
        (r"f_3(x_j)]^{\top} \in [0,1]^3 .", r"f_3(x_j), f_4(x_j)]^{\top} \in [0,1]^4 ."),
        (r"\State \Return $g$", "\\State fit $g$ on $\\mathbf{z}$\n\\State \\Return $g$"),
    ],
    "mathematics": [
        (r"\det M \neq 0$.", r"\det M = ad - bc \neq 0$."),
        (r"3n+1 & \text{if } n \text{ is odd}. \end{cases}", r"3n+1 & \text{if } n \text{ is odd}, \\ 0 & \text{if } n = 0. \end{cases}"),
        (r"\arrow[d, "'"\\beta"]'.replace("\\\\", "\\"), r"\arrow[d, "'"\\beta" description]'.replace("\\\\", "\\")),
        ("in every degree", "in every degree $i \\geq 1$ – à la Poincaré"),
        (r"\begin{corollary}", "\\begin{corollary}[Čech version]\\label{cor:cech}"),
    ],
    "physics": [
        (r"e^{-2|\alpha|^2}", r"\exp(-2\lvert\alpha\rvert^2)"),
        (r"\frac{1}{2}\left\{\hat{a}^\dagger\hat{a},\rho\right\}", r"\tfrac{1}{2}\left\{\hat{a}^\dagger\hat{a},\rho\right\}_{+}"),
        (r"Loss & $\kappa/2\pi$ & 10.2 kHz \\", "Loss & $\\kappa/2\\pi$ & 10.2 kHz \\\\\nPump & $\\epsilon_2/2\\pi$ & 17.5 MHz \\\\"),
        ("15~mK –", "15~mK (Ångström-clean surface) –"),
    ],
    "chemistry": [
        (r"\ce{N2 + 3 H2 <=> 2 NH3}", r"\ce{N2 + 3 H2 <=>[\text{Fe}] 2 NH3}"),
        (r"\ce{SO4^2-}", r"\ce{SO4^2-}, permanganate is \ce{MnO4-}"),
        (r"\qty{840}{\celsius}", r"\qtyrange{840}{860}{\celsius}"),
        (r"\chemfig{*6(-=-(-COOH)=-=)}", r"\chemfig{*6(-=-(-COOH)=(-OH)-=)}"),
        (r"\ce{Et2O} & 72.1 & 250 \\", "\\ce{Et2O} & 72.1 & 250 \\\\\nToluene & 64.0 & 273 \\\\"),
    ],
    "biology": [
        ("Drosophila melanogaster is", r"\textit{Drosophila melanogaster} is"),
        ("10~\\textmu M", "25~\\textmu M"),
        (r"\citet[see][p.~12]{raftery2003}", r"\citet[see][pp.~12--14]{raftery2003}"),
        (r"$p < 0.05$", r"$p < 0.01$, Šidák-corrected"),
        (r"\textit{Medea} & $1.08 \pm 0.20$ & 0.41 \\", "\\textit{Medea} & $1.08 \\pm 0.20$ & 0.41 \\\\\n\\textit{Tkv}\\tnote{a} & $-1.90 \\pm 0.31$ & 0.02 \\\\"),
    ],
    "medicine": [
        ("$P<0.001$", "$P=0.0004$"),
        (r"Male & 96 (46.6) & 102 (49.5) \\", "Male & 96 (46.6) & 102 (49.5) \\\\\nBMI, kg/m\\textsuperscript{2} & & 31.2 (4.0) & 30.9 (4.2) \\\\"),
        (r"\draw[->] (b) -- (d);", "\\draw[->] (b) -- (d);\n\\node[below=2mm of c] {12 lost (5.8\\%)};"),
        ("80\\% power", "90\\% power – as pre-registered –"),
    ],
    "economics": [
        (r"A \$1 rise in the hourly minimum (from \$10 to \$11)", r"A \$1.50 rise in the hourly minimum (from \$10 to \$11.50)"),
        (r"Treat $\times$ Post & -0.012\sym{**} & -0.009\sym{*} \\", r"Treat $\times$ Post & -0.012\sym{***} & -0.009\sym{**} \\"),
        (r"\tau_t + \varepsilon_{ict} .", r"\tau_t + \eta_c t + \varepsilon_{ict} ."),
        (r"see \citealp{bertrand2004}.", r"see \citealp{bertrand2004}, and Côté (n.d.)."),
    ],
    "linguistics": [
        (r"\textsc{ptcp}-see-\textsc{ptcp} \\", r"\textsc{pst}-see-\textsc{pst} \\"),
        (r"\Tree [.S [.NP [.D the ] [.N man ] ]", r"\Tree [.TP [.DP [.D the ] [.N man ] ]"),
        (r'\textipa{["t\*ri:]}', r'\textipa{["t\super h\*ri:]}'),
        ("`The man saw the dog.'", "`The man saw the dog – once.'"),
    ],
    "history": [
        ("“a war without battles”.\\footcite[23]{clark2006}", "“a war without battles, but not without casualties”.\\footcite[23--24]{clark2006}"),
        ("its meaning, however, shifted.", "its meaning – however – shifted."),
        ("„Nach Canossa gehen wir nicht", "„[N]ach Canossa gehen wir nicht"),
        ("1873–1875", "May 1873–July 1875"),
    ],
    "engineering": [
        (r"to[R, l=$R_1$] (3,2)", r"to[R, l=$R_1$] (1.5,2) to[L, l=$L_1$] (3,2)"),
        (r"-\omega_n^2 & -2\zeta\omega_n", r"-\omega_n^2 & -2\zeta\omega_n - \mu"),
        (r"\SI{4.7}{\kilo\ohm}", r"\SI{4.7(1)}{\kilo\ohm}"),
    ],
    "logic": [
        (r"\BinaryInfC{$\Gamma \vdash B$}", "\\BinaryInfC{$\\Gamma \\vdash B$}\n\\RightLabel{\\scriptsize(weak)}\n\\UnaryInfC{$\\Gamma, C \\vdash B$}"),
        (r'    path = "C:\new\table"   # not \ref{nothing}', r'    path = r"D:\new\table"  # 7 % of \ref{nothing}'),
        ("discards 50\\% of", "discards ≈ 50\\% of".replace("≈", r"$\approx$")),
    ],
    "chinese": [
        ("近年来，深度学习取得了显著进展。", "近年来，深度学习（尤其是 Transformer）取得了显著进展。"),
        ("本文方法 & 0.93", r"本文方法 & \textbf{0.93}"),
        ("Метод описан", "Метод подробно описан"),
        (r"L = -\sum_i y_i \log p_i .", r"L = -\frac{1}{N}\sum_i y_i \log p_i ."),
    ],
    "thesis": [("\\appendix\n", "\\appendix % Anhänge – Daten\n")],
    "slides": [
        (r"\item<2-> It is warming by $0.11\,^\circ$C per decade", "\\item<2-> It is warming by $0.11\\,^\\circ$C per decade\n\\item<3-> El Niño adds noise – a lot"),
        ("1990s & 60", "1990s & 62"),
        ("trend = np.polyfit(t, q, 1)  # 100%", "trend = np.polyfit(t, q, 2)  # 95% CI"),
    ],
}
