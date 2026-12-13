"""Offline unit tests for gh-julia-release/scripts/verify_release.py."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "skills" / "gh-julia-release" / "scripts" / "verify_release.py"
SPEC = importlib.util.spec_from_file_location("julia_verify_release", SCRIPT)
assert SPEC and SPEC.loader
vr = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(vr)

PKG_UUID = "12345678-1234-5678-9abc-1234567890ab"
OTHER_UUID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"


def git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_AUTHOR_NAME": "Test Author",
        "GIT_AUTHOR_EMAIL": "test@example.com",
        "GIT_COMMITTER_NAME": "Test Author",
        "GIT_COMMITTER_EMAIL": "test@example.com",
    })
    return env


def git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(cwd), *args],
        check=True,
        capture_output=True,
        text=True,
        env=git_env(),
    )
    return proc.stdout.strip()


class JuliaReleaseVerifyTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run_cli(self, *args: str) -> tuple[int, dict[str, object] | None, str]:
        proc = subprocess.run(
            [sys.executable, "-B", str(SCRIPT), *args],
            capture_output=True,
            text=True,
        )
        parsed = json.loads(proc.stdout) if proc.stdout.strip() else None
        return proc.returncode, parsed, proc.stderr

    def _build_git_fixture(
        self,
        *,
        subdir: str | None = None,
        version: str = "1.2.3",
        name: str = "DemoPkg",
        tag: str | None = None,
        annotated: bool = True,
    ) -> dict[str, object]:
        work = self.root / f"work-{name}-{subdir or 'root'}"
        bare = self.root / f"bare-{name}-{subdir or 'root'}.git"
        scratch = self.root / f"scratch-{name}-{subdir or 'root'}"
        work.mkdir(parents=True)
        scratch.mkdir(parents=True)
        git(self.root, "init", "--bare", str(bare))
        git(work, "init")
        git(work, "remote", "add", "origin", str(bare))

        pkg_dir = work / subdir if subdir else work
        (pkg_dir / "src").mkdir(parents=True)
        project_text = (
            f'name = "{name}"\n'
            f'uuid = "{PKG_UUID}"\n'
            f'version = "{version}"\n'
        )
        (pkg_dir / "Project.toml").write_text(project_text, encoding="utf-8")
        (pkg_dir / "src" / f"{name}.jl").write_text(f"module {name}\nend\n", encoding="utf-8")
        if subdir:
            (work / "README.md").write_text("# Monorepo root\n", encoding="utf-8")
        git(work, "add", ".")
        git(work, "commit", "-m", f"Release {name} {version}")
        commit = git(work, "rev-parse", "HEAD")
        root_tree = git(work, "rev-parse", f"{commit}^{{tree}}")
        pkg_tree = git(work, "rev-parse", f"{commit}:{subdir}") if subdir else root_tree
        tag_name = tag or f"v{version}"
        if annotated:
            git(work, "tag", "-a", tag_name, "-m", f"Release {tag_name}", commit)
        else:
            git(work, "tag", tag_name, commit)
        git(work, "push", "origin", "HEAD:refs/heads/main", f"refs/tags/{tag_name}")

        ls_remote_out = git(work, "ls-remote", "--tags", "origin", f"refs/tags/{tag_name}", f"refs/tags/{tag_name}^{{}}")
        tags_file = scratch / "tags.txt"
        tags_file.write_text(ls_remote_out + "\n", encoding="utf-8")

        proj_file = scratch / "Project.toml"
        proj_file.write_text(project_text, encoding="utf-8")

        release_file = scratch / "release.json"
        release_file.write_text(json.dumps({
            "tagName": tag_name,
            "url": f"https://github.com/ExampleOrg/{name}.jl/releases/tag/{tag_name}",
            "targetCommitish": "main",
            "isDraft": False,
            "isPrerelease": "-" in version,
        }), encoding="utf-8")

        return {
            "work": work,
            "scratch": scratch,
            "commit": commit,
            "root_tree": root_tree,
            "pkg_tree": pkg_tree,
            "tag": tag_name,
            "tags_file": tags_file,
            "proj_file": proj_file,
            "release_file": release_file,
            "name": name,
            "version": version,
            "subdir": subdir,
        }

    def test_2x2_matrix_standalone_and_monorepo_for_general_and_url(self) -> None:
        cases = [
            ("general", None, "DemoStandalone", "1.2.3", "v1.2.3", True),
            ("general", "lib/SubPkg", "SubPkg", "0.4.0", "SubPkg-v0.4.0", False),
            ("url", None, "UrlStandalone", "2.0.0", "v2.0.0", True),
            ("url", "packages/SubUrl", "SubUrl", "0.9.1", "SubUrl-v0.9.1", True),
        ]
        for mode, subdir, name, version, tag, annotated in cases:
            with self.subTest(mode=mode, subdir=subdir):
                fx = self._build_git_fixture(subdir=subdir, version=version, name=name, tag=tag, annotated=annotated)
                scratch: Path = fx["scratch"]  # type: ignore[assignment]
                if subdir:
                    self.assertNotEqual(fx["root_tree"], fx["pkg_tree"])
                repo_slug = f"ExampleOrg/{name}.jl"

                manifest_file = scratch / "Manifest.toml"
                if mode == "general":
                    manifest_text = (
                        'manifest_format = "2.0"\n\n'
                        f'[[deps.{name}]]\n'
                        f'git-tree-sha1 = "{fx["pkg_tree"]}"\n'
                        f'uuid = "{PKG_UUID}"\n'
                        f'version = "{version}"\n'
                    )
                else:
                    subdir_line = f'repo-subdir = "{subdir}"\n' if subdir else ""
                    manifest_text = (
                        'manifest_format = "2.0"\n\n'
                        f'[[deps.{name}]]\n'
                        f'git-tree-sha1 = "{fx["pkg_tree"]}"\n'
                        f'repo-rev = "{tag}"\n'
                        f'{subdir_line}'
                        f'repo-url = "https://github.com/{repo_slug}.git"\n'
                        f'uuid = "{PKG_UUID}"\n'
                        f'version = "{version}"\n'
                    )
                manifest_file.write_text(manifest_text, encoding="utf-8")

                inst_proj = scratch / "InstalledProject.toml"
                inst_proj.write_text(f'[deps]\n{name} = "{PKG_UUID}"\n', encoding="utf-8")

                cmd = [
                    "--mode", mode,
                    "--repo", repo_slug,
                    "--project", str(fx["proj_file"]),
                    "--release-commit", str(fx["commit"]),
                    "--package-tree", str(fx["pkg_tree"]),
                    "--ls-remote-tags", str(fx["tags_file"]),
                    "--release-json", str(fx["release_file"]),
                    "--manifest", str(manifest_file),
                    "--installed-project", str(inst_proj),
                    "--tag", tag,
                ]
                if subdir:
                    cmd.extend(["--subdir", subdir])
                if mode == "general":
                    versions_file = scratch / "Versions.toml"
                    versions_file.write_text(
                        f'["{version}"]\n'
                        f'git-tree-sha1 = "{fx["pkg_tree"]}"\n',
                        encoding="utf-8",
                    )
                    pkg_toml = scratch / "Package.toml"
                    subdir_line = f'subdir = "{subdir}"\n' if subdir else ""
                    pkg_toml.write_text(
                        f'name = "{name}"\n'
                        f'uuid = "{PKG_UUID}"\n'
                        f'repo = "https://github.com/{repo_slug}.git"\n'
                        f'{subdir_line}',
                        encoding="utf-8",
                    )
                    cmd.extend(["--registry-versions", str(versions_file), "--registry-package", str(pkg_toml)])

                rc, report, err = self._run_cli(*cmd)
                self.assertEqual(rc, 0, f"stderr={err} report={report}")
                assert report is not None
                self.assertTrue(report["ok"])
                self.assertEqual(report["mismatches"], [])
                self.assertEqual(report["tag_kind"], "annotated" if annotated else "lightweight")
                self.assertEqual(report["target_commitish"], "main")

    def test_rejects_root_tree_on_monorepo_tag_mismatch_and_mode_confusion(self) -> None:
        fx = self._build_git_fixture(subdir="lib/SubPkg", version="0.4.0", name="SubPkg", tag="SubPkg-v0.4.0", annotated=True)
        scratch: Path = fx["scratch"]  # type: ignore[assignment]
        versions_file = scratch / "Versions.toml"
        versions_file.write_text(f'["0.4.0"]\ngit-tree-sha1 = "{fx["root_tree"]}"\n', encoding="utf-8")
        manifest_file = scratch / "Manifest.toml"
        # Disguised URL install in general mode + wrong tree (root instead of subdir)
        manifest_file.write_text(
            'manifest_format = "2.0"\n\n'
            '[[deps.SubPkg]]\n'
            f'git-tree-sha1 = "{fx["root_tree"]}"\n'
            'repo-rev = "SubPkg-v0.4.0"\n'
            'repo-url = "https://github.com/ExampleOrg/SubPkg.jl"\n'
            f'uuid = "{PKG_UUID}"\n'
            'version = "0.4.0"\n',
            encoding="utf-8",
        )
        inst_proj = scratch / "InstalledProject.toml"
        inst_proj.write_text(f'[deps]\nSubPkg = "{PKG_UUID}"\n[compat]\nSubPkg = "0.4.0"\n', encoding="utf-8")

        rc, report, _ = self._run_cli(
            "--mode", "general", "--repo", f"ExampleOrg/{fx['name']}.jl",
            "--project", str(fx["proj_file"]),
            "--release-commit", str(fx["commit"]),
            "--package-tree", str(fx["pkg_tree"]),
            "--ls-remote-tags", str(fx["tags_file"]),
            "--release-json", str(fx["release_file"]),
            "--registry-versions", str(versions_file),
            "--manifest", str(manifest_file),
            "--installed-project", str(inst_proj),
            "--subdir", "lib/SubPkg",
            "--tag", "SubPkg-v0.4.0",
        )
        self.assertEqual(rc, 1)
        assert report is not None
        codes = {item["code"] for item in report["mismatches"]}  # type: ignore[index]
        self.assertIn("registry_tree_mismatch", codes)
        self.assertIn("manifest_tree_mismatch", codes)
        self.assertIn("manifest_unexpected_url_source", codes)
        self.assertIn("installed_project_compat_pin", codes)

    def test_rejects_peeled_commit_mismatch_even_with_branch_target_commitish_and_tag_object_trap(self) -> None:
        fx = self._build_git_fixture(version="1.0.0", name="TagTrap", tag="v1.0.0", annotated=True)
        scratch: Path = fx["scratch"]  # type: ignore[assignment]
        tags_lines = Path(fx["tags_file"]).read_text(encoding="utf-8").splitlines()  # type: ignore[arg-type]
        tag_obj_sha = tags_lines[0].split()[0]
        self.assertNotEqual(tag_obj_sha, fx["commit"])

        manifest_file = scratch / "Manifest.toml"
        manifest_file.write_text(
            'manifest_format = "2.0"\n\n'
            '[[deps.TagTrap]]\n'
            f'git-tree-sha1 = "{fx["pkg_tree"]}"\n'
            'repo-rev = "v1.0.0"\n'
            'repo-url = "https://github.com/ExampleOrg/TagTrap.jl"\n'
            f'uuid = "{PKG_UUID}"\n'
            'version = "1.0.0"\n',
            encoding="utf-8",
        )
        # Passing the tag-object SHA as --release-commit must FAIL (tag_commit_mismatch),
        # even though release.json has targetCommitish = "main".
        rc, report, _ = self._run_cli(
            "--mode", "url",
            "--repo", "ExampleOrg/TagTrap.jl",
            "--project", str(fx["proj_file"]),
            "--release-commit", tag_obj_sha,
            "--package-tree", str(fx["pkg_tree"]),
            "--ls-remote-tags", str(fx["tags_file"]),
            "--release-json", str(fx["release_file"]),
            "--manifest", str(manifest_file),
        )
        self.assertEqual(rc, 1)
        assert report is not None
        self.assertIn("tag_commit_mismatch", {m["code"] for m in report["mismatches"]})  # type: ignore[index]

    def test_url_rejects_lightweight_tag_branch_rev_dev_path_draft_and_yanked(self) -> None:
        fx = self._build_git_fixture(version="1.0.0", name="UrlBad", tag="v1.0.0", annotated=False)
        scratch: Path = fx["scratch"]  # type: ignore[assignment]
        Path(fx["release_file"]).write_text(json.dumps({  # type: ignore[arg-type]
            "url": "https://github.com/org/UrlBad.jl/releases/tag/v1.0.0",
            "tagName": "v1.0.0",
            "targetCommitish": "main",
            "isDraft": True,
            "isPrerelease": False,
        }), encoding="utf-8")
        manifest_file = scratch / "Manifest.toml"
        manifest_file.write_text(
            'manifest_format = "2.0"\n\n'
            '[[deps.UrlBad]]\n'
            f'git-tree-sha1 = "{fx["pkg_tree"]}"\n'
            'path = "/local/dev/UrlBad"\n'
            'repo-rev = "main"\n'
            'repo-url = "https://github.com/other/UrlBad.jl"\n'
            f'uuid = "{PKG_UUID}"\n'
            'version = "1.0.0"\n',
            encoding="utf-8",
        )
        rc, report, _ = self._run_cli(
            "--mode", "url",
            "--repo", "org/UrlBad.jl",
            "--project", str(fx["proj_file"]),
            "--release-commit", str(fx["commit"]),
            "--package-tree", str(fx["pkg_tree"]),
            "--ls-remote-tags", str(fx["tags_file"]),
            "--release-json", str(fx["release_file"]),
            "--manifest", str(manifest_file),
        )
        self.assertEqual(rc, 1)
        assert report is not None
        codes = {m["code"] for m in report["mismatches"]}  # type: ignore[index]
        self.assertEqual(
            codes,
            {"unannotated_tag", "draft_release", "manifest_dev_path_override", "manifest_repo_rev_mismatch", "manifest_repo_url_mismatch"},
        )

        # Yanked General version + v1 manifest format + UUID disambiguation
        versions_file = scratch / "Versions.toml"
        versions_file.write_text(f'["1.0.0"]\ngit-tree-sha1 = "{fx["pkg_tree"]}"\nyanked = true\n', encoding="utf-8")
        Path(fx["release_file"]).write_text(json.dumps({  # type: ignore[arg-type]
            "url": "https://github.com/ExampleOrg/UrlBad.jl/releases/tag/v1.0.0",
            "tagName": "v1.0.0", "targetCommitish": "main", "isDraft": False, "isPrerelease": False,
        }), encoding="utf-8")
        v1_manifest = scratch / "ManifestV1.toml"
        v1_manifest.write_text(
            '[[UrlBad]]\n'
            f'git-tree-sha1 = "{fx["pkg_tree"]}"\n'
            f'uuid = "{OTHER_UUID}"\n'
            'version = "0.1.0"\n\n'
            '[[UrlBad]]\n'
            f'git-tree-sha1 = "{fx["pkg_tree"]}"\n'
            f'uuid = "{PKG_UUID}"\n'
            'version = "1.0.0"\n',
            encoding="utf-8",
        )
        rc2, report2, _ = self._run_cli(
            "--mode", "general", "--repo", f"ExampleOrg/{fx['name']}.jl",
            "--project", str(fx["proj_file"]),
            "--release-commit", str(fx["commit"]),
            "--package-tree", str(fx["pkg_tree"]),
            "--ls-remote-tags", str(fx["tags_file"]),
            "--release-json", str(fx["release_file"]),
            "--registry-versions", str(versions_file),
            "--manifest", str(v1_manifest),
        )
        self.assertEqual(rc2, 1)
        assert report2 is not None
        self.assertEqual({m["code"] for m in report2["mismatches"]}, {"registry_version_yanked"})  # type: ignore[index]

    def test_general_rejects_pin_or_unverified_origin_independently(self):
        fx = self._build_git_fixture()
        tag = fx["tag"]
        versions = self.root / "Versions.toml"
        versions.write_text(f'["1.2.3"]\ngit-tree-sha1 = "{fx["pkg_tree"]}"\n')
        manifest = self.root / "Manifest.toml"
        release = fx["release_file"]
        doc = json.loads(release.read_text())
        correct = doc.pop("url")
        for url, pinned, expected, problem in (
            (correct, False, 0, None),
            (correct, True, 1, "manifest_pinned"),
            (correct.replace("ExampleOrg", "Other"), False, 1, "release_url_mismatch"),
            (correct.replace(tag, "v9.9.9"), False, 1, "release_url_mismatch"),
            (None, False, 2, None),
        ):
            with self.subTest(url=url, pinned=pinned):
                release.write_text(json.dumps(dict(doc, html_url=url)))
                manifest.write_text(f'manifest_format = "2.0"\n[[deps.DemoPkg]]\nuuid="{PKG_UUID}"\nversion="1.2.3"\n'
                                    f'git-tree-sha1="{fx["pkg_tree"]}"\npinned={str(pinned).lower()}\n'
                                    '[deps.DemoPkg.extensions]\nDemoExt = "Other"\n')
                rc, report, error = self._run_cli(
                    "--mode", "general", "--repo", "exampleorg/DemoPkg.jl",
                    "--project", str(fx["proj_file"]), "--release-commit", fx["commit"],
                    "--package-tree", fx["pkg_tree"], "--ls-remote-tags", str(fx["tags_file"]),
                    "--release-json", str(release), "--registry-versions", str(versions),
                    "--manifest", str(manifest),
                )
                self.assertEqual(rc, expected, error or str(report))
                if problem:
                    self.assertEqual([m["code"] for m in report["mismatches"]], [problem])

    def test_toml_parser_and_malformed_inputs_exit_2(self) -> None:
        sample = (
            'manifest_format = "2.0" # comment\n'
            '["1.2.3"]\n'
            'git-tree-sha1 = "0123456789abcdef0123456789abcdef01234567"\n'
            'yanked = false\n'
            'deps = ["A", "B"]\n'
            '[[deps.Demo]]\n'
            f'uuid = "{PKG_UUID}"\n'
        )
        fixture = self.root / "sample.toml"
        fixture.write_text(sample + '[deps.Demo.extensions]\nExtraExt = "Extra"\n')
        parsed = vr.load_toml(fixture, "manifest")
        self.assertEqual(parsed["deps"]["Demo"][0]["extensions"]["ExtraExt"], "Extra")
        self.assertEqual(parsed["manifest_format"], "2.0")
        self.assertEqual(parsed["1.2.3"]["yanked"], False)
        self.assertEqual(parsed["1.2.3"]["deps"], ["A", "B"])
        self.assertEqual(parsed["deps"]["Demo"][0]["uuid"], PKG_UUID)

        fx = self._build_git_fixture(version="1.0.0", name="BadArgs", tag="v1.0.0", annotated=True)
        scratch: Path = fx["scratch"]  # type: ignore[assignment]
        manifest_file = scratch / "Manifest.toml"
        manifest_file.write_text('manifest_format = "2.0"\n[deps]\n', encoding="utf-8")

        for extra in (
            ["--mode", "general", "--repo", "o/r"],  # missing --registry-versions
            ["--mode", "url", "--repo", "o/r", "--subdir", "../escape"],  # unsafe subdir
            ["--mode", "url", "--repo", "o/r", "--release-commit", "not-a-sha"],  # bad sha
        ):
            base = [
                "--project", str(fx["proj_file"]),
                "--package-tree", str(fx["pkg_tree"]),
                "--ls-remote-tags", str(fx["tags_file"]),
                "--release-json", str(fx["release_file"]),
                "--manifest", str(manifest_file),
            ]
            if "--release-commit" not in extra:
                base.extend(["--release-commit", str(fx["commit"])])
            rc, _, _ = self._run_cli(*extra, *base)
            self.assertEqual(rc, 2, f"expected exit 2 for {extra}")


if __name__ == "__main__":
    unittest.main()
