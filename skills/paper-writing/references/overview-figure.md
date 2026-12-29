# Overview figure design (Figure 1)

Use this guide when creating or revising a paper-wide visual overview (typically Figure 1 accompanying the introduction) in methods, computational, or systems papers. Adapt colors, aspect ratio, or fonts when the target venue mandates a strict template or single-column width.

## Purpose and placement

- **Job of Figure 1:** Give a reader skimming only the title, abstract, displays, and conclusions an immediate visual map of what the paper does, from problem formulation through core methodology and solver or system architecture to evaluation scope and takeaways.
- **Separation from later figures:** A worked example can carry the overview if the reader can see the input, the decision, and the resulting change in one figure. Use the example itself as the visual structure and omit a separate flowchart that repeats it. Reserve detailed derivations, longer traces, and benchmark curves for later displays.
- **Page budget and aspect ratio:** Size the full-width graphic compactly (around `16.4 cm x 8.5--9.2 cm`, roughly `1.8:1` to `2.0:1` aspect ratio on standard `article` margins) so it renders cleanly at the top of page 1 or page 2 beside the introduction, never drifting onto page 3 or later.

## Modular card-and-tier layout

For an overview with several stages to connect, organize the figure on an explicit coordinate grid (`x=1cm, y=1cm` in TikZ) using a **two-row (3 + 1) modular architecture**:

1. **Top row (three left-to-right stage panels linked by crisp flow arrows):**
   - **(a) Problem / Input:** State the governing object, constraints, and objective or oracle, anchored by one schematic visual figurine (for example, a mini feasible region, graph, process flowsheet, or data structure) plus one or two concise subcards.
   - **(b) Core Method / Routes:** Present 2--4 parallel routes, modules, or theoretical pillars as uniform stacked horizontal cards, each pairing a left-side icon well with a bold title and one short plain-language line.
   - **(c) Integration / Algorithms / Extensions:** Present 2--4 search, coupling, control, or implementation layers as matching stacked horizontal cards aligned row-for-row with panel (b).
2. **Bottom row (full-width evaluation banner connected by a single downward arrow):**
   - **(d) Evaluation Scope & Outcomes:** Present 3--4 uniform horizontal summary cards across the full width, each with a small top visual vignette (such as a tiny anytime curve, grouped bars, grid-to-oracle schematic, or regime partition), a bold title, a one-line scope summary, and a bottom-right paper-navigation badge.

Adapt panel counts (for example, 2 + 1 or 3 + 0) when a shorter paper has fewer stages, preserving uniform card margins, equal column gutters, and explicit coordinate alignment.

## Visual micro-figurines and copy discipline

- **Draw a schematic icon on every card:** Never ship a wall of text-only boxes. Inside each card, reserve a softly tinted (`8%--10%` accent fill, `2pt` rounded corners) icon well containing a minimal geometric vignette built from vector primitives (nodes, edges, contours, trees, curves, bars, or shaded partitions) that visually depicts what the card does.
- **Keep copy plain and scannable:** Give every card a 2--5 word bold title and at most one or two short lines (8--16 words total) of plain language. Spell out or visually depict concepts; avoid stacking dense unexplained acronyms or raw numbers that duplicate results tables.
- **Typography hierarchy:** Use a clean sans-serif font (`\sffamily`) inside the diagram with three distinct sizes: bold panel headers (`~7.8pt`), bold card titles (`~6.8pt`), slate card body copy (`~6.2pt`), and crisp pill-badge references (`~6.0pt`).

## Colorblind-safe palette and visual hierarchy

Pair a restrained colorblind-safe Okabe-Ito accent set with cool neutral slate scaffolding so parallel routes and regimes remain distinguishable in both color and grayscale:

- **Accents:** blue `#0072B2`, teal `#009E73`, orange `#D55E00`, purple `#6A4C93`, and gold `#F0B429` (reserved for highlighted optima, stars, or focal states).
- **Scaffolding:** deep navy `#1E293B` (headers and titles), slate `#475569` (body copy), muted gray `#94A3B8` (secondary elements), light border `#CBD5E1`, grid `#E2E8F0`, pale panel fill `#F8FAFC`, white card interiors, and link blue `#005596` for navigation badges.
- **Tinted framing:** Differentiate sibling cards via colored borders (`65%--70%` tint) and soft icon-well fills (`8%--10%` tint) on clean white card bodies, keeping heavy saturated fills restricted to small focal shapes or tiny bars.
- **Consistent corner radii:** Use larger radii for outer tier boxes (`4pt`), medium radii for inner cards (`2.5pt`), and tight radii for icon wells (`2pt`) and reference badges (`1.5pt`).

## Clickable paper roadmap and dual-mode TikZ structure

Make Figure 1 an interactive roadmap of the manuscript while keeping a clean standalone PDF for talks, slides, and posters:

1. **Split into two source files:**
   - `figures/fig1_overview_body.tex`: contains only `\begin{tikzpicture}...\end{tikzpicture}` and is included in the manuscript via `\input{figures/fig1_overview_body.tex}` so fonts, colors, and PDF hyperlinks integrate natively.
   - `figures/fig1_overview.tex`: thin `standalone` LaTeX wrapper defining the palette and compiling `figures/fig1_overview.pdf` independently.
2. **Use one dual-mode cross-reference macro (`\figRef`):**
   - In the manuscript preamble (with `hyperref` loaded):
     ```latex
     \newcommand{\figRef}[2]{\hyperref[#1]{\textcolor{figLink}{#2}}}
     ```
   - In the `standalone` wrapper (no external labels):
     ```latex
     \newcommand{\figRef}[2]{\textcolor{figLink}{#2}}
     ```
3. **Place navigation badges in consistent corners:** Put pill-shaped reference badges (`\S1 \cdot Eq.~(1)`, `\S2 \cdot Tab.~1`, `Fig.~2, Prop.~1`, `\S6.1 \cdot Fig.~3`) with `anchor=east` in panel headers, `anchor=north east` in stacked method cards, and `anchor=south east` in bottom evaluation cards. Verify that every referenced `\label{...}` exists in the manuscript and matches the actual section, equation, theorem, figure, or table number.

### Minimal dual-mode TikZ scaffold

```latex
% figures/fig1_overview.tex (standalone wrapper)
\documentclass[11pt,tikz,border=4pt]{standalone}
\usepackage[T1]{fontenc}
\usepackage[utf8]{inputenc}
\usepackage{lmodern}
\usepackage{amsmath,amssymb}
\usepackage{tikz}
\usetikzlibrary{arrows.meta,calc,shapes.geometric}

\definecolor{figBlue}{HTML}{0072B2}
\definecolor{figTeal}{HTML}{009E73}
\definecolor{figOrange}{HTML}{D55E00}
\definecolor{figPurple}{HTML}{6A4C93}
\definecolor{figGold}{HTML}{F0B429}
\definecolor{figNavy}{HTML}{1E293B}
\definecolor{figSlate}{HTML}{475569}
\definecolor{figMuted}{HTML}{94A3B8}
\definecolor{figBorder}{HTML}{CBD5E1}
\definecolor{figGrid}{HTML}{E2E8F0}
\definecolor{figPanelBg}{HTML}{F8FAFC}
\definecolor{figLink}{HTML}{005596}

\newcommand{\figRef}[2]{\textcolor{figLink}{#2}}

\begin{document}
\input{fig1_overview_body.tex}
\end{document}
```

```latex
% Core TikZ styles at the top of figures/fig1_overview_body.tex
\begin{tikzpicture}[
  x=1cm, y=1cm, >=Stealth, font=\sffamily,
  tierBox/.style={draw=figBorder, fill=figPanelBg, rounded corners=4pt, line width=0.75pt},
  cardBox/.style={draw=figBorder, fill=white, rounded corners=2.5pt, line width=0.65pt},
  tierHdr/.style={font=\sffamily\bfseries\fontsize{7.8}{9.0}\selectfont, text=figNavy, anchor=west},
  cardTitle/.style={font=\sffamily\bfseries\fontsize{6.8}{7.8}\selectfont, text=figNavy, anchor=north west, inner sep=0pt},
  cardBody/.style={font=\sffamily\fontsize{6.2}{7.4}\selectfont, text=figSlate, anchor=north west, inner sep=0pt, align=left},
  refBadge/.style={draw=figBlue!40, fill=figBlue!7, rounded corners=1.5pt,
    inner xsep=2.0pt, inner ysep=0.8pt,
    font=\sffamily\bfseries\fontsize{6.0}{7.0}\selectfont, text=figLink},
  flowArr/.style={-{Stealth[length=4.6pt,width=3.2pt]}, line width=1.1pt},
]
% ... panels (a), (b), (c) in top row and full-width panel (d) in bottom row ...
\end{tikzpicture}
```

## Verification checklist before handoff

1. Compile both `figures/fig1_overview.tex` (standalone PDF) and the full manuscript PDF with zero LaTeX errors, zero undefined labels, and zero overfull `\hbox` or `\vbox` warnings.
2. Confirm Figure 1 renders on page 1 or page 2 of the compiled manuscript.
3. Render both the standalone PDF and the manuscript page containing Figure 1 to PNG (`pdftoppm -png -r 180`) and inspect them visually for clipped icons, badge-to-title collisions, overflowing text, unbalanced whitespace, or unreadable labels. Do not rely on the standalone render alone: the `lmodern` sans-serif font in the standalone scaffold is narrower than common host-manuscript fonts (such as `mathptmx`/Helvetica or journal classes), so a panel title that clears an `anchor=east` reference badge in the standalone PDF can still collide inside the compiled manuscript; match the host font package in the standalone wrapper when available and always verify clearance in the manuscript page render.
4. Click or check that every `\figRef{label}{...}` target matches the live manuscript label and section/display numbering after final section edits.
