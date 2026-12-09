"""リリースの zip に入れるファイルの一覧（.github/release-files.txt）を検査する。

zip には一覧のパスをリポジトリと同じフォルダー構成で入れるため、同梱する文書の間の相対リンクは
展開したフォルダーの中で開ける。リンク先が zip に入っていない文書の追加・移動に気づけるようにする。
"""

import re
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[2]
MANIFEST = ROOT / ".github" / "release-files.txt"
WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"

# zip に入れない開発者向けのファイル（トップの README などがリンクする）
REPOSITORY_ONLY = (
    "AGENTS.md",
    "CLAUDE.md",
    ".github",
    "docs/handoff.md",
    "docs/releases",
    "src/afsdk_wrapper/_rust.pyi",
)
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


def relative_link_targets(document: str) -> list[str]:
    """文書のリンクのうち、URL・ページ内のアンカーを除いた相対パスをリポジトリのルートからのパスで返す。"""
    text = (ROOT / document).read_text(encoding="utf-8")
    targets: list[str] = []
    for link in _LINK.findall(text):
        target = link.split("#", 1)[0]
        if not target or "://" in target:
            continue
        joined = PurePosixPath(document).parent / target
        parts: list[str] = []
        for part in joined.parts:
            if part == "..":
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
        "docs/csharp-bridge-design.md",
        "bridge/AfsdkWrapper.Bridge/README.md",
        "bridge/AfsdkWrapper.Bridge/ColumnExtractor.cs",
        "bridge/AfsdkWrapper.Bridge/build.ps1",
        "scripts/benchmark_afsdk.py",
    ):
        assert required in files, required


def test_links_in_packaged_documents_resolve_in_package() -> None:
    files = packaged_files()
    directories = {str(PurePosixPath(path).parent) for path in files}
    for document in sorted(path for path in files if path.endswith(".md")):
        for target in relative_link_targets(document):
            if any(target == path or target.startswith(f"{path}/") for path in REPOSITORY_ONLY):
                continue
            assert target in files or target in directories, f"{document} -> {target}"
