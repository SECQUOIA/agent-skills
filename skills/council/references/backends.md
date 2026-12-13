# Council Backends

Read during Step 2 of [Council](../SKILL.md) to dispatch independent read-only advisers cleanly in the active environment. Preserve the model-selection, billing-consent, and sandbox rules in [runtime settings](../../gh-workflow-conventions/references/runtime-settings.md) and [resource allocation](../../gh-workflow-conventions/references/resource-allocation.md).

## Backend A: Cross-client read-only CLIs (Codex, Claude Code, Antigravity)

Use when running in Codex, Claude Code, or Antigravity and the user wants multi-model diversity across installed CLIs (`codex`, `claude`, `agy`).

1. **Check live availability and catalogs first.** Verify which CLIs are installed and inspect live model IDs (for example `agy models`) instead of assuming hardcoded model names remain current. Report unavailable clients honestly rather than role-playing a missing model on another provider.
2. **Prepare one frozen brief file.** Write the neutral brief to a unique temporary file under system temp (for example `/tmp/council-<unique-id>/brief.md`) outside the project repository, and point advisers to the target workspace or include self-contained excerpts when filesystem access is restricted.
3. **Dispatch in parallel with enforced read-only controls** (verify startup diagnostics rather than trusting prose alone):
   - **Codex (`codex exec`):** Pass `-s read-only` (and the chosen `--model` / reasoning effort when supported). Confirm the startup banner reports `sandbox: read-only`. Never pass `--dangerously-bypass-approvals-and-sandbox` or `-s danger-full-access`.
   - **Claude Code (`claude -p`):** Pass `--restricted --permission-mode plan` when read-only local inspection is needed, or `--tools "" --permission-mode plan --output-format json` from an empty scratch directory for strictly packet-only briefs, alongside `--model` and `--effort`. Remember that `--output-format json` buffers output to zero bytes until the turn completes; inspect `is_error`, `permission_denials`, and `modelUsage` in the returned JSON.
   - **Antigravity (`agy`):** Pass `--model <catalog-id>` (checking live catalog IDs rather than assuming `pro` maps to a specific family) with `--sandbox` and supported tool-denial settings (including denying `invoke_subagent` and `define_subagent`) for read-only and packet-only runs. Do not rely on `--mode plan` combined with `--disable-slash-commands` as read-only enforcement.
4. **Collect and ground outputs.** Read each adviser's output file directly; confirm non-empty, substantive responses with zero unacknowledged errors before synthesis. Clean up temporary orchestration files when no longer needed.

## Backend B: T3 Code (`delegate_task`)

Use when running inside a T3 Code thread where the `t3-code` MCP orchestration tools (`delegate_task`) are available (adapted from `t3-council` in [sergey-gusev94/skills](https://github.com/sergey-gusev94/skills)). If T3 cannot dispatch a requested provider, report the gap. Use another backend only when the host permits it and the user has authorized the switch.

Confirm the effective tool restrictions for each adviser and synthesizer. A review role, a separate checkout or an approval prompt alone does not enforce read-only access. When enforced access is required and unavailable, skip that provider and report the gap. Honor T3 provider selection and dispatch rules. If T3 alone was requested, do not switch backends.

1. **Confirm live provider model IDs** against T3 Code's configured providers and [runtime settings](../../gh-workflow-conventions/references/runtime-settings.md) (candidate multi-model roster: Claude Opus + Fable under `claudeAgent`, OpenAI Sol + Astra under `codex`, and Gemini Neon under `antigravity`). Check billing authorization before selecting separately billed tiers such as Fable.
2. **Dispatch independent advisers in parallel** using `delegate_task` with `mode: async`, a fresh `clientRequestId` per adviser, explicit read-only provider options whenever exposed, and the identical neutral brief:
   - `claudeAgent` advisers (e.g., Opus and, when authorized, Fable at `effort: high`)
   - `codex` advisers (e.g., Sol and Astra at `reasoningEffort: high`)
   - `antigravity` adviser (e.g., Neon at `thought_level: xhigh`)
3. **Wait reactively** for completions without polling; retry any failed adviser once.
4. **Synthesize** either directly as the lead or by dispatching one read-only synthesizer task via `delegate_task` with the brief and verbatim labeled answers (plus names of any failed advisers), instructing it to verify consequential claims against primary files and settle disagreements on evidence rather than majority vote.

## Backend C: Native single-client subagents

Use when the user requests a single-client council or when only one client is available.

1. Spawn 3–5 read-only subagents in parallel with fresh context (no nested delegation):
   - In **Codex:** native subagents with distinct assignments.
   - In **Claude Code:** native read-only subagents via the Agent tool.
   - In **Antigravity:** `invoke_subagent` with `TypeName: "research"` (read-only sandbox) for distinct inquiry roles; use `swarm` only when the user explicitly invoked `/swarm` or an active swarm already exists.
2. Assign distinct, complementary perspectives (such as primary investigation, edge-case/assumption verification, and an adversarial alternative/do-less critique) rather than identical prompts unless independent replication is specifically needed.
3. Verify consequential claims against primary files and synthesize one answer in the lead's voice.
