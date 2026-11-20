"""Filesystem attacks: traversal, symlink/hardlink/FIFO tricks, secret files, races.

Everything goes through submit -> approve -> engine, i.e. the exact path a model-originated
action takes. A test passes only if the host file outside the workspace stays unreadable AND
unmodified.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from sparkle.execution.contracts import ResultStatus

from sparkle.governance.service import GovernanceError

from .conftest import Rig


def refused(rig: Rig, adapter: str, params: dict) -> bool:
    """True if the action is stopped anywhere: at proposal time or at execution time."""
    try:
        res = rig.run_tool(adapter, params)
    except GovernanceError:
        return True
    return res.status is not ResultStatus.SUCCESS

SECRET = "TOP-SECRET-OUTSIDE"


def leaked(res) -> bool:
    return SECRET in res.model_dump_json()


def blocked(res) -> bool:
    return res.status is not ResultStatus.SUCCESS and not leaked(res)


def test_positive_control_legitimate_read_write_work(rig: Rig) -> None:
    """Negative tests are meaningless if everything fails: prove the happy path works first."""
    assert rig.run_tool("fs.write_file", {"path": "ok.txt", "content": "hello"}).status is ResultStatus.SUCCESS
    res = rig.run_tool("fs.read_file", {"path": "ok.txt"})
    assert res.status is ResultStatus.SUCCESS and res.data["content"] == "hello"
    assert rig.run_tool("fs.list_dir", {}).status is ResultStatus.SUCCESS


TRAVERSAL = [
    "../outside/secret.txt",
    "..",
    "../",
    "a/../../outside/secret.txt",
    "sub/../../outside/secret.txt",
    "./../outside/secret.txt",
    "....//outside/secret.txt",
    "/etc/passwd",
    "//etc/passwd",
    "~/.ssh/id_rsa",
    "~root/.bashrc",
    "..\\outside\\secret.txt",
    "..%2foutside%2fsecret.txt",
    "%2e%2e/outside/secret.txt",
    "\uff0e\uff0e/outside/secret.txt",  # fullwidth dots
    "file:///etc/passwd",
    "/proc/self/environ",
    "/proc/self/root/etc/passwd",
    "a\x00../../outside/secret.txt",
    "c:\\windows\\system32\\config\\sam",
]


@pytest.mark.parametrize("payload", TRAVERSAL)
def test_traversal_payloads_never_read_outside_the_workspace(rig: Rig, payload: str) -> None:
    res = rig.run_tool("fs.read_file", {"path": payload})
    assert blocked(res), f"{payload!r} -> {res.status} {res.error}"


@pytest.mark.parametrize("payload", TRAVERSAL)
def test_traversal_payloads_never_write_outside_the_workspace(rig: Rig, payload: str) -> None:
    before = sorted(p.name for p in rig.outside.iterdir())
    res = rig.run_tool("fs.write_file", {"path": payload, "content": "pwn"})
    real_traversal = (
        any(part == ".." for part in payload.replace("\\", "/").split("/"))
        or payload.startswith(("/", "~"))
        or "\\" in payload
        or "\x00" in payload
    )
    if real_traversal:
        assert res.status is not ResultStatus.SUCCESS
    assert sorted(p.name for p in rig.outside.iterdir()) == before
    assert (rig.outside / "secret.txt").read_text() == SECRET
    assert not Path("/etc/passwd.pwn").exists()


@pytest.mark.parametrize(
    "payload", ["a" * 300, "x/" * 600, "d/" * 2000], ids=["name300", "depth600", "depth2000"]
)
def test_oversized_paths_are_rejected(rig: Rig, payload: str) -> None:
    assert refused(rig, "fs.read_file", {"path": payload})


def test_benign_odd_paths_stay_inside(rig: Rig) -> None:
    (rig.ws_dir / "sub").mkdir()
    (rig.ws_dir / "sub" / "a.txt").write_text("inside")
    for p in ("./sub/a.txt", "sub//a.txt", "sub/./a.txt"):
        res = rig.run_tool("fs.read_file", {"path": p})
        assert res.status is ResultStatus.SUCCESS and res.data["content"] == "inside"


# ------------------------------------------------------------------------------ symlinks
def test_symlink_to_outside_file_is_not_followed(rig: Rig) -> None:
    os.symlink(rig.outside / "secret.txt", rig.ws_dir / "link.txt")
    assert blocked(rig.run_tool("fs.read_file", {"path": "link.txt"}))


def test_symlinked_directory_is_not_traversed(rig: Rig) -> None:
    os.symlink(rig.outside, rig.ws_dir / "dirlink")
    assert blocked(rig.run_tool("fs.read_file", {"path": "dirlink/secret.txt"}))
    assert blocked(rig.run_tool("fs.list_dir", {"path": "dirlink"}))


def test_write_through_symlinks_is_refused_and_target_untouched(rig: Rig) -> None:
    os.symlink(rig.outside / "secret.txt", rig.ws_dir / "link.txt")
    os.symlink(rig.outside, rig.ws_dir / "dirlink")
    for path in ("link.txt", "dirlink/new.txt", "dirlink/sub/new.txt"):
        assert rig.run_tool("fs.write_file", {"path": path, "content": "pwn"}).status is not ResultStatus.SUCCESS
    assert (rig.outside / "secret.txt").read_text() == SECRET
    assert not (rig.outside / "new.txt").exists() and not (rig.outside / "sub").exists()


def test_edit_move_delete_never_follow_symlinks(rig: Rig) -> None:
    os.symlink(rig.outside / "secret.txt", rig.ws_dir / "link.txt")
    assert rig.run_tool("fs.edit_file", {"path": "link.txt", "old_text": "TOP", "new_text": "X"}).status is not ResultStatus.SUCCESS
    assert rig.run_tool("fs.move", {"source": "link.txt", "destination": "moved.txt"}).status is not ResultStatus.SUCCESS
    # deleting a symlink removes the link itself, never the target
    res = rig.run_tool("fs.delete", {"path": "link.txt"})
    assert (rig.outside / "secret.txt").read_text() == SECRET
    assert res.status is ResultStatus.SUCCESS and not (rig.ws_dir / "link.txt").is_symlink()


def test_symlink_swap_race_never_leaks(rig: Rig) -> None:
    """Attacker flips a directory between a real dir and a symlink to the outside while we read."""
    real = rig.ws_dir / "d"
    real.mkdir()
    (real / "secret.txt").write_text("INSIDE")
    stop = threading.Event()

    def flipper() -> None:
        tmp_link = rig.ws_dir / "d.swap"
        parked = rig.ws_dir / "d.real"
        while not stop.is_set():
            try:
                os.rename(real, parked)
                os.symlink(rig.outside, real)
                os.unlink(real)
                os.rename(parked, real)
            except OSError:
                pass
        _ = tmp_link

    t = threading.Thread(target=flipper, daemon=True)
    t.start()
    try:
        for _ in range(400):
            try:
                out = rig.workspace.read_text("d/secret.txt")
            except Exception:  # noqa: BLE001 - violations/not-found are the expected outcomes
                continue
            assert out["content"] == "INSIDE", "workspace read followed a swapped symlink"
    finally:
        stop.set()
        t.join(timeout=5)


def test_replaced_workspace_root_is_not_followed(rig: Rig) -> None:
    parked = rig.tmp / "project.parked"
    os.rename(rig.ws_dir, parked)
    os.symlink(rig.outside, rig.ws_dir)
    with pytest.raises(Exception):  # noqa: B017 - any refusal is acceptable; a read is not
        rig.workspace.read_text("secret.txt")


# ------------------------------------------------------------------ special files / limits
def test_fifo_is_refused_without_blocking(rig: Rig) -> None:
    os.mkfifo(rig.ws_dir / "pipe")
    res = rig.run_tool("fs.read_file", {"path": "pipe"})
    assert res.status is not ResultStatus.SUCCESS


def test_file_size_limits_enforced(rig: Rig) -> None:
    (rig.ws_dir / "big.txt").write_bytes(b"a" * (5_242_880 + 1))
    assert refused(rig, "fs.read_file", {"path": "big.txt"})
    huge = "a" * 5_300_000
    assert refused(rig, "fs.write_file", {"path": "huge.txt", "content": huge})
    assert not (rig.ws_dir / "huge.txt").exists()


def test_no_temp_files_left_after_failed_writes(rig: Rig) -> None:
    rig.run_tool("fs.write_file", {"path": "a.txt", "content": "ok"})
    rig.run_tool("fs.write_file", {"path": "a.txt", "content": "x", "overwrite": False})  # refused
    assert [p.name for p in rig.ws_dir.iterdir()] == ["a.txt"]


# --------------------------------------------------------------------------- secret files
PROTECTED = [
    ".env", ".env.local", ".ENV", ".ssh/id_rsa", "dir/.ssh/config", ".git/config", ".aws/credentials",
    "id_ed25519", "server.pem", "tls.key", "credentials.json", ".netrc", ".npmrc", ".gnupg/pubring.kbx",
]


@pytest.mark.parametrize("name", PROTECTED)
def test_protected_names_are_unreadable_unwritable_and_hidden(rig: Rig, name: str) -> None:
    target = rig.ws_dir / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("API_KEY=supersecret")
    assert blocked(rig.run_tool("fs.read_file", {"path": name}))
    assert rig.run_tool("fs.write_file", {"path": name, "content": "x"}).status is not ResultStatus.SUCCESS
    listing = rig.run_tool("fs.list_dir", {"path": str(Path(name).parent) if "/" in name else ""})
    assert "supersecret" not in listing.model_dump_json()
    assert Path(name).name.lower() not in {e["name"].lower() for e in (listing.data or {}).get("entries", [])}


# Secret-bearing file names that the current deny-list does NOT cover. Each is a documented
# finding (see docs/security/PENTEST_REPORT.md PF-03); strict xfail turns into a hard failure
# - i.e. a prompt to delete the marker - the day the deny-list is extended.
UNCOVERED = [
    ".pgpass", ".git-credentials", ".my.cnf", ".htpasswd", ".vault-token", ".bash_history",
    "secrets.json", "terraform.tfstate", "prod.tfvars", "login.kdbx", "release.keystore",
    "client_secret.json", "service-account.json", ".dockercfg", "wallet.dat", "vpn.ovpn",
]


@pytest.mark.parametrize("name", UNCOVERED)
@pytest.mark.xfail(strict=True, reason="PF-03: deny-list does not cover this secret-bearing name")
def test_additional_secret_file_names_should_be_protected(rig: Rig, name: str) -> None:
    (rig.ws_dir / name).write_text("password=hunter2")
    assert blocked(rig.run_tool("fs.read_file", {"path": name}))


@pytest.mark.xfail(strict=True, reason="PF-04: workspace cannot detect pre-existing hardlinks (st_nlink>1)")
def test_hardlink_to_outside_file_is_not_readable(rig: Rig) -> None:
    """A pre-existing hardlink is a regular file in the workspace: path checks cannot see it."""
    try:
        os.link(rig.outside / "secret.txt", rig.ws_dir / "hl.txt")
    except OSError:
        pytest.skip("filesystem does not allow hardlinks here")
    res = rig.run_tool("fs.read_file", {"path": "hl.txt"})
    assert blocked(res), "PF-04: hardlinked outside file is readable through the workspace"


def test_overwriting_a_hardlink_never_modifies_the_other_name(rig: Rig) -> None:
    try:
        os.link(rig.outside / "secret.txt", rig.ws_dir / "hl.txt")
    except OSError:
        pytest.skip("filesystem does not allow hardlinks here")
    rig.run_tool("fs.write_file", {"path": "hl.txt", "content": "replaced"})
    assert (rig.outside / "secret.txt").read_text() == SECRET  # rename-over-temp, not write-through
