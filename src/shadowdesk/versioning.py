"""Code-version helpers.

Every run and journal entry records the code version that produced it.
We read the commit hash straight from ``.git`` instead of
spawning a ``git`` process.
"""

from __future__ import annotations

from pathlib import Path


def _git_dir(repo_root: Path) -> Path | None:
    dot_git = repo_root / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():  # worktree or submodule: ".git" holds "gitdir: <path>"
        content = dot_git.read_text(encoding="utf-8").strip()
        if content.startswith("gitdir:"):
            target = Path(content.removeprefix("gitdir:").strip())
            return target if target.is_absolute() else (repo_root / target).resolve()
    return None


def _resolve_ref(git_dir: Path, ref: str) -> str | None:
    loose = git_dir / ref
    if loose.is_file():
        return loose.read_text(encoding="utf-8").strip()
    # Worktrees keep shared refs in the common dir.
    common_file = git_dir / "commondir"
    common = (
        (git_dir / common_file.read_text(encoding="utf-8").strip()).resolve()
        if (common_file.is_file())
        else git_dir
    )
    if (common / ref).is_file():
        return (common / ref).read_text(encoding="utf-8").strip()
    packed = common / "packed-refs"
    if packed.is_file():
        for line in packed.read_text(encoding="utf-8").splitlines():
            parts = line.split(" ")
            if len(parts) == 2 and parts[1] == ref:
                return parts[0]
    return None


def read_git_commit(repo_root: Path, length: int = 12) -> str | None:
    """Return the abbreviated HEAD commit hash, or None outside a git checkout."""
    try:
        git_dir = _git_dir(repo_root)
        if git_dir is None:
            return None
        head = (git_dir / "HEAD").read_text(encoding="utf-8").strip()
        sha = (
            _resolve_ref(git_dir, head.removeprefix("ref:").strip())
            if (head.startswith("ref:"))
            else head
        )
    except OSError:
        return None
    return sha[:length] if sha else None
