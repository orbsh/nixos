#!/usr/bin/env python3
"""定时更新 flake inputs -> 构建系统闭包 -> 写 Markdown 报告 -> 发可点击通知。

只产出 `result` 链接与报告，绝不激活（switch）：新配置由人看过报告后再手动 switch。
由 systemd timer 以仓库属主身份运行（见 modules/system/units/nixos-auto-build.nix）。

用法：
  nixos-auto-build.py --repo <dir> --host <attr> --report-dir <dir>
                      [--result-link result] [--notify-bin <path>]
"""
import argparse
import datetime
import json
import os
import subprocess
import sys

NIX = "nix"
NH = "nh"
TAIL_LINES = 60


def log_line(line):
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def read_lock(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def input_desc(lock, name):
    """flake.lock 里 root 输入的描述：rev（或 narHash 前 16 位）+ 日期。"""
    if not lock:
        return "—"
    nodes = lock.get("nodes", {})
    ref = nodes.get("root", {}).get("inputs", {}).get(name)
    if isinstance(ref, list):
        return "跟随 " + str(ref[0]) if ref else "—"
    node = nodes.get(ref, {}) if isinstance(ref, str) else {}
    locked = node.get("locked", {}) or {}
    rev = locked.get("rev")
    if rev:
        desc = "`%s`" % rev[:7]
    elif locked.get("narHash"):
        desc = "`%s…`" % str(locked["narHash"])[:18]
    else:
        return "—"
    ts = locked.get("lastModified")
    if ts:
        try:
            desc += " (" + datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d") + ")"
        except (OverflowError, OSError, ValueError):
            pass
    return desc


def input_keys(lock):
    if not lock:
        return []
    return sorted((lock.get("nodes", {}).get("root", {}).get("inputs", {}) or {}).keys())


def changed_inputs(before, after):
    """返回 [(name, old_desc, new_desc)]，只列这次真的变了的根输入。"""
    names = sorted(set(input_keys(before)) | set(input_keys(after)))
    out = []
    for name in names:
        old = input_desc(before, name)
        new = input_desc(after, name)
        if old != new and not new.startswith("跟随") and not old.startswith("跟随"):
            out.append((name, old, new))
    return out


def run_logged(cmd, log_fh, cwd, env, timeout=None):
    log_fh.write("$ " + " ".join(cmd) + "\n")
    log_fh.flush()
    try:
        done = subprocess.run(cmd, cwd=cwd, env=env, stdout=log_fh,
                              stderr=subprocess.STDOUT, timeout=timeout,
                              stdin=subprocess.DEVNULL)
        log_fh.write("\n[exit %d]\n\n" % done.returncode)
        log_fh.flush()
        return done.returncode
    except subprocess.TimeoutExpired:
        log_fh.write("\n[timeout after %ss]\n\n" % timeout)
        log_fh.flush()
        return 124
    except OSError as exc:
        log_fh.write("\n[spawn failed: %s]\n\n" % exc)
        log_fh.flush()
        return 127


def tail_lines(path, n):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return ""
    return "\n".join(lines[-n:])


def write_report(report_dir, stamp, host, status, started, elapsed, old_system,
                 new_system, lock_changed, closure_diff, log_tail, log_path,
                 skipped_update=False):
    path = os.path.join(report_dir, stamp + ".md")
    lines = [
        "# NixOS 自动构建报告",
        "",
        "- 时间：" + started.strftime("%Y-%m-%d %H:%M:%S %Z"),
        "- 主机：`%s`" % host,
        "- 结果：**%s**" % ("成功" if status == "ok" else "失败"),
        "- 新配置：`%s`" % (new_system or "—"),
        "- 旧配置：`%s`" % (old_system or "—"),
        "- 耗时：%ds" % round(elapsed),
        "",
    ]

    if status == "ok":
        lines += ["## flake 输入变化", ""]
        if skipped_update:
            lines += ["已跳过输入更新（只按当前 `flake.lock` 构建）。", ""]
        elif lock_changed:
            lines += ["| 输入 | 旧 | 新 |", "| --- | --- | --- |"]
            for name, old, new in lock_changed:
                lines.append("| %s | %s | %s |" % (name, old, new))
            lines += ["", "`flake.lock` 已改写（工作树内，未提交）。", ""]
        else:
            lines += ["无变化。", ""]

        lines += ["## 包变化", ""]
        if closure_diff.strip():
            body = closure_diff.strip("\n")
            n = len(body.splitlines())
            lines += ["共 %d 行（`nix store diff-closures`）：" % n, "", "```text", body, "```", ""]
        elif old_system and new_system and old_system != new_system:
            lines += ["`nix store diff-closures` 无输出（无包版本差异）；系统配置内容有变化（新/旧配置路径不同）。", ""]
        else:
            lines += ["无变化（与上次构建相同的系统闭包）。", ""]

        lines += [
            "## 下一步",
            "",
            "在仓库里执行 `nh os switch .#%s` 激活新配置。" % host,
            "",
        ]
    else:
        lines += [
            "## 失败原因（构建日志末尾）",
            "",
            "完整日志：`%s`" % log_path,
            "",
            "```text",
            log_tail.strip("\n"),
            "```",
            "",
        ]

    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines))
    latest = os.path.join(report_dir, "latest.md")
    tmp = latest + ".tmp"
    try:
        os.unlink(tmp)
    except FileNotFoundError:
        pass
    os.symlink(stamp + ".md", tmp)
    os.replace(tmp, latest)
    return path


def notify(notify_bin, title, body, target):
    if not notify_bin or not os.path.exists(notify_bin):
        log_line("notify: wrapper not found (%s), skipped" % notify_bin)
        return
    env = dict(os.environ)
    env["JUMP_TARGET"] = target
    # system service 环境里没有会话变量：按运行 uid 补，notify-send 包装靠它找总线
    env.setdefault("XDG_RUNTIME_DIR", "/run/user/%d" % os.getuid())
    try:
        subprocess.run([notify_bin, "-a", "NixOS", "-u", "normal", title, body],
                       env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        log_line("notify: failed: %s" % exc)


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", required=True)
    ap.add_argument("--host", required=True)
    ap.add_argument("--report-dir", required=True)
    ap.add_argument("--result-link", default="result")
    ap.add_argument("--notify-bin", default="")
    ap.add_argument("--timeout", type=int, default=3 * 3600)
    ap.add_argument("--skip-update", action="store_true",
                    help="不要运行 nix flake update，只按当前 flake.lock 构建")
    args = ap.parse_args(argv)

    os.makedirs(args.report_dir, exist_ok=True)
    started = datetime.datetime.now().astimezone()
    elapsed = 0.0
    stamp = started.astimezone().strftime("%Y-%m-%d_%H%M%S")
    log_path = os.path.join(args.report_dir, stamp + ".log")
    env = dict(os.environ)
    env.setdefault("HOME", os.path.expanduser("~"))

    lock_path = os.path.join(args.repo, "flake.lock")
    lock_before = read_lock(lock_path)
    result_abs = os.path.join(args.repo, args.result_link)
    old_system = os.path.realpath(result_abs) if os.path.islink(result_abs) else ""
    if not old_system or not os.path.isdir(old_system):
        old_system = os.path.realpath("/run/current-system") \
            if os.path.isdir("/run/current-system") else ""

    status = "ok"
    new_system = ""
    closure_diff = ""
    lock_changed = []
    log_tail = ""

    try:
        with open(log_path, "w", encoding="utf-8") as log_fh:
            if not args.skip_update:
                rc = run_logged([NIX, "flake", "update"], log_fh, args.repo, env)
                if rc != 0:
                    status = "failed"
            lock_after = read_lock(lock_path)
            lock_changed = changed_inputs(lock_before, lock_after)

            if status == "ok":
                cmd = [NH, "os", "build", ".#" + args.host,
                       "--out-link", args.result_link, "-d", "never"]
                rc = run_logged(cmd, log_fh, args.repo, env, timeout=args.timeout)
                if rc != 0:
                    status = "failed"
                else:
                    if os.path.islink(result_abs):
                        new_system = os.path.realpath(result_abs)

            if status == "ok" and old_system and new_system and old_system != new_system:
                try:
                    diff = subprocess.run([NIX, "store", "diff-closures", old_system, new_system],
                                          cwd=args.repo, env=env, stdin=subprocess.DEVNULL,
                                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                          text=True, timeout=600)
                    closure_diff = diff.stdout
                except (OSError, subprocess.SubprocessError) as exc:
                    closure_diff = "(diff-closures failed: %s)" % exc
    finally:
        elapsed = (datetime.datetime.now().astimezone() - started).total_seconds()

    if status != "ok":
        log_tail = tail_lines(log_path, TAIL_LINES)

    report = write_report(args.report_dir, stamp, args.host, status, started, elapsed,
                          old_system, new_system, lock_changed, closure_diff,
                          log_tail, log_path, skipped_update=args.skip_update)
    log_line("report: %s" % report)

    config_changed = bool(old_system and new_system and old_system != new_system)
    something_changed = bool(lock_changed) or bool(closure_diff.strip()) or config_changed
    if status != "ok":
        summary = "flake 更新或构建失败"
        notify(args.notify_bin, "NixOS 自动构建失败（%s）" % args.host,
               summary + " · %s · 点击查看报告" % stamp, "open:" + report)
    elif something_changed:
        parts = []
        if lock_changed:
            names = ", ".join(n for n, _, _ in lock_changed)
            parts.append("%d 个输入更新（%s）" % (len(lock_changed), names))
        if closure_diff.strip():
            parts.append("%d 行包变化" % len(closure_diff.strip().splitlines()))
        if not parts and config_changed:
            parts.append("系统配置有变化（无包版本差异）")
        notify(args.notify_bin, "NixOS 构建完成（%s）" % args.host,
               "，".join(parts) + " · 点击查看报告", "open:" + report)
    else:
        log_line("nothing changed; notification skipped")

    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
