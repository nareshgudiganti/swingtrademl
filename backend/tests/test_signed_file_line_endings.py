"""#592: signed and sha256-pinned documents must check out byte-for-byte as stored in git, on every platform.

With `core.autocrlf=true` (the Windows default) git writes CRLF into the working copy, so a sha256 taken on
disk no longer matches the hash recorded at sign-off. `.gitattributes` pins these paths to LF. The check
uses `git cat-file --filters`, which produces exactly the bytes a checkout would write, with autocrlf forced
on, so it tests the rule itself without touching any file on disk.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SIGNED_SPEC = "docs/superpowers/specs/2026-11-14-5d-paper-trial-protocol-v1.md"
SIGNED_SPEC_SHA256 = "c5cfbaf1c137311c31559a9da7b7cda52004c83f4badc4f8b64e4e0f965f934f"  # see its .SIGNOFF.md

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None or not (REPO / ".git").exists(), reason="needs a git checkout"
)


def _git(*args: str) -> bytes:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, check=True).stdout


def _as_windows_checkout(path: str) -> bytes:
    """The bytes a checkout with core.autocrlf=true would write for the committed file."""
    return _git("-c", "core.autocrlf=true", "cat-file", "--filters", f"HEAD:{path}")


def _model_audit_files() -> list[str]:
    return _git("ls-tree", "-r", "--name-only", "HEAD", "--", "docs/model-audit").decode().split()


def test_the_signed_5d_spec_keeps_its_signed_hash_in_a_windows_checkout():
    assert hashlib.sha256(_as_windows_checkout(SIGNED_SPEC)).hexdigest() == SIGNED_SPEC_SHA256


def test_model_audit_files_check_out_exactly_as_stored():
    files = _model_audit_files()
    assert files, "docs/model-audit has no committed files"
    changed = [f for f in files if _as_windows_checkout(f) != _git("cat-file", "blob", f"HEAD:{f}")]
    assert changed == [], f"these would get CRLF on Windows and change their sha256: {changed}"
