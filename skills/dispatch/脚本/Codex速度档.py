"""只读检查 Orca 和 Codex 的速度档，不调用模型。"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import tomllib
from contextlib import closing
from itertools import islice
from pathlib import Path
from typing import cast


SNAPSHOT_ATTEMPTS = 3
DISPATCH_HEADER = (
    "You are working inside Orca, a multi-agent IDE. You are a dispatched worker."
)
DISPATCH_MARKER = re.compile(r"--task-id\s+(task_[\w-]+)\s+--dispatch-id\s+(ctx_[\w-]+)(?=\s|$)")
NO_ORCA_STATE = "没找到 Orca 的状态库，跳过"
NO_CODEX_CONFIG = "Codex 自己的配置没找到，没查"


def _codex_home() -> Path:
    home = os.environ.get("CODEX_HOME")
    return Path(home) if home else Path.home() / ".codex"


def _orca_databases() -> list[Path]:
    if sys.platform == "win32":
        app_data = os.environ.get("APPDATA")
        if not app_data:
            return []
        root = Path(app_data)
    elif sys.platform == "darwin":
        root = Path.home() / "Library" / "Application Support"
    else:
        config_home = os.environ.get("XDG_CONFIG_HOME")
        root = Path(config_home) if config_home else Path.home() / ".config"
    profiles = root / "orca" / "profiles"
    try:
        return sorted(profile / "profile-state.db" for profile in profiles.iterdir())
    except FileNotFoundError:
        return []


def _file_signature(path: Path) -> tuple[int, ...] | None:
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _read_orca_settings(database: Path) -> object:
    # 检查点会把 WAL 写回主库。只在三份源文件复制前后均一致时读取副本。
    sources = tuple(database.with_name(database.name + suffix) for suffix in ("", "-wal", "-shm"))
    for _ in range(SNAPSHOT_ATTEMPTS):
        with tempfile.TemporaryDirectory() as directory:
            before = tuple(_file_signature(path) for path in sources)
            if before[0] is None:
                continue
            try:
                for source, signature in zip(sources, before):
                    if signature is not None:
                        shutil.copyfile(source, Path(directory) / source.name)
            except FileNotFoundError:
                continue
            if before != tuple(_file_signature(path) for path in sources):
                continue
            copy = Path(directory) / database.name
            with closing(sqlite3.connect(f"{copy.as_uri()}?mode=ro", uri=True)) as connection:
                row = connection.execute("SELECT payload FROM profile_state_documents WHERE domain = ?", ("settings",)).fetchone()
            if row is None:
                raise ValueError("读不懂 Orca 设置：状态库缺少 settings 行")
            payload: object = row[0]
            if not isinstance(payload, (str, bytes)):
                raise ValueError("读不懂 Orca 设置：settings 行须含 JSON 文本")
            return json.loads(payload)
    raise OSError(f"复制 Orca 状态库时文件有变动，重试 {SNAPSHOT_ATTEMPTS} 次仍取不到一致快照")


def _object(value: object) -> dict[str, object]:
    return cast(dict[str, object], value) if isinstance(value, dict) else {}


def _settings_object(value: object, name: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError(f"读不懂 Orca 设置：{name} 须为 JSON 对象")
    return _object(value)


def _settings_text(settings: dict[str, object], key: str, default: str) -> str:
    value = settings.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"读不懂 Orca 设置：{key} 须为字符串")
    return value


def _orca_speed_tier(settings: object) -> tuple[bool, str, str]:
    document = _settings_object(settings, "settings")
    native = _settings_object(document.get("nativeChatSessionOptions", {}), "nativeChatSessionOptions")
    remembered = _settings_object(native.get("codex", {}), "nativeChatSessionOptions.codex")
    remembered_model = _settings_text(remembered, "model", "")
    values = _settings_object(remembered.get("valuesByModel", {}), "valuesByModel")
    remembered_options = _settings_object(values.get(remembered_model, {}), "记住的模型选项")
    remembered_tier = _settings_text(remembered_options, "serviceTier", "default")

    launch_choices = _settings_object(document.get("agentLaunchChoices", {}), "agentLaunchChoices")
    choice = _settings_object(launch_choices.get("codex", {}), "agentLaunchChoices.codex")
    launch_model = _settings_text(choice, "model", "")
    model = launch_model or remembered_model
    launch_options = _settings_object(choice.get("options", {}), "新对话默认模型选项")
    changed_model = model != remembered_model
    tier = _settings_text(launch_options, "serviceTier", "default" if changed_model else remembered_tier)
    note = f"；设置里另给 Codex 选了新对话默认模型 {launch_model}" if launch_model else ""

    if tier != "default":
        source = "Orca 给 Codex 记住的默认速度档" if not changed_model and tier == remembered_tier else "Orca 给新派 Codex 类型的 worker 配置的速度档"
        return False, (f"{source}是 {tier}（模型 {model or '未设置'}）："
                       "派 Codex 类型的 worker 会原样带上它，按加速价扣额度。先别派，请负责人在 Orca 里改回标准"), note
    if remembered_tier != "default":
        reason = (f"设置里给 Codex 选了新对话默认模型 {launch_model}，新派的 worker 不带记住的速度档"
                  if changed_model else "新对话默认选项覆盖了记住的速度档")
        restored_model = (f"如果在 Orca 设置里把新对话默认模型改回 {remembered_model}，"
                          f"新派的 worker 也会带上 {remembered_tier}。") if changed_model else ""
        return False, (f"Orca 给 Codex 记住的默认速度档是 {remembered_tier}（模型 {remembered_model}）。"
                       f"{reason}，新派的 worker 不受影响。续接旧会话时会带上 {remembered_tier}。"
                       f"{restored_model}先别派，请负责人在 Orca 里改回标准"), ""
    if not remembered_model:
        return True, "Orca 里没有给 Codex 记住默认模型，按标准算", note
    return True, f"Orca 给 Codex 记住的默认速度档是标准（模型 {remembered_model}）", note


def _check_codex_config() -> tuple[int, str]:
    try:
        path = _codex_home() / "config.toml"
        config = tomllib.loads(path.read_text(encoding="utf-8-sig"))
        tier: object = config.get("service_tier", "default")
        if not isinstance(tier, str):
            raise ValueError("service_tier 须为字符串")
        if tier not in ("", "default"):
            return 1, (f"Codex 自己的配置里速度档是 {tier}（{path} 的 service_tier）："
                       "Orca 没带速度档的会话会用它。请负责人改回 default")
    except FileNotFoundError:
        return 0, NO_CODEX_CONFIG
    except (OSError, ValueError, RuntimeError) as exc:
        return 2, f"读不了 Codex 自己的配置，没查到（{exc}）：派 Codex 类型的 worker 之前请先确认速度档"
    return 0, "Codex 自己的配置也是标准"


def _default_speed_tier(state_db: Path | None = None) -> tuple[int, str]:
    results: list[tuple[bool, str, str]] = []
    read_errors: list[str] = []
    override = os.environ.get("DISPATCH_ORCA_STATE_DB")
    if state_db is None and override:
        state_db = Path(override)
    try:
        databases = [state_db] if state_db is not None else _orca_databases()
    except (OSError, ValueError, RuntimeError) as exc:
        read_errors.append(str(exc))
        databases = []
    for database in databases:
        try:
            try:
                database.stat()
            except (FileNotFoundError, NotADirectoryError):
                if state_db is not None:
                    raise FileNotFoundError(f"指定的状态库不存在：{database}") from None
                continue
            results.append(_orca_speed_tier(_read_orca_settings(database)))
        except json.JSONDecodeError as exc:
            read_errors.append(f"读不懂 Orca 设置：{exc}")
        except (OSError, sqlite3.Error, ValueError, TypeError, RuntimeError) as exc:
            read_errors.append(str(exc))

    codex_code, codex_message = _check_codex_config()
    orca_problems = [message + note for healthy, message, note in results if not healthy]
    orca_problems.extend(f"读不了 Orca 的状态库，没查到（{reason}）：派 Codex 类型的 worker 之前请先确认速度档" for reason in read_errors)
    if orca_problems:
        if codex_code:
            orca_problems.append(codex_message)
        return max(2 if read_errors else 1, codex_code), "\n".join(orca_problems)

    messages = [message for _, message, _ in results]
    if not messages and codex_message == NO_CODEX_CONFIG:
        return 0, NO_ORCA_STATE
    messages = (messages or [NO_ORCA_STATE]) + [codex_message]
    return codex_code, "；".join(messages) + "".join(note for _, _, note in results)


def check_codex_speed_tier() -> tuple[bool, str]:
    """返回体检结论和单行说明。"""
    code, message = _default_speed_tier()
    return code == 0, "；".join(message.splitlines())


def _session_dispatch_id(line: str) -> str | None:
    if DISPATCH_HEADER not in line:
        return None
    try:
        record = _object(json.loads(line))
    except (ValueError, RecursionError):
        return None
    payload = _object(record.get("payload"))
    if record.get("type") != "response_item" or payload.get("type") != "message" or payload.get("role") != "user":
        return None
    content = payload.get("content")
    if not isinstance(content, list) or not content:
        return None
    first = _object(content[0])
    text = first.get("text")
    if first.get("type") != "input_text" or not isinstance(text, str) or not text.startswith(DISPATCH_HEADER + "\n"):
        return None
    header, separator, commands = text.partition("\n=== CLI COMMANDS ===\n")
    if not separator:
        return None
    task = re.search(r"(?m)^Your task ID is: (task_[\w-]+)$", header)
    if task is None:
        return None
    commands = commands.split("\n=== TASK ===", 1)[0]
    for marker in DISPATCH_MARKER.finditer(commands):
        if marker[1] == task[1]:
            return marker[2]
    return None


def _find_session(dispatch_id: str) -> Path | None:
    sessions = _codex_home() / "sessions"
    candidates: list[tuple[float, Path]] = []
    for path in sessions.rglob("rollout-*.jsonl"):
        try:
            candidates.append((path.stat().st_mtime, path))
        except OSError:
            continue
    # 只认开头用户消息里的 Orca 派活说明，避免把后续引用的编号认成自己的。
    for _, path in sorted(candidates, reverse=True):
        try:
            with path.open(encoding="utf-8", errors="replace") as session:
                for line in islice(session, 30):
                    owner = _session_dispatch_id(line)
                    if owner is not None:
                        if owner == dispatch_id:
                            return path
                        break
        except OSError:
            continue
    return None


def _dispatch_speed_tier(dispatch_id: str) -> tuple[int, str]:
    path = _find_session(dispatch_id)
    if path is None:
        return 2, f"没找到派活 {dispatch_id} 的会话记录"
    models: list[str] = []
    tiers: list[str] = []
    try:
        with path.open(encoding="utf-8", errors="replace") as session:
            for line in session:
                try:
                    record = _object(json.loads(line))
                except (ValueError, RecursionError):
                    continue
                payload = _object(record.get("payload"))
                if record.get("type") != "event_msg" or payload.get("type") != "thread_settings_applied":
                    continue
                settings = _object(payload.get("thread_settings"))
                if not settings:
                    continue
                model = settings.get("model")
                if isinstance(model, str) and model:
                    models.append(model)
                tier = settings.get("service_tier", "default")
                if tier is None:
                    tier = "default"
                if isinstance(tier, str):
                    tiers.append(tier)
    except OSError:
        return 2, f"派活 {dispatch_id} 的会话记录里没有速度档信息"
    if not tiers:
        return 2, f"派活 {dispatch_id} 的会话记录里没有速度档信息"
    model_text = " → ".join(dict.fromkeys(models)) or "未知"
    prefix = f"派活 {dispatch_id} 的会话：模型 {model_text}，速度档"
    if all(tier == "default" for tier in tiers):
        return 0, prefix + "标准"
    return 1, prefix + " " + " → ".join(dict.fromkeys(tiers))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="只读检查 Codex 速度档", allow_abbrev=False)
    query = parser.add_mutually_exclusive_group()
    query.add_argument("--dispatch", help="按派活编号查会话实际使用的速度档")
    query.add_argument("--state-db", type=Path, help="指定要检查的 Orca 状态库路径")
    args = parser.parse_args(argv)
    if args.dispatch is not None:
        code, message = _dispatch_speed_tier(args.dispatch)
    else:
        code, message = _default_speed_tier(args.state_db)
    print(message)
    return code


if __name__ == "__main__":
    sys.dont_write_bytecode = True
    from 组合解析 import run_cli

    sys.exit(run_cli(main))
