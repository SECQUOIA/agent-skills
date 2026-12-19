# Mathematical writing and computational experiments

If the target venue or the authors' existing notation differs from these conventions, follow the venue and the authors. These conventions are about exposition and reporting. They do not ask you to change the research or to run new experiments.

## Mathematical writing

- A formula is part of its sentence. Punctuate displayed formulas, and do not begin a sentence with a symbol. In running text, write "for all", "there exists", and "implies" as words.
- Define every symbol where it first appears. Say what the symbol represents in the problem, not only its type, and do not write as if a symbol performs a physical action (write "$z_i = 1$ if item $i$ is selected", not "$z_i$ selects item $i$"). Keep the notation consistent, and do not reuse a symbol in a way that a reader could confuse with its earlier meaning.
- State exactly what a result establishes, for example existence, uniqueness, equivalence, a bound, convergence, or complexity. Keep theorems, conjectures, heuristics, and numerical observations separate.
- State the assumptions of each theorem, lemma, or proposition in its statement, or refer by name to standing assumptions that the paper has stated. A reader should not have to infer a condition from the surrounding text.
- When you edit, keep the quantifiers, the directions of inequalities, the constants, and the assumptions. An edit for style must not change the strength of a statement.
- Say why a major result is needed or where it is used. Explain the steps of a derivation that are not obvious. Routine algebraic steps can stand together without commentary.
- Give an important definition both formally and in a sentence or an example, in the order that helps the reader more.
- Before a long proof, state the strategy. Say which steps are standard, with a citation, and which steps are new. If a step is missing, do not replace it with "clearly" or "it is easy to show".
- A reader who skips every formula should still be able to follow the prose. Many readers skip the formulas on a first reading.
- Display and number the formulas that you refer to later. Refer to a result by its kind and number, for example Theorem 2, Algorithm 1, or Equation (7). When invoking or restating an external theorem, lemma, proposition, corollary, rule, or algorithm, pose it explicitly as prior work (not a new result of this paper), verify its exact number and hypotheses in the cited edition, and use a pinpoint citation in both running text and restated theorem headers (for example, `\cite[Theorem~2]{key}`, `\begin{proposition}[Title~{\cite[Proposition~1]{key}}]`, or `Algorithm~1 of~\cite{key}`); omit the specific number rather than guessing if the primary source cannot be inspected. List imported assumptions explicitly, separate the conditions for mathematical correctness, finite convergence, polynomial complexity, and numerical implementation, and state in the same sentence whether a presented formula or proposition is classical, adapted from a cited source, or new.
- For an algorithm, give the idea first. A small example of how a plausible choice fails can motivate the rule. Give the inputs, outputs, pseudocode, stopping conditions, and guarantees in the terms needed to run the method. Defer notation used only in the proof until the argument needs it. If the algorithm is one component of a larger procedure, say at which stage it runs, and what happens when it succeeds and when it does not apply. State where the implementation differs from the idealized algorithm, for example in tolerances or heuristics.
- Check operational advice against the public entry point and implementation in the exact version used. Distinguish options the reader can set from properties recorded after a step. Trace a decisive case through defaults, branches, intermediate states and stopping rules. A feasible final result can follow a temporary violation. Verify the order of steps in any claimed execution trace. An illustrative sequence can reach the same answer by a different route.
- Some journals do not allow proofs or code in online supplements. Check the venue's rules before you move a proof out of the paper.

## Computational experiments

A reader must be able to judge whether the experiments support the claims, and must be able to repeat the experiments. The items below apply to every computational study.

- Question. Before you describe an experiment, say what it is meant to show.
- Test set. Say where the instances or data come from, how they were selected, and why they fit the question. Give the size of the test set. Report results for every item in the set, or say which items were excluded and why. Keep primary experiments symmetric across main-body case studies; any extra experiment run on only one system needs an explicit scientific justification or belongs in the online supplement. State conclusions for the classes of problems that the test set covers.
- Baselines. Compare with the strongest available methods, including the closest existing work, on the same task and the same test set, with a resource budget that you state. Use the settings that suit each method, and explain every difference in settings that affects the comparison. When comparing designs coupled to different feedback controllers or inner policies, evaluate each design under its own controller as well as any common controller, or state explicitly that only equipment transfer under a shared controller is being tested. Say how the parameters of each method were chosen and how much tuning each method received.
- Setup. Distinguish algorithm design, implementation acceleration, and solver comparisons. Check each experiment's effective settings against its saved inputs and run records, including overrides. Give software names and versions, hardware, thread counts, limits, tolerances, random seeds and number of repetitions. Distinguish time limits, CPU time, sums of solver times and measured wall-clock time. Specify which setup, reconstruction, and evaluation costs the reported time includes. Run timing comparisons on one host. If multiple hosts are unavoidable, compare runtimes only within a single host.
- Budgets, scale, and warm starts. Report more than one resource budget when solver rankings depend on the time limit, and state the largest problem size attempted together with the resource that limited scaling. In hybrid or warm-start comparisons, charge initialization, information transfer, and subsequent search to the common budget, and give comparable configurations access to the strongest available starting generator. Distinguish starts requested, generated and used.
- Measures. Define each measure and choose plots that answer the experimental question. Say what was counted, on which cases, and compared with what. If an improvement, regression or violation depends on a threshold, state it and apply it to unrounded values. For sampled data, distinguish the first sample beyond tolerance from the peak and from an estimated crossing between samples.
- Failures. Count the time-outs, the crashes, and the wrong answers, and show them in the main results. An average over the successful runs alone hides them.
- Variation. Say what was repeated, for example random seeds, instances, or measurements, identify the experimental unit and source of variation behind every interval or error bar, and report the variation over the repetitions. If a claim depends on a statistical test, name the test and what it compares.
- Precision. Give only as many digits as the measurement supports. Use the same precision within a column, and give the units. Round stated upper bounds upward and lower bounds downward so rounding never falsifies an inequality, and report exact zero discrepancies as zero rather than machine-precision noise. For every percentage, speedup, or specification violation, state the governing limit or reference value beside the number so a reader can interpret it immediately. When the text compares two quantities, give both in the same form and say what each one counts.
- Selection. Say whether a choice of instances, parameters, or the reported run was made after the results were seen. Say whether the data are subsampled or synthetic. When a claim combines speed with accuracy, feasibility, or decision quality, match the cases, method variants, and runs behind both measures. If a portfolio selects the fastest run and the best solution independently, label the two selections and check what the fastest run actually delivered.
- Explanation. Separate an observed difference from the mechanism that is proposed to explain it, and an expected benefit from a measured one.

### Counting observations and checks

Derive each sample size from the same records and filters as its statistic. If columns cover different cases, identify the contributing cases and exclusions in the table or caption. For example, all runs may have a setup time, but only runs that returned a solution have a recovery time.

Trace a success flag to the code that sets it. Report how many checks applied and how many ran. Separate passes and failures from skips, which can also set a success flag. When a fallback replaces a candidate, identify which solution was scored or certified.

When measures can cover different cases or checks can be skipped, use [check_coverage.py](../scripts/check_coverage.py) on the available records. Export one CSV row per expected unit and match the IDs to the study roster independently. Use finite measurements including zero, a blank for missing data and `n/a` for an inapplicable measure. Derive `.ran` from the execution path and `.ok` from the stored result. Use `false` in `.ran` for an applicable check that was skipped and `n/a` with a blank `.ok` outside its scope. Flag unknown execution separately.

```csv
case,setup,recovery,replay.ran,replay.ok
a,1,0,true,true
b,2,,false,true
c,3,4,n/a,
```

`python3 -B <skill>/scripts/check_coverage.py runs.csv --expect cases=3 --expect recovery.observed=2 --expect replay.passed=1` reports all counts, including one skipped check with a positive flag. Exit 1 means a count disagrees and exit 2 means the input is invalid.

### Comparisons of solvers and optimization algorithms

- Define what counts as solved and the feasibility and optimality tolerances. Separate solver status, exact rescoring and certification. Identify gaps inferred from a status and those reported by the solver. Before attributing a proof to a returned solution, check the original model, domain, objective sense, scale and offset. Verify feasibility and exact agreement with the certified optimum, or replay a certificate for that solution. An instance ID can match even when the objective differs, and different solutions can tie.
- For an equal-work claim, compare the operations performed within each iteration. For an end-to-end claim, check whether charging all starts, setup and downstream work changes the ranking.
- For time-to-target curves, fix the target, tolerance and clock origin per case. Recompute first hits from unrounded event times. Separate hits by the stated cutoff from later hits at termination. Check for ties, strict leads and reversals before saying when a method took and kept the lead.
  For a paired comparison, run [compare_attainment.py](../scripts/compare_attainment.py) with `hits.csv --cutoff T`. Use columns `case,left,right` and one row per case with the two first-hit times in the same units as T. Leave a time blank only for a confirmed miss. Verify coverage separately. The report groups simultaneous hits, includes events at T and lists the first observed ordering and each change through T.
- For many instances, a performance profile or a plot of the number of solved instances against time, together with a summary table, shows the comparison well. Put the results for individual instances in an appendix or a supplement.
- State the measure that each performance profile uses. A profile with more than two solvers shows how each solver compares with the best solver. To compare two particular solvers, draw a profile for those two solvers alone.
- For aggregate times, state the method of aggregation, for example a shifted geometric mean and its shift, and state how unsolved instances are counted.
