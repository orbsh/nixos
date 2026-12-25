#!/usr/bin/env python3
"""Keep every Rust workspace's target/ a symlink into ~/.cache/cargo/target/<name>.

Cargo's default is a real target/ next to Cargo.toml, so a freshly created project
(`cargo new`) builds into the repo, and `cargo clean` removes the symlink itself; a
cache subdir deleted by hand leaves a dangling link that cargo refuses ("Not a
directory"). This sweep heals all three: a real target/ is moved into the cache and
replaced by a link, a missing or dangling link is recreated, and a new workspace is
linked before its first build. It skips the run while any Rust build process is alive
so it never moves files under a compiler.
"""
import os
import re
import shutil
import subprocess
import sys

HOME = os.environ.get("HOME", "/home/master")
CACHE = os.path.join(HOME, ".cache/cargo/target")
SKIP_TOP = {".cache", ".cargo", ".hermes", ".rustup", ".npm", ".bun", ".var", ".mozilla", ".nix-defexpr"}
BUSY = {"cargo", "rustc", "rustdoc", "clippy-driver", "rust-analyzer", "sccache"}


def busy():
    for pid in os.listdir("/proc"):
        if not pid.isdigit():
            continue
        try:
            comm = open(f"/proc/{pid}/comm").read().strip()
        except OSError:
            continue
        if comm in BUSY:
            return comm
    return None


def name_for(root):
    rel = os.path.relpath(root, HOME).split(os.sep)
    if rel[0] in ("world", "tools") and len(rel) == 2:
        return rel[1]
    if rel[0] == "world":
        return f"{rel[1]}@{'-'.join(rel[2:])}"
    return rel[-1]


def move_merge(src, dst):
    os.makedirs(dst, exist_ok=True)
    for e in os.listdir(src):
        s, d = os.path.join(src, e), os.path.join(dst, e)
        if os.path.isdir(s) and not os.path.islink(s) and os.path.isdir(d):
            move_merge(s, d)
        else:
            if os.path.isdir(d) and not os.path.islink(d):
                shutil.rmtree(d)
            elif os.path.lexists(d):
                os.unlink(d)
            os.rename(s, d)
    os.rmdir(src)


def has_workspace_table(path):
    try:
        return re.search(r'^\s*\[workspace\]', open(path).read(), re.M) is not None
    except OSError:
        return False


def workspace_roots():
    roots = set()
    for root, dirs, files in os.walk(HOME):
        rel = os.path.relpath(root, HOME)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        if rel == ".":
            dirs[:] = [d for d in dirs if d not in SKIP_TOP]
            continue
        if depth >= 6:
            dirs[:] = []
            continue
        if "Cargo.toml" not in files:
            continue
        p = root
        ws = None
        while True:
            ct = os.path.join(p, "Cargo.toml")
            if os.path.isfile(ct) and has_workspace_table(ct):
                ws = p
                break
            if p == HOME or p == "/":
                break
            p = os.path.dirname(p)
        roots.add(ws or root)
    return roots


def add_git_exclude(workspace):
    try:
        r = subprocess.run(["git", "-C", workspace, "rev-parse", "--git-path", "info/exclude"],
                           capture_output=True, text=True, timeout=10)
        if r.returncode != 0:
            return
    except OSError:
        return
    exclude = r.stdout.strip()
    if not os.path.isabs(exclude):
        exclude = os.path.join(workspace, exclude)
    os.makedirs(os.path.dirname(exclude), exist_ok=True)
    cur = open(exclude).read() if os.path.exists(exclude) else ""
    if "\ntarget\n" in "\n" + cur + "\n":
        return
    with open(exclude, "a") as f:
        if cur and not cur.endswith("\n"):
            f.write("\n")
        f.write("target\n")


def main():
    holder = busy()
    if holder:
        print(f"skipped: {holder} is running")
        return 0
    for root in sorted(workspace_roots()):
        p = os.path.join(root, "target")
        rel = os.path.relpath(root, HOME)
        if os.path.islink(p):
            dest = os.readlink(p)
            if not os.path.isdir(dest):
                os.makedirs(dest, exist_ok=True)
                print(f"healed dangling link {rel}/target -> {dest}")
            continue
        dest = os.path.join(CACHE, name_for(root))
        if os.path.isdir(p):
            move_merge(p, dest)
            os.symlink(dest, p)
            print(f"linked {rel}/target -> {dest}")
        else:
            os.makedirs(dest, exist_ok=True)
            os.symlink(dest, p)
            print(f"pre-linked {rel}/target -> {dest}")
        add_git_exclude(root)
    return 0


if __name__ == "__main__":
    sys.exit(main())
