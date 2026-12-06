---
name: council
description: Convene a strictly read-only multi-model or multi-adviser council for a question, investigation, design decision, or plan, then critically synthesize one evidence-backed answer. Supports enforced read-only CLI dispatch across Codex, Claude Code, and Antigravity, native subagents, and T3 Code delegate_task when available.
license: MIT
metadata:
  author: David E. Bernal Neira <dbernaln@purdue.edu>
  source: Adapted with permission from Sergey Gusev (https://github.com/sergey-gusev94/skills)
---

# Council

Act as the lead. The council supplies independent advice and analysis; it never makes final decisions or mutates project state. You remain responsible for verifying consequential claims, acting on the synthesis, or reporting to the user. Adapted with permission from [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills).

Use this skill when the user asks to convene, ask, or consult the council (including obvious voice/typo variants such as "ask the counsel" when clearly referring to this advisory group rather than legal counsel or a terminal console).

## Read-only boundary and consent

- The entire council is strictly read-only: neither you nor any adviser or synthesizer may edit project files, Git state, system state, or external services. Only temporary orchestration files (the brief and adviser outputs in a unique system-temp directory outside the repository) may be written by the lead.
- Enforce read-only controls at the client/sandbox layer whenever supported rather than relying on prose alone. Follow [shared conventions](../gh-workflow-conventions/SKILL.md), [resource allocation](../gh-workflow-conventions/references/resource-allocation.md), [runtime settings](../gh-workflow-conventions/references/runtime-settings.md), and [delegation](../gh-workflow-conventions/references/delegation.md).
- Before sending private or restricted project material to external model providers, verify existing transfer consent and keep the brief scoped to task-relevant artifacts (excluding credentials and unrelated private data).

## Procedure

1. **Write one neutral brief.** Inspect enough context to define:
   - the user's request in their words, objective, and desired deliverable form (e.g., recommendation, bug diagnosis, comparison table, or plan);
   - settled constraints and facts established by primary evidence (advisers must not re-litigate these without new evidence);
   - open assumptions, proposals, and design choices that remain fair game to challenge; and
   - pointers to relevant files, diffs, or primary evidence.
   Exclude your own conclusions so advisers remain independent.
2. **Choose backend and dispatch advisers in parallel.** Read [council backends](references/backends.md) and select the backend that matches the active environment and user request:
   - **Cross-client read-only CLIs (default for multi-model councils in Codex, Claude Code, or Antigravity):** Dispatch independent read-only runs across installed clients (`codex`, `claude`, `agy`) using enforced sandbox/tool restrictions and live model catalogs from [runtime settings](../gh-workflow-conventions/references/runtime-settings.md).
   - **T3 Code (`delegate_task`) backend:** When running inside a T3 Code thread with `t3-code` orchestration tools, dispatch independent async advisers across the configured providers (`claudeAgent`, `codex`, `antigravity`), plus a synthesizer if desired.
   - **Single-client native subagents:** When one client is requested or other clients are unavailable, spawn 3–5 fresh, non-delegating read-only advisers with dynamic, non-overlapping assignments.
   Give every cross-model adviser the same neutral brief (none sees another's reply). For consequential proposals, plans, or design choices, dedicate explicit scrutiny to challenging the framing and developing the strongest alternative (including doing less or nothing); do not manufacture dissent on factual or tightly constrained questions.
3. **Wait cleanly and handle failures honestly.** Wait reactively without tight polling loops. Retry a failed or empty adviser once; if it fails again or a requested client/model is unavailable, continue with the remaining advisers and report a **partial council** plainly — never silently present fewer advisers or a same-model substitute as the full requested council.
4. **Synthesize on evidence, not votes.** Either synthesize directly as lead or dispatch one read-only synthesizer (with the brief and verbatim adviser answers labeled by adviser, naming any failed adviser). Treat replies as leads, not authority:
   - independently verify consequential claims against primary files or authoritative sources;
   - settle disagreements on evidence rather than majority vote;
   - keep a well-supported point even if only one adviser raised it;
   - discard errors, duplicates, and unsupported speculation; and
   - add anything verified directly that all advisers missed.
5. **Deliver one concise answer.** Lead with your conclusion — including when the evidence reveals a flawed premise or materially better alternative — in your own voice, with the reasoning, evidence, options, caveats, and next steps that help the user. Do not dump raw transcripts, vote counts, or a per-adviser rollup unless asked. Preserve unresolved uncertainty honestly, and report any failed, missing, or substituted advisers.
