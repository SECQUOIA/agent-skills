# Pinned release verification

Read from [Verify the user installation](../SKILL.md#verify-the-user-installation) when confirming that the remote tag, GitHub release, General registry (when applicable), and fresh-depot installation all resolve to the exact verified release commit and package tree.

## Capture pinned inputs

Save the live evidence into a unique scratch directory outside the repository:

```bash
# 1. Verified commit and package tree (use <COMMIT>:<SUBDIR> for monorepos)
git show <COMMIT>:Project.toml > "$SCRATCH/Project.toml"
PACKAGE_TREE="$(git rev-parse <COMMIT>^{tree})"        # standalone
# PACKAGE_TREE="$(git rev-parse <COMMIT>:<SUBDIR>)"    # monorepo

# 2. Remote tag refs (both direct and peeled ^{})
git ls-remote --tags origin "refs/tags/<TAG>" "refs/tags/<TAG>^{}" > "$SCRATCH/tags.txt"

# 3. GitHub release JSON
gh release view "<TAG>" --repo OWNER/REPO \
  --json tagName,targetCommitish,isDraft,isPrerelease > "$SCRATCH/release.json"
```

For **General** releases, also save the package's `Versions.toml` (and optionally `Package.toml`) from the updated fresh depot's General registry (for example, `$DEPOT/registries/General/...`) or the merged registry commit, plus the fresh environment's `Manifest.toml` (and `Project.toml`).

## Run the offline verifier

**General release:**

```bash
python3 -B <skill>/scripts/verify_release.py \
  --mode general \
  --repo OWNER/REPO \
  --project "$SCRATCH/Project.toml" \
  --release-commit "<COMMIT>" \
  --package-tree "$PACKAGE_TREE" \
  --ls-remote-tags "$SCRATCH/tags.txt" \
  --release-json "$SCRATCH/release.json" \
  --registry-versions "$SCRATCH/Versions.toml" \
  --registry-package "$SCRATCH/Package.toml" \
  --manifest "$FRESH_ENV/Manifest.toml" \
  --installed-project "$FRESH_ENV/Project.toml"
```

Add `--subdir <SUBDIR>` (and `--tag <Name>-vX.Y.Z` when TagBot uses a prefixed monorepo tag) for monorepo subpackages.

**URL-only release:**

```bash
python3 -B <skill>/scripts/verify_release.py \
  --mode url \
  --repo OWNER/REPO \
  --project "$SCRATCH/Project.toml" \
  --release-commit "<COMMIT>" \
  --package-tree "$PACKAGE_TREE" \
  --ls-remote-tags "$SCRATCH/tags.txt" \
  --release-json "$SCRATCH/release.json" \
  --manifest "$FRESH_ENV/Manifest.toml"
```

Exit `0` confirms tag, release, tree, and manifest agreement; exit `1` reports structured mismatches; exit `2` reports missing or malformed inputs. This helper never performs network calls or replaces live fresh-depot installation, `using Package`, propagation, CI, or Zenodo verification.
