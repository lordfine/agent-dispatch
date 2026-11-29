"""检查模型请求落点并用 Windows 自带通知提醒；不调用模型。"""

from __future__ import annotations

import argparse
import base64
import csv
import html
import io
import json
import math
import re
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from 组合解析 import config_root, load_config, load_current_combination, normalize_model, normalize_target, parse_magpie_claude_main_model, run_cli, run_command, write_state


DISPATCH_ROOT = Path(__file__).resolve().parents[1]
CHECK_ERROR_GROUP = "__检查出错__"


def parse_usage_csv(text: str) -> list[dict[str, str]]:
    reader = csv.DictReader(io.StringIO(text.lstrip("﻿")), strict=True)
    columns = set(reader.fieldnames or [])
    if not {"requested_model", "provider", "status"} <= columns or not {"served_model", "model"} & columns:
        raise ValueError("magpie usage CSV 缺少请求、来源、状态或实际模型列")
    rows = list(reader)
    if any(None in row or any(value is None for value in row.values()) for row in rows):
        raise ValueError("magpie usage CSV 存在列数不一致的记录")
    return rows


def filter_request_rows(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    """日志导入行不是派活请求；旧版 CSV 没有 source 列时仍保留。"""
    return [row for row in rows if row.get("source", "").strip().lower() != "log"]


def count_direct_model_sessions(rows: list[dict[str, str]], main_model: str) -> dict[str, dict[str, int]]:
    main_model = normalize_target(main_model)
    sessions: dict[str, set[str]] = {}
    counts: dict[str, dict[str, int]] = {}
    for row in filter_request_rows(rows):
        requested = normalize_target(row.get("requested_model", "").strip())
        if not requested or requested.startswith("group/") or requested in (main_model, main_model.split("/", 1)[-1]):
            continue
        count = counts.setdefault(requested, {"sessions": 0, "requests": 0, "missing_sessions": 0})
        count["requests"] += 1
        session = row.get("session", "").strip()
        if session:
            sessions.setdefault(requested, set()).add(session)
            count["sessions"] = len(sessions[requested])
        else:
            count["missing_sessions"] += 1
    return dict(sorted(counts.items()))


def _expand_members(members: list[str], groups: dict[str, list[str]], root_group: str) -> set[str]:
    models: set[str] = set()
    # 禁止沿池组绕回角色组，避免把角色组的后备成员算进第一顺位。
    visited = {root_group}
    pending = members.copy()
    while pending:
        member = normalize_model(pending.pop())
        if not member.startswith("group/"):
            models.add(member)
            continue
        name = normalize_target(member.removeprefix("group/"))
        if name not in visited:
            visited.add(name)
            pending.extend(groups.get(name, []))
    return models


def analyze_usage(rows: list[dict[str, str]], groups: dict[str, list[str]], fallback_min_requests: int = 10, fallback_ratio: float = 0.3) -> list[dict[str, str]]:
    grouped: dict[str, Counter[str]] = {}
    for row in filter_request_rows(rows):
        if not re.fullmatch(r"2\d\d", str(row.get("status", "")).strip()):
            continue
        requested = row.get("requested_model", "").strip()
        if not requested.startswith("group/"):
            continue
        name = normalize_target(requested[len("group/"):])
        provider = row.get("provider", "").strip()
        served = (row.get("served_model", "").strip() or row.get("model", "").strip())
        if not provider or not served:
            raise ValueError("成功的组请求缺少来源或实际模型，无法判断落点")
        grouped.setdefault(name, Counter())[normalize_model(f"{provider}/{served}")] += 1
    issues: list[dict[str, str]] = []
    for name, counts in sorted(grouped.items()):
        members = groups.get(name, [])
        if not members:
            issues.append({"type": "unknown_group", "group": name, "message": f"落点异常：组 {name} 不在当前组合中（{sum(counts.values())} 次）"})
            continue
        first_models = _expand_members(members[:1], groups, name)
        all_models = first_models | _expand_members(members[1:], groups, name)
        unknown = sorted(counts.keys() - all_models)
        if unknown:
            details = "、".join(f"{model}（{counts[model]} 次）" for model in unknown)
            issues.append({"type": "out_of_group", "group": name, "message": f"落点异常：组 {name} 落到组外成员 {details}"})
        total = sum(counts.values())
        fallback = total - sum(counts[model] for model in first_models)
        if total > fallback_min_requests and fallback / total > fallback_ratio:
            details = "、".join(f"{model}（{count} 次）" for model, count in sorted(counts.items()))
            issues.append({"type": "fallback_ratio", "group": name, "message": f"兜底偏高：组 {name} 共 {total} 次，非第一顺位 {fallback} 次（{fallback / total:.1%}，阈值 {fallback_ratio:.1%}）；实际模型明细：{details}"})
    return issues


def _read_notification_state(state_path: Path) -> dict[str, int | float]:
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(state, dict):
        return {}
    return {key: value for key, value in state.items() if isinstance(key, str) and type(value) in (int, float) and math.isfinite(value)}


def filter_notification_groups(groups: list[str], state_path: Path, now: float | None = None, interval_seconds: float = 3600, record: bool = True) -> list[str]:
    current = time.time() if now is None else now
    state = _read_notification_state(state_path)
    allowed = []
    for group in dict.fromkeys(groups):
        previous = state.get(group)
        if previous is None or current < previous or current - previous >= interval_seconds:
            allowed.append(group)
            state[group] = current
    if allowed and record:
        # 计算告警期间可能有另一进程写入；写入前重新读并合并，避免覆盖它新增的组。
        latest = _read_notification_state(state_path)
        latest.update({group: current for group in allowed})
        write_state(state_path, latest)
    return allowed


def show_toast(messages: list[str]) -> tuple[bool, str]:
    """通知文字通过 Base64 传给 PowerShell，不拼入可执行语句。"""
    xml = '<toast><visual><binding template="ToastGeneric"><text>落点检查提醒</text><text>' + html.escape("；".join(messages), quote=True) + "</text></binding></visual></toast>"
    payload = base64.b64encode(xml.encode("utf-8")).decode("ascii")
    script = (
        "$ErrorActionPreference='Stop';"
        "[Windows.UI.Notifications.ToastNotificationManager,Windows.UI.Notifications,ContentType=WindowsRuntime] > $null;"
        "[Windows.Data.Xml.Dom.XmlDocument,Windows.Data.Xml.Dom.XmlDocument,ContentType=WindowsRuntime] > $null;"
        "$x=New-Object Windows.Data.Xml.Dom.XmlDocument;"
        f"$x.LoadXml([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{payload}')));"
        "$n=[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe');"
        "$n.Show([Windows.UI.Notifications.ToastNotification]::new($x));"
    )
    encoded = base64.b64encode(script.encode("utf-16le")).decode("ascii")
    try:
        run_command(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], 10)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        return False, "Windows 通知未弹出：系统通知调用失败或通知被禁用，问题已打印"
    return True, "Windows 通知已提交（是否显示未确认）"


def _notify_issues(issues: list[dict[str, str]], interval: float) -> None:
    state = config_root(DISPATCH_ROOT) / "状态" / "落点通知.json"
    names = filter_notification_groups([issue["group"] for issue in issues], state, interval_seconds=interval, record=False)
    if not names:
        print("通知已去重：同组问题仍在通知间隔内")
        return
    notified, message = show_toast([issue["message"] for issue in issues if issue["group"] in names])
    print(message)
    if notified:
        _ = filter_notification_groups(names, state, interval_seconds=interval)


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description="检查当前组合的实际落点，不调用模型", allow_abbrev=False)
    parser.add_argument("--窗口", default="1h", help="magpie 用量窗口，默认 1h")
    parser.add_argument("--不通知", action="store_true", help="仅打印，不写通知去重状态")
    parser.add_argument("--precheck", action="store_true", help="始终退出 1，阻止 Orca 定时任务唤起代理")
    try:
        args = parser.parse_args(arguments)
    except SystemExit as exc:
        return 1 if exc.code == 0 else 2
    precheck = args.precheck
    interval = 3600  # 检查配置读取失败时沿用默认通知间隔。
    try:
        config = load_config(config_root(DISPATCH_ROOT) / "检查配置.json")
        landing = config["落点检查"]
        interval = landing.get("通知间隔秒", interval)
        combination = load_current_combination(DISPATCH_ROOT)
        text = run_command(["magpie", "usage", "--csv", "--last", args.窗口], config["检查超时秒"])
        rows = filter_request_rows(parse_usage_csv(text))
        main_model = parse_magpie_claude_main_model(run_command(["magpie", "claude"], config["检查超时秒"]))
        direct = count_direct_model_sessions(rows, main_model)
        if direct:
            print("直接写模型名的派法（按模型分别统计会话，同一会话可出现在多个模型下）：")
            for model, count in direct.items():
                missing = f"；另有 {count['missing_sessions']} 条缺会话标识，未计入会话数" if count["missing_sessions"] else ""
                print(f"  {model}：{count['sessions']} 个会话，{count['requests']} 条请求{missing}")
        issues = analyze_usage(rows, combination["groups"], landing["兜底最少请求数"], landing["兜底占比阈值"])
        if not issues:
            print("落点正常")
            return 1 if precheck else 0
        for issue in issues:
            print(issue["message"])
        if not args.不通知:
            _notify_issues(issues, interval)
        return 1
    except Exception as exc:
        if isinstance(exc, (ValueError, RuntimeError)):
            reason = str(exc)
        elif isinstance(exc, (OSError, csv.Error, subprocess.SubprocessError)):
            reason = "读取文件或执行检查失败，请检查本机环境"
        elif precheck:
            reason = f"未预期异常（{type(exc).__name__}）"
        else:
            raise
        print(f"落点检查错误：{reason}")
        if precheck and not args.不通知:
            try:
                _notify_issues([{"group": CHECK_ERROR_GROUP, "message": f"检查本身出错：{reason}"}], interval)
            except Exception as notification_error:
                print(f"检查错误通知处理失败（{type(notification_error).__name__}）")
        return 1 if precheck else 2


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main()))
