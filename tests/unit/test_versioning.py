from __future__ import annotations

from pathlib import Path

from shadowdesk.versioning import read_git_commit

SHA = "0123456789abcdef0123456789abcdef01234567"


def test_outside_git_checkout_returns_none(tmp_path: Path) -> None:
    assert read_git_commit(tmp_path) is None


def test_loose_ref(tmp_path: Path) -> None:
    git = tmp_path / ".git"
    (git / "refs" / "heads").mkdir(parents=True)
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "refs" / "heads" / "main").write_text(SHA + "\n", encoding="utf-8")
    assert read_git_commit(tmp_path) == SHA[:12]


def test_packed_ref(tmp_path: Path) -> None:
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
    (git / "packed-refs").write_text(
        f"# pack-refs with: peeled fully-peeled sorted\n{SHA} refs/heads/main\n", encoding="utf-8"
    )
    assert read_git_commit(tmp_path, length=7) == SHA[:7]


def test_detached_head(tmp_path: Path) -> None:
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text(SHA + "\n", encoding="utf-8")
    assert read_git_commit(tmp_path) == SHA[:12]


def test_worktree_gitdir_file(tmp_path: Path) -> None:
    main_git = tmp_path / "main" / ".git"
    wt_git = main_git / "worktrees" / "wt"
    (main_git / "refs" / "heads").mkdir(parents=True)
    wt_git.mkdir(parents=True)
    (main_git / "refs" / "heads" / "feat").write_text(SHA + "\n", encoding="utf-8")
    (wt_git / "HEAD").write_text("ref: refs/heads/feat\n", encoding="utf-8")
    (wt_git / "commondir").write_text("../..\n", encoding="utf-8")
    checkout = tmp_path / "wt"
    checkout.mkdir()
    (checkout / ".git").write_text(f"gitdir: {wt_git}\n", encoding="utf-8")
    assert read_git_commit(checkout) == SHA[:12]
