"""每天首次派活前的只读环境体检；由调用方决定运行时机。"""

from __future__ import annotations

import argparse
import json
import math
import operator
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import islice
from pathlib import Path
from typing import NotRequired, TextIO, TypeGuard, TypedDict, cast

from 组合解析 import CommandFailure, Combination, config_root, load_config, load_current_combination, parse_magpie_claude_output, parse_magpie_claude_effort_output, parse_magpie_claude_main_model, parse_magpie_groups_output, redact_account_lock, run_cli, run_command, write_state
from 生效配置 import load_effective_config
from Codex速度档 import DISPATCH_HEADER, DISPATCH_MARKER, check_codex_speed_tier


DISPATCH_ROOT = Path(__file__).resolve().parents[1]
CONFIG_ROOT = config_root(DISPATCH_ROOT)
STATE_ROOT = CONFIG_ROOT / "状态"


def describe_difference(expected: list[str], actual: list[str] | None, missing: str) -> str:
    """“期望 …；实际 …”：账号锁只显示前四位。遮住后两边显示一样、实际却不同时，注明差在第几个成员的账号锁上。"""
    expected_display = " → ".join(map(redact_account_lock, expected))
    if actual is None:
        return f"期望 {expected_display}；实际 {missing}"
    actual_display = " → ".join(map(redact_account_lock, actual))
    hidden = [str(number) for number, (want, got) in enumerate(zip(expected, actual), 1) if want != got and redact_account_lock(want) == redact_account_lock(got)]
    where = f"第 {'、'.join(hidden)} 个成员的" if len(expected) > 1 else ""
    note = f"（{where}账号锁不同，只显示前四位）" if hidden else ""
    return f"期望 {expected_display}；实际 {actual_display}{note}"


def compare_combination(expected_groups: dict[str, list[str]], actual_groups: dict[str, list[str]], expected_claude: dict[str, str], actual_claude: dict[str, str], expected_effort: dict[str, str] | None = None, actual_effort: dict[str, str] | None = None, expected_present: Iterable[str] = ()) -> list[dict[str, str]]:
    differences: list[dict[str, str]] = []
    for name, expected in expected_groups.items():
        actual = actual_groups.get(name)
        if actual != expected:
            differences.append({"message": f"组 {name} 成员不一致：{describe_difference(expected, actual, '缺失')}"})
    # expected_present：group set 点到、却没写 models= 的组，没有成员可比，只查它在 magpie 里存不存在。
    # 声明了成员的组上面按成员比过了（不在 magpie 里会报“缺失”），这里不重复报。
    for name in dict.fromkeys(expected_present):
        if name not in expected_groups and name not in actual_groups:
            differences.append({"message": f"组 {name} 不存在：组合文件里有 group set {name}，magpie 里没有这个组"})
    for alias, expected in expected_claude.items():
        actual = actual_claude.get(alias)
        if actual != expected:
            differences.append({"message": f"档位 {alias} 不一致：{describe_difference([expected], [actual] if actual else None, '未单独设置（跟随主模型）')}"})
    for alias, expected in (expected_effort or {}).items():
        actual = (actual_effort or {}).get(alias)
        if actual != expected:
            differences.append({"message": f"推理档 {alias} 不一致：期望 {expected}；实际 {actual or '缺失'}"})
    return differences


def check_magpie(timeout: float) -> tuple[bool, str]:
    output = run_command(["magpie", "claude"], timeout)
    if not output.strip():
        raise ValueError("magpie claude 没有返回配置")
    return True, "magpie claude 正常返回"


def check_combination(timeout: float) -> tuple[bool, str]:
    combination: Combination = load_current_combination(DISPATCH_ROOT)
    deadline = time.monotonic() + timeout
    group_output = run_command(["magpie", "groups"], timeout)
    if re.search(r"^no routing groups yet(?: ·|$)", group_output, re.MULTILINE):
        groups = {}
    else:
        groups = parse_magpie_groups_output(group_output)
        if not groups:
            raise ValueError("无法解析 magpie 的组输出，需确认 CLI 输出格式")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("组合一致检查超时")
    output = run_command(["magpie", "claude"], remaining)
    # 别名都没单独设置时只打印主模型一行（2026-11-24 实测），交给后续比对报告未设置的别名。
    try:
        _ = parse_magpie_claude_main_model(output)
    except ValueError:
        raise ValueError("无法解析 magpie 的档位输出，需确认 CLI 输出格式") from None
    aliases = parse_magpie_claude_output(output)
    # group set 点到的组都交给比对：写了 models= 的在 member_specs 里，按成员比；没写的只查在不在。
    # 按文件顺序去重，报出来的先后才稳定。
    touched = dict.fromkeys(command["args"][0] for command in combination["commands"] if command["kind"] == "group set")
    differences = compare_combination(combination["member_specs"], groups, combination["claude"], aliases, combination["claude_effort"], parse_magpie_claude_effort_output(output), expected_present=touched)
    return (False, "；".join(item["message"] for item in differences)) if differences else (True, "当前组合成员、顺序、档位和推理档一致")


class OrcaStatus(TypedDict):
    app: dict[str, object]
    runtime: dict[str, object]


def is_orca_status(value: object) -> TypeGuard[OrcaStatus]:
    fields = log_object(value)
    return isinstance(fields.get("runtime"), dict) and isinstance(fields.get("app"), dict)


def parse_orca_status(output: str) -> OrcaStatus:
    try:
        data = log_object(cast(object, json.loads(output)))
        result = data.get("result")
        if data.get("ok") is not True or not is_orca_status(result):
            raise ValueError
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("无法解析 Orca 状态 JSON") from exc
    return result


def orca_command() -> str:
    return os.environ.get("ORCA_CLI_COMMAND") or ("orca-dev" if os.environ.get("ORCA_DEV_REPO_ROOT") else "orca")


def check_orca(timeout: float) -> tuple[bool, str]:
    result = parse_orca_status(run_command([orca_command(), "status", "--json"], timeout))
    runtime = result["runtime"]
    if not result.get("app", {}).get("running") or runtime.get("reachable") is not True or runtime.get("state") != "ready":
        return False, "Orca 应用或运行时尚未就绪"
    version = runtime.get("appVersion")
    if not isinstance(version, str) or not re.fullmatch(r"\d+(?:\.\d+)+(?:[-+][\w.-]+)?", version):
        raise ValueError("Orca 状态中没有有效版本号")
    path = STATE_ROOT / "Orca版本.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        previous = state["版本"]
        if not isinstance(previous, str):
            raise ValueError
    except FileNotFoundError:
        previous = None
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError("状态/Orca版本.json 损坏，请检查版本记录") from exc
    if previous != version:
        write_state(path, {"版本": version})
    if previous and previous != version:
        return True, f"Orca 从 {previous} 升到 {version}，重读 `orca skills get orchestration`"
    return True, f"Orca {version} 运行正常" + ("（首次记录版本）" if previous is None else "")


def check_remote(environment: str, timeout: float) -> tuple[bool, str]:
    result = parse_orca_status(run_command([orca_command(), "status", "--environment", environment, "--json"], timeout))
    runtime = result["runtime"]
    ready = runtime.get("reachable") is True and runtime.get("state") == "ready"
    return ready, "远程运行时可达" if ready else "远程运行时不可达或尚未就绪"


FINISHED_STATES = {"succeeded", "failed", "stopped", "cancelled", "canceled", "released"}
ACTIVE_STATES = {"ready", "running", "dispatched", "starting", "working"}


def count_workers(rows: Iterable[Mapping[str, object]]) -> dict[str, int]:
    """按任务状态计在跑：远程 worker 在本机账上的存活状态是 unverifiable，不能只认 liveness=live（2026-11-16 实测漏数）。"""
    counts = {"running": 0, "unknown": 0, "stop_unknown": 0, "exited": 0, "finished": 0}
    for row in rows:
        state = row.get("state")
        if state == "stop_unknown":
            counts["stop_unknown"] += 1
        elif row.get("liveness") == "exited":
            counts["exited"] += 1
        elif state in FINISHED_STATES:
            counts["finished"] += 1
        elif row.get("liveness") == "live" or row.get("outcome") == "in_progress" or state in ACTIVE_STATES:
            counts["running"] += 1
        else:
            counts["unknown"] += 1
    return counts


def compare_worker_limit(local: dict[str, int], remotes: dict[str, dict[str, int]], limit: int) -> tuple[bool, str]:
    counts = [local, *remotes.values()]
    remote_running = sum(item["running"] for item in remotes.values())
    message = f"本机账上 {local['running']}（含从本机派到远程机的）/ 远程机自己账上 {remote_running}，上限 {limit}"
    if remotes:
        message += "；远程分项：" + "、".join(f"{name} {item['running']}" for name, item in remotes.items())
    unknown = sum(item["unknown"] for item in counts)
    stopped = sum(item["stop_unknown"] for item in counts)
    exited = sum(item["exited"] for item in counts)
    finished = sum(item.get("finished", 0) for item in counts)
    message += f"；已退出 {exited}，已结束 {finished}，停止结果未知 {stopped}（均不计在跑）"
    if unknown:
        message += f"；状态不明 {unknown}（本机 {local['unknown']} / 远程 {sum(item['unknown'] for item in remotes.values())}），未计入"
    if local["running"] + remote_running >= limit:
        return False, message + "；已到上限，先别再派"
    return True, message


class BoundWorkerPage(ValueError):
    """调用方仍绑定到单个 Run，不能用该页计数。"""


def parse_worker_page(output: str, where: str, *, require_all: bool = False) -> tuple[list[dict[str, object]], str | None]:
    try:
        data = cast(object, json.loads(output))
    except ValueError:
        raise ValueError(f"{where}输出不是有效 JSON") from None
    if not isinstance(data, dict):
        raise ValueError(f"{where}JSON 顶层应为对象")
    fields = log_object(data)
    if fields.get("ok") is not True:
        raise ValueError(f"{where}Orca 未返回 ok=true")
    raw = fields.get("result")
    if not isinstance(raw, dict):
        raise ValueError(f"{where}缺少 result 或其类型不是对象")
    result = log_object(raw)
    scope = result.get("scope", {})
    if not isinstance(scope, dict):
        raise ValueError(f"{where}scope 应为对象")
    source = log_object(scope).get("source")
    if source == "bound":
        raise BoundWorkerPage(f"{where}只查到当前会话（bound），请检查 CLI 会话绑定，无法统计全机")
    if source == "flag":
        raise ValueError(f"{where}只查到指定 Run（flag），请检查 --run 参数，无法统计全机")
    if source != "all" and (source is not None or require_all):
        raise ValueError(f"{where}无法确认 scope.source 为全机范围（all）")
    page = result.get("workers")
    if not isinstance(page, list):
        raise ValueError(f"{where}缺少 workers 或其类型不是列表")
    for index, row in enumerate(cast(list[object], page), 1):
        if not isinstance(row, dict):
            raise ValueError(f"{where}workers 第 {index} 条应为对象")
    cursor = result.get("nextCursor")
    if cursor is not None:
        if not isinstance(cursor, str):
            raise ValueError(f"{where}nextCursor 应为字符串或 null")
        if not cursor:
            raise ValueError(f"{where}nextCursor 为空字符串")
    return cast(list[dict[str, object]], page), cursor


def check_workers(config: Mapping[str, object], timeout: float) -> tuple[bool, str]:
    deadline = time.monotonic() + timeout
    executable = orca_command()
    # load_config 已校验环境名列表和正整数上限。
    environments = cast(list[str], config.get("远程环境", []))
    limit = cast(int, config.get("worker上限", 7))

    def read_workers(environment: str) -> dict[str, int]:
        rows: list[dict[str, object]] = []
        seen_cursors: set[str] = set()
        cursor: str | None = None
        updates: dict[str, str | None] = {"ORCA_AGENT_SESSION_ID": None}
        retried = False
        while True:
            where = f"{environment} 全机 worker 第 {len(seen_cursors) + 1} 页，"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"{where}检查超时")
            command = [executable, "orchestration", "worker-list", "--environment", environment, "--json"]
            if cursor:
                command.extend(["--cursor", cursor])
            # 仅对子进程清除会话绑定，否则 CLI 默认只查当前 Run，漏掉其他会话。
            try:
                output = run_command(command, remaining, environment_updates=updates)
            except CommandFailure as exc:
                raise CommandFailure(f"{where}{exc}") from None
            except (TimeoutError, subprocess.TimeoutExpired):
                raise TimeoutError(f"{where}查询超时") from None
            except (OSError, subprocess.SubprocessError):
                raise ValueError(f"{where}无法执行 worker-list") from None
            try:
                page, cursor = parse_worker_page(output, where, require_all=retried)
            except BoundWorkerPage:
                if cursor is not None or retried:
                    raise
                # 保留实例、配对和环境选择，只在同一查询的子进程里隔离会话上下文。
                keep = {"ORCA_USER_DATA_PATH", "ORCA_CLI_COMMAND", "ORCA_DEV_REPO_ROOT",
                        "ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE", "ORCA_REMOTE_PAIRING"}
                updates = {key: None for key in os.environ if key.startswith("ORCA_") and key not in keep}
                retried = True
                continue
            if cursor in seen_cursors:
                raise ValueError(f"{where}nextCursor 重复，已停止翻页")
            rows.extend(page)
            if cursor is None:
                return count_workers(rows)
            seen_cursors.add(cursor)

    local = read_workers("local")
    remotes = {name: read_workers(name) for name in environments if name != "local"}
    return compare_worker_limit(local, remotes, limit)


def check_mcp(timeout: float) -> tuple[bool, str]:
    output = run_command(["claude", "mcp", "list"], timeout)
    failures = []
    connected = 0
    for line in output.splitlines():
        name = re.match(r"^\s*([^\s:：]+)[:：]", line)
        if not name:
            continue
        if re.search(r"✗|✘|×|⚠|failed|error|disconnected|timeout|needs authentication|失败|未连接|需.*认证", line, re.IGNORECASE):
            failures.append(name.group(1))
        elif re.search(r"✓|✔|connected|已连接", line, re.IGNORECASE):
            connected += 1
    if failures:
        return False, "连接失败：" + "、".join(failures)
    if connected:
        return True, f"{connected} 个服务连接正常"
    if re.search(r"no MCP servers|未配置.*MCP|没有.*MCP", output, re.IGNORECASE):
        return True, "未配置 MCP 服务"
    raise ValueError("MCP 没有可识别的检查结果，请确认 claude mcp list 输出格式")


class ExtensionRule(TypedDict):
    名称: str
    命令: list[str]
    正则: str
    比较: NotRequired[str]
    阈值: float


def check_extension(rule: ExtensionRule, timeout: float) -> tuple[bool, str]:
    output = run_command(rule["命令"], timeout)
    try:
        values = [float(value) for value in re.findall(rule["正则"], output)]
    except ValueError as exc:
        raise ValueError("扩展检查正则捕获到非数值内容") from exc
    if not values or any(not math.isfinite(value) for value in values):
        raise ValueError("扩展检查未匹配到有效数值，无法判断是否正常")
    comparison = rule.get("比较", ">=")
    compare = {">=": operator.ge, ">": operator.gt, "<=": operator.le, "<": operator.lt, "==": operator.eq, "!=": operator.ne}[comparison]
    hits = [value for value in values if compare(value, rule["阈值"])]
    if hits:
        return False, f"{len(hits)}/{len(values)} 个数值触发 {comparison}{rule['阈值']:g}，触发值 {', '.join(f'{value:g}' for value in sorted(set(hits)))}"
    return True, f"{len(values)} 个数值均未触发 {comparison}{rule['阈值']:g}（范围 {min(values):g}～{max(values):g}）"


def check_dispatch_config() -> tuple[bool, str]:
    result = load_effective_config(Path.cwd(), CONFIG_ROOT / "config.toml")
    errors = result["errors"]
    if errors:
        return False, f"{errors[0]}；共 {len(errors)} 条，跑 生效配置.py 看全部"
    return True, "个人层和项目层配置正常" if any(result["files"].values()) else "没有个人或项目配置，使用默认约定"


def bot_display_name(bot: Path) -> str:
    try:
        name = json.loads((bot / "bot.json").read_text(encoding="utf-8"))["name"]
    except (OSError, KeyError, TypeError, ValueError):
        return bot.name
    return name if isinstance(name, str) and name.strip() else bot.name


def read_bot_installation(path: Path) -> tuple[str, str | None]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        version, commit = data["版本"], data["提交"]
        if not isinstance(version, str) or not version.strip():
            raise ValueError
        if commit is not None and (not isinstance(commit, str) or not commit.strip()):
            raise ValueError
    except FileNotFoundError:
        raise ValueError("缺少 安装信息.json") from None
    except (IsADirectoryError, KeyError, TypeError, ValueError):
        raise ValueError("安装信息.json 损坏") from None
    except OSError:
        raise ValueError("读不了 安装信息.json") from None
    return version, commit


def describe_bot_installation(version: str, commit: str | None) -> str:
    return f"版本 {version}，提交 {commit[:7] if commit is not None else 'null'}"


def orca_bot_directories(home: Path) -> list[Path]:
    try:
        return sorted(path for path in (home / ".orca" / "bots").iterdir() if path.is_dir())
    except FileNotFoundError:
        return []


BOT_SKILLS = ("dispatch", "dispatch-retro", "dispatch-feedback")


def soul_dispatch_version(text: str) -> str | None:
    # bot 内的体检可单独运行，派活标记规则与安装器的 找SOUL片段 一致。
    markers = re.findall(r"^<!-- dispatch:(?:begin|end)\b[^\r\n]*", text.removeprefix(chr(0xFEFF)), re.M)
    if not markers:
        return None
    if len(markers) == 2 and markers[1] == "<!-- dispatch:end -->":
        begin = re.fullmatch(r"<!-- dispatch:begin (\S+) -->", markers[0])
        if begin:
            return begin[1]
    raise ValueError("派活片段标记残缺、重复或顺序错误")


def check_bot_skills() -> tuple[bool, str]:
    installations: set[tuple[str, str | None]] = set()
    details: list[str] = []
    soul_problems: list[str] = []
    invalid_installation = False
    for bot in orca_bot_directories(Path.home()):
        skills = bot / "skills"
        missing = [skill for skill in BOT_SKILLS if not (skills / skill).is_dir()]
        if len(missing) == len(BOT_SKILLS) and not any(
            (skills / skill).exists() or (skills / skill).is_symlink() for skill in BOT_SKILLS
        ):
            continue
        name = bot_display_name(bot)
        if missing:
            invalid_installation = True
            details.append(f"{name}：缺少技能目录 {'、'.join(missing)}")
        if "dispatch" in missing:
            continue
        version = None
        try:
            version, commit = read_bot_installation(skills / "dispatch" / "安装信息.json")
        except ValueError as exc:
            invalid_installation = True
            details.append(f"{name}：版本 未知，提交 未知（{exc}）")
        else:
            installations.add((version, commit))
            details.append(f"{name}：{describe_bot_installation(version, commit)}")

        try:
            with (bot / "SOUL.md").open(encoding="utf-8", newline="") as file:
                soul = file.read()
        except FileNotFoundError:
            soul = ""
        except (OSError, UnicodeError):
            soul_problems.append(f"{name} 的 SOUL.md 无法读取")
            continue
        try:
            marker_version = soul_dispatch_version(soul)
        except ValueError as exc:
            soul_problems.append(f"{name} 的 SOUL.md {exc}")
        else:
            if marker_version is None:
                soul_problems.append(f"{name} 的 SOUL.md 没有派活标记")
            elif version is not None and marker_version != version:
                soul_problems.append(f"{name} 的 SOUL.md 标记版本 {marker_version}，安装版本 {version}")

    if not details:
        return False, "还没有 bot 装过派活技能，跑 安装.py --bot <名字>"
    if invalid_installation or len(installations) > 1 or soul_problems:
        if len(installations) > 1:
            details.insert(0, "版本或提交不一致")
        if soul_problems:
            details.extend([*soul_problems, "跑 安装.py --bot <名字> --写SOUL"])
        return False, "；".join(details)
    version, commit = installations.pop()
    return True, f"{len(details)} 个 bot，{describe_bot_installation(version, commit)}"


@dataclass
class BotModelHistory:
    models: dict[str, tuple[int, datetime, datetime]] = field(default_factory=dict)
    seen: set[tuple[str, str]] = field(default_factory=set)
    unreadable: bool = False

    def add(self, model: str, timestamp: datetime, request_id: object) -> None:
        if isinstance(request_id, str) and request_id:
            key = (model, request_id)
            if key in self.seen:
                return
            self.seen.add(key)
        count, first, last = self.models.get(model, (0, timestamp, timestamp))
        self.models[model] = count + 1, min(first, timestamp), max(last, timestamp)


def log_object(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def recent_session_logs(paths: Iterable[Path], cutoff: datetime) -> Iterator[Path]:
    oldest = cutoff.timestamp()
    for path in paths:
        try:
            modified_at = path.stat().st_mtime
        except FileNotFoundError:
            continue
        if modified_at >= oldest:
            yield path


def is_orca_worker_session(stream: TextIO, agent: str) -> bool:
    # Orca 在开头的用户消息里给出派活头；Codex 的环境提示可能更早写入。
    for line in islice(stream, 30):
        if DISPATCH_HEADER not in line:
            continue
        record = log_object(json.loads(line))
        if agent == "claude" and record.get("type") == "user":
            content = log_object(record.get("message")).get("content")
        elif agent == "codex" and record.get("type") == "response_item":
            payload = log_object(record.get("payload"))
            if payload.get("type") != "message" or payload.get("role") != "user":
                continue
            content = payload.get("content")
        else:
            continue
        if isinstance(content, list):
            texts = (log_object(block).get("text") for block in content)
        else:
            texts = (content,)
        for text in texts:
            if isinstance(text, str) and text.startswith(DISPATCH_HEADER + "\n"):
                header, separator, commands = text.partition("\n=== CLI COMMANDS ===\n")
                task = re.search(r"(?m)^Your task ID is: (task_[\w-]+)$", header)
                if separator and task:
                    for marker in DISPATCH_MARKER.finditer(commands.split("\n=== TASK ===", 1)[0]):
                        if task[1] == marker[1]:
                            return True
    return False


def log_time(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            result = datetime.fromisoformat(value)
        except ValueError:
            return None
        if result.tzinfo is not None:
            return result.astimezone(timezone.utc)
    return None


def collect_model_requests(stream: TextIO, agent: str, bot: Path, cutoff: datetime, now: datetime, history: BotModelHistory) -> None:
    if is_orca_worker_session(stream, agent):
        return
    stream.seek(0)
    for line in stream:
        if not line.strip():
            continue
        try:
            record = log_object(json.loads(line))
        except json.JSONDecodeError:
            if not line.endswith("\n"):
                continue  # 正在写入的最后一行，等下次体检再读。
            raise
        if agent == "claude":
            if record.get("type") != "assistant" or record.get("isSidechain") is True:
                continue
            cwd = record.get("cwd")
            if not isinstance(cwd, str) or Path(cwd) != bot:
                continue
            detail = log_object(record.get("message"))
            request_id = detail.get("id") or record.get("requestRef") or record.get("requestId")
        else:
            if record.get("type") != "turn_context":
                continue
            detail = log_object(record.get("payload"))
            request_id = detail.get("turn_id")
        model = detail.get("model")
        if not isinstance(model, str) or not model.strip() or model == "<synthetic>":
            continue
        timestamp = log_time(record.get("timestamp"))
        if timestamp is not None and cutoff <= timestamp <= now:
            history.add(model, timestamp, request_id)


def collect_claude_models(home: Path, bot: Path, cutoff: datetime, now: datetime, history: BotModelHistory) -> None:
    # Claude 每个非 ASCII 字母或数字字符换成一个连字符，包括盘符后的冒号和路径分隔符。
    project = home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(bot))
    try:
        paths = [path for path in project.iterdir() if path.suffix == ".jsonl"]
        for log in recent_session_logs(paths, cutoff):
            try:
                with log.open(encoding="utf-8-sig") as stream:
                    collect_model_requests(stream, "claude", bot, cutoff, now, history)
            except (OSError, ValueError):
                history.unreadable = True
    except FileNotFoundError:
        return
    except OSError:
        history.unreadable = True


def collect_codex_models(home: Path, histories: dict[Path, BotModelHistory], cutoff: datetime, now: datetime) -> None:
    sessions = Path(os.environ.get("CODEX_HOME") or home / ".codex") / "sessions"

    def on_walk_error(error: OSError) -> None:
        if not isinstance(error, FileNotFoundError):
            raise error

    paths = (
        Path(directory) / name
        for directory, _, names in os.walk(sessions, onerror=on_walk_error)
        for name in names
        if name.startswith("rollout-") and name.endswith(".jsonl")
    )
    scan_incomplete = False
    try:
        for log in recent_session_logs(paths, cutoff):
            history = None
            try:
                with log.open(encoding="utf-8-sig") as stream:
                    first_line = stream.readline()
                    if not first_line:
                        continue
                    meta = log_object(json.loads(first_line))
                    if meta.get("type") != "session_meta":
                        continue
                    payload = log_object(meta.get("payload"))
                    cwd = payload.get("cwd")
                    if not isinstance(cwd, str) or Path(cwd) not in histories:
                        continue
                    bot = Path(cwd)
                    if any(source == "subagent" or "subagent" in log_object(source)
                           for source in (payload.get("source"), payload.get("thread_source"))):
                        continue
                    history = histories[bot]
                    collect_model_requests(stream, "codex", bot, cutoff, now, history)
            except (OSError, ValueError):
                if history is None:
                    scan_incomplete = True
                else:
                    history.unreadable = True
    except OSError:
        scan_incomplete = True
    if scan_incomplete:
        for history in histories.values():
            history.unreadable = True


def describe_model_history(history: BotModelHistory) -> str:
    def utc_text(timestamp: datetime) -> str:
        return timestamp.isoformat(timespec="seconds").replace("+00:00", "Z")

    return "、".join(
        f"{model} {count} 次（首 {utc_text(first)}，末 {utc_text(last)}）"
        for model, (count, first, last) in sorted(history.models.items())
    )


def check_main_bot_models(config: dict[str, object], *, now: datetime | None = None) -> tuple[bool, str]:
    expected = config.get("主bot模型", {})
    invalid_config = "检查配置.json 的主bot模型必须是 bot 名字到非空模型名（或模型名数组）的对象"
    if not isinstance(expected, dict):
        raise ValueError(invalid_config)
    # 仅报告也要读取记录，缺少日志或配置仍然单独报出。
    expected_models: dict[str, list[str] | None] = {}
    for name, value in expected.items():
        models = [value] if isinstance(value, str) else value
        if not isinstance(name, str) or not name.strip() or not isinstance(models, list) or not models:
            raise ValueError(invalid_config)
        if any(not isinstance(model, str) or not model.strip() for model in models):
            raise ValueError(invalid_config)
        expected_models[name] = None if value == "仅报告" else cast(list[str], models)
    hours = config.get("主bot模型窗口小时", 24)
    now = now if now is not None else datetime.now(timezone.utc)
    try:
        if not isinstance(hours, (int, float)) or isinstance(hours, bool) or hours <= 0:
            raise ValueError
        cutoff = now - timedelta(hours=hours)
    except (ValueError, OverflowError):
        raise ValueError("检查配置.json 的主bot模型窗口小时必须是有效正数") from None

    home = Path.home()
    bots: list[tuple[str, BotModelHistory]] = []
    codex: dict[Path, BotModelHistory] = {}
    problems: list[str] = []
    for bot in orca_bot_directories(home):
        try:
            definition = log_object(json.loads((bot / "bot.json").read_text(encoding="utf-8")))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            problems.append(f"{bot.name}：没查到：无法读取 bot.json")
            continue
        if not definition:
            problems.append(f"{bot.name}：没查到：bot.json 不是有效配置")
            continue
        agent = definition.get("agent")
        if agent not in ("claude", "codex"):
            continue
        name = definition.get("name") or bot.name
        if not isinstance(name, str) or not name.strip():
            name = bot.name
        history = BotModelHistory()
        bots.append((name, history))
        if agent == "claude":
            collect_claude_models(home, bot, cutoff, now, history)
        else:
            codex[bot] = history
    if codex:
        collect_codex_models(home, codex, cutoff, now)

    passed: list[str] = []
    reports: list[str] = []
    for name, history in bots:
        rule = name if name in expected_models else "*"
        allowed_models = expected_models.get(rule)
        reasons: list[str] = []
        if history.unreadable:
            reasons.append("没查到：无法读取或解析部分会话日志")
        elif not history.models:
            reasons.append(f"没查到：最近 {hours:g} 小时没有主会话模型记录")
        if rule not in expected_models:
            reasons.append("未配置期望模型，请在 检查配置.json 的主bot模型里填写")
        elif allowed_models is not None and not set(history.models).issubset(allowed_models):
            reasons.append(f"期望 {' 或 '.join(allowed_models)}，发现其他模型")
        if reasons:
            if history.models:
                reasons.append("观察到 " + describe_model_history(history))
            problems.append(f"{name}：" + "；".join(reasons))
        elif allowed_models is None:
            reports.append(f"{name}（仅报告） {'、'.join(sorted(history.models))}")
        else:
            passed.append(f"{name} {'、'.join(sorted(history.models))}")
    if problems:
        return False, "；".join(problems + reports)
    passed.extend(reports)
    if not passed:
        return False, "没查到：没有 Claude 或 Codex bot"
    return True, f"{len(passed)} 个 bot：" + "、".join(passed)


LEGACY_DISPATCH_PATH = re.compile(
    r"(?<![\w.-])\.(?:claude|agents)[/\\]+skills[/\\]+dispatch(?:-retro|-feedback)?(?![\w.-])",
    re.IGNORECASE,
)


def check_legacy_automations(timeout: float) -> tuple[bool, str]:
    # Orca 1.4.282 的列表一次返回全部自动化，没有分页参数。
    output = run_command([orca_command(), "automations", "list", "--json", "--environment", "local"], timeout)
    matches: list[str] = []
    try:
        data = json.loads(output)
        rows = data["result"]["automations"]
        if data.get("ok") is not True or not isinstance(rows, list):
            raise ValueError
        for row in rows:
            name, automation_id = row["name"], row["id"]
            prompt, precheck = row["prompt"], row.get("precheck")
            command = precheck["command"] if precheck is not None else ""
            if not all(isinstance(value, str) for value in (name, automation_id, prompt, command)):
                raise ValueError
            if not name.strip() or not automation_id.strip():
                raise ValueError
            if LEGACY_DISPATCH_PATH.search(prompt) or LEGACY_DISPATCH_PATH.search(command):
                matches.append(f"{name}（{automation_id}）")
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("无法解析 Orca 自动化列表 JSON") from exc
    if matches:
        return False, "以下自动化引用了旧路径，请改成 bot 目录下的路径：" + "、".join(matches)
    return True, "自动化未引用全局派活技能路径"


def check_legacy_skills() -> tuple[bool, str]:
    home = Path.home()
    copies = [
        f"~/{path.relative_to(home).as_posix()}"
        for host in (".claude", ".agents")
        for path in sorted((home / host / "skills").glob("dispatch*"))
        if path.is_dir() or path.is_symlink()
    ]
    if copies:
        return False, "发现旧技能副本：" + "、".join(copies) + "；跑 安装.py --清理旧技能"
    return True, "没有全局派活技能旧副本"


def required_check(command: str, name: str, check: Callable[[], tuple[bool, str]]) -> Callable[[], tuple[bool, str]]:
    """必装工具缺失时直接报告异常。"""
    return lambda: check() if shutil.which(command) is not None else (False, f"v4 需要 {name}，没装")


def optional_check(command: str, check):
    """缺少可选工具时跳过；工具已装但运行失败仍交原有异常处理。"""
    return lambda: check() if shutil.which(command) is not None else (True, f"跳过（没装 {command}）")


def main(argv: list[str] | None = None) -> int:
    argparse.ArgumentParser(description="派活前只读体检，不调用模型").parse_args(argv)
    try:
        if (CONFIG_ROOT / "检查配置.json").exists():
            config = load_config(CONFIG_ROOT / "检查配置.json")
        else:
            print("没有 检查配置.json，用默认值")
            config = {}
    except (OSError, ValueError) as exc:
        print(f"✗ 本机配置：{exc}")
        print("汇总：配置错误，体检未执行")
        return 2
    timeout = config.get("检查超时秒", 30)
    orca = orca_command()
    checks = [
        ("派活配置", check_dispatch_config),
        ("magpie", required_check("magpie", "magpie", lambda: check_magpie(timeout))),
        ("组合一致", required_check("magpie", "magpie", lambda: check_combination(timeout))),
        ("Orca", required_check(orca, "Orca", lambda: check_orca(timeout))),
        ("Codex 速度档", check_codex_speed_tier),
        ("bot 技能", check_bot_skills),
        ("主 bot 模型", lambda: check_main_bot_models(config)),
        ("旧路径引用", required_check(orca, "Orca", lambda: check_legacy_automations(timeout))),
        ("旧技能副本", check_legacy_skills),
    ]
    for environment in config.get("远程环境", []):
        checks.append((f"远程 {environment}", optional_check(orca, lambda name=environment: check_remote(name, timeout))))
    if not config.get("远程环境"):
        checks.append(("远程服务器", lambda: (True, "未配置远程环境")))
    checks.append(("在跑 worker", optional_check(orca, lambda: check_workers(cast(dict[str, object], config), timeout))))
    checks.append(("MCP", optional_check("claude", lambda: check_mcp(timeout))))
    for rule in config.get("扩展检查", []):
        check = lambda item=rule: check_extension(item, timeout)
        command = Path(rule["命令"][0]).stem
        checks.append((rule["名称"], optional_check(command, check) if command in ("magpie", "orca", "claude") else check))
    if not config.get("扩展检查"):
        checks.append(("本机扩展", lambda: (True, "未配置扩展检查")))
    passed = 0
    errors = 0
    for name, check in checks:
        try:
            healthy, message = check()
        except (CommandFailure, TimeoutError) as exc:
            healthy, message = False, str(exc)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            healthy = False
            message = str(exc) if isinstance(exc, ValueError) else "无法读取检查结果或本机状态"
            errors += 1
        passed += bool(healthy)
        print(f"{'✓' if healthy else '✗'} {name}：{' '.join(message.splitlines())}")
    print(f"汇总：{passed}/{len(checks)} 项正常，{len(checks) - passed} 项异常" + (f"（其中 {errors} 项检查出错）" if errors else ""))
    return 2 if errors else (0 if passed == len(checks) else 1)


if __name__ == "__main__":
    sys.exit(run_cli(lambda: main()))
