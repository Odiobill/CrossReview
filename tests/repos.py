"""Synthetic local Git fixtures."""

import subprocess
from pathlib import Path


def run(root, *args):
    return subprocess.check_output(['git', '-C', str(root), *args], stderr=subprocess.PIPE)


def make_repo(root: Path) -> Path:
    root.mkdir()
    run(root, 'init', '-q')
    run(root, 'config', 'user.name', 'Synthetic')
    run(root, 'config', 'user.email', 'synthetic@example.invalid')
    (root / 'file.txt').write_text('synthetic\n')
    run(root, 'add', 'file.txt')
    run(root, 'commit', '-qm', 'initial')
    return root


def link(root: Path, target: Path) -> Path:
    run(root, 'worktree', 'add', '--detach', str(target))
    return target
