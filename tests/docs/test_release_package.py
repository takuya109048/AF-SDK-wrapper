"""リリースの zip に入れるファイルの一覧（.github/release-files.txt）を検査する。

zip には一覧のパスをリポジトリと同じフォルダー構成で入れる。zip の中で開けないリンクを残さないよう、
同梱する文書のリンク先がすべて zip に入ることと、README だけのフォルダーを入れないことを確かめる。
"""

import re
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / ".github" / "release-files.txt"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
_LINK = re.compile(r"\]\(([^)\s]+)\)")


def manifest_entries() -> list[str]:
    lines = MANIFEST.read_text(encoding="utf-8").splitlines()
    return [line for line in lines if line and not line.startswith("#")]


def packaged_files() -> set[str]:
    files: set[str] = set()
    for entry in manifest_entries():
        path = ROOT / entry
        if path.is_dir():
            files.update(
                child.relative_to(ROOT).as_posix() for child in path.rglob("*") if child.is_file()
            )
        else:
            files.add(entry)
    return files


def packaged_directories(files: set[str]) -> set[str]:
    parents = (parent for file in files for parent in PurePosixPath(file).parents)
    return {str(parent) for parent in parents if str(parent) != "."}


def children(directory: str, files: set[str]) -> set[str]:
    """フォルダーの直下にあるファイルとフォルダー。"""
    entries = files | packaged_directories(files)
    return {entry for entry in entries if str(PurePosixPath(entry).parent) == directory}


def relative_link_targets(document: str) -> list[str]:
    """文書のリンクのうち、URL・ページ内のアンカーを除いた相対パスをリポジトリのルートからのパスで返す。"""
    text = (ROOT / document).read_text(encoding="utf-8")
    targets: list[str] = []
    for link in _LINK.findall(text):
        target = link.split("#", 1)[0]
        if not target or "://" in target:
            continue
        parts: list[str] = []
        for part in (PurePosixPath(document).parent / target).parts:
            if part == "..":
                assert parts, f"{document} -> {link}"
                parts.pop()
            elif part != ".":
                parts.append(part)
        targets.append("/".join(parts))
    return targets


def test_manifest_entries_exist() -> None:
    entries = manifest_entries()
    assert entries
    assert len(entries) == len(set(entries))
    for entry in entries:
        assert (ROOT / entry).exists(), entry
        assert not entry.startswith(("/", "..")), entry


def test_workflow_packages_manifest() -> None:
    assert ".github/release-files.txt" in WORKFLOW.read_text(encoding="utf-8")


def test_user_documents_are_packaged() -> None:
    files = packaged_files()
    for required in (
        "README.md",
        "docs/usage.md",
        "docs/api.md",
        "docs/data-types.md",
        "docs/csharp-bridge-design.md",
        "bridge/AfsdkWrapper.Bridge/README.md",
        "bridge/AfsdkWrapper.Bridge/ColumnExtractor.cs",
        "bridge/AfsdkWrapper.Bridge/ParallelBatchFetcher.cs",
        "bridge/AfsdkWrapper.Bridge/build.ps1",
        "scripts/README.md",
        "scripts/benchmark_afsdk.py",
    ):
        assert required in files, required


def test_no_readme_only_folders() -> None:
    files = packaged_files()
    for directory in packaged_directories(files):
        assert children(directory, files) != {f"{directory}/README.md"}, directory


def test_links_in_packaged_documents_resolve_in_package() -> None:
    files = packaged_files()
    directories = packaged_directories(files)
    for document in sorted(path for path in files if path.endswith(".md")):
        for target in relative_link_targets(document):
            assert target in files or target in directories, f"{document} -> {target}"


def test_bridge_powershell_scripts_have_utf8_bom_and_codepage() -> None:
    for rel in (
        "bridge/AfsdkWrapper.Bridge/build.ps1",
        "bridge/AfsdkWrapper.Bridge/tests/run_tests.ps1",
    ):
        raw = (ROOT / rel).read_bytes()
        assert raw.startswith(b"\xef\xbb\xbf"), f"{rel} must have UTF-8 BOM for PowerShell 5.1"
        text = raw.decode("utf-8-sig")
        assert "/codepage:65001" in text, f"{rel} must pass /codepage:65001 to csc.exe"


def test_workflows_verify_csharp_bridge_and_release_guards() -> None:
    ci_text = (ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "run_tests.ps1" in ci_text
    assert "mypy src/ fakes/afsdk/ scripts/" in ci_text

    release_text = WORKFLOW.read_text(encoding="utf-8")
    assert "run_tests.ps1" in release_text
    assert "needs.prepare.outputs.tag" in release_text
    assert "GITHUB_REF" in release_text
