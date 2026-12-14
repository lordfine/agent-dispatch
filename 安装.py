#!/usr/bin/env python3
"""给 Orca bot 安装或升级 agent-dispatch v4。

首次安装用 安装.py 初始化。用 --bot <名字或目录名> 指定目标（可重复），
或用 --全部bot 升级装过的 bot。
技能装进各 bot 的 skills/，从其下一次新聊天起生效。默认预览 SOUL 片段，
加 --写SOUL 才追加或更新。加 --清理旧技能 可将旧全局技能移入备份目录。

--宿主 claude-code|codex|both 选择角色文件的全局宿主，默认自动检测。
--codex 等同 --宿主 both。--覆盖agent 先备份再覆盖角色，--演练 只打印。
备份统一放到 ~/.dispatch/备份/<时间>-安装前/。
"""
from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime
from difflib import unified_diff
import filecmp
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from pathlib import Path

仓库 = Path(__file__).resolve().parent
技能列表 = ["dispatch", "dispatch-retro", "dispatch-feedback"]
忽略 = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", "本机", "当前组合.txt", "安装信息.json")
开始标记 = re.compile(r"<!-- dispatch:begin (\S+) -->")
结束标记 = "<!-- dispatch:end -->"
标记行 = re.compile(r"^<!-- dispatch:(?:begin|end)\b[^\r\n]*", re.M)


工具下载页 = {
    "orca": "https://github.com/stablyai/orca/releases/latest",
    "magpie": "https://github.com/yetone/magpie-releases/releases/latest",
    "git": "https://git-scm.com/downloads",
    "gh": "https://github.com/cli/cli/releases/latest",
    "claude": "https://code.claude.com/docs/en/setup",
    "codex": "https://developers.openai.com/codex/cli",
    "brew": "https://brew.sh/",
}

安装命令 = {
    "Windows": {
        "claude": [("powershell", "-ExecutionPolicy", "ByPass", "-c", "irm https://claude.ai/install.ps1 | iex")],
        "codex": [("powershell", "-ExecutionPolicy", "ByPass", "-c", "irm https://chatgpt.com/codex/install.ps1 | iex")],
        "git": [("winget", "install", "--id", "Git.Git", "-e", "--source", "winget")],
        "gh": [("winget", "install", "--id", "GitHub.cli", "-e", "--source", "winget")],
        "magpie": [("scoop", "bucket", "add", "magpie", "https://github.com/yetone/magpie-releases"),
                   ("scoop", "install", "magpie/magpie")],
    },
    "Darwin": {
        "brew": [("/bin/bash", "-c", '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')],
        "claude": [("/bin/bash", "-o", "pipefail", "-c", "curl -fsSL https://claude.ai/install.sh | bash")],
        "codex": [("brew", "install", "--cask", "codex")],
        "git": [("brew", "install", "git")],
        "gh": [("brew", "install", "gh")],
        "magpie": [("brew", "tap", "yetone/magpie-releases", "https://github.com/yetone/magpie-releases"),
                   ("brew", "install", "magpie")],
        "orca": [("brew", "install", "--cask", "stablyai/orca/orca")],
    },
}
必需工具 = ("orca", "magpie", "git", "gh", "claude", "codex")
Homebrew目录 = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))


def 当前平台() -> str:
    return {"win32": "Windows", "darwin": "Darwin"}.get(sys.platform, sys.platform)


def 查找命令(名: str, 环境: dict[str, str] | None = None) -> str | None:
    if 环境 is None:
        环境 = os.environ.copy()
    程序 = Path(名)
    Windows = 当前平台() == "Windows"
    扩展名 = 环境.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").lower().split(";") if Windows else []
    if 程序.is_absolute():
        候选 = [程序]
    elif 程序.name == 名:
        文件名们 = [名 + 项 for 项 in 扩展名 if 项] if Windows and not 程序.suffix else [名]
        目录们 = (Path(项.strip('"')) for 项 in 环境.get("PATH", "").split(os.pathsep) if 项)
        候选 = [目录 / 文件名 for 目录 in 目录们 if 目录.is_absolute() for 文件名 in 文件名们]
    else:
        return None
    for 路径 in 候选:
        if Windows and 路径.suffix.lower() not in 扩展名:
            continue
        if 路径.is_file() and os.access(路径, os.X_OK):
            return str(路径)
    return None


def 执行命令(
    命令: tuple[str, ...], *, env: dict[str, str] | None = None, cwd: Path | None = None,
    stdout: int | None = None, stderr: int | None = None, timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    路径 = 查找命令(命令[0], env)
    if 路径 is None:
        raise FileNotFoundError(f"找不到可执行文件 {命令[0]}")
    sys.stdout.flush()
    return subprocess.run((路径, *命令[1:]), env=env, cwd=cwd, stdout=stdout, stderr=stderr,
                          timeout=timeout, encoding="utf-8", errors="replace")


def 刷新PATH(环境: dict[str, str], 家目录: Path, 系统: str, *, 安装后: bool = False):
    路径 = 环境.get("PATH", "").split(os.pathsep)
    补充 = [家目录 / ".local" / "bin"]
    if 系统 == "Darwin":
        补充.extend(Homebrew目录)
    if 安装后 and 系统 == "Windows" and sys.platform == "win32":
        import winreg

        # WinGet 等安装程序可更新注册表，但当前进程收不到新的 PATH。
        for 根, 键名 in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                          (winreg.HKEY_CURRENT_USER, "Environment")):
            try:
                with winreg.OpenKey(根, 键名) as 键:
                    值, _ = winreg.QueryValueEx(键, "Path")
                if isinstance(值, str):
                    路径.extend(os.path.expandvars(值).split(os.pathsep))
            except OSError:
                pass
    路径.extend(str(目录) for 目录 in 补充 if 目录.is_dir())
    环境["PATH"] = os.pathsep.join(dict.fromkeys(项 for 项 in 路径 if Path(项.strip('"')).is_absolute()))


def 检测工具(名: str, 环境: dict[str, str]) -> bool:
    路径 = 查找命令(名, 环境)
    if 路径 is None:
        return False
    try:
        return 执行命令((路径, "--version"), env=环境, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def 列出检测(有: dict[str, bool], 标题: str):
    print(标题 + "：" + "、".join(f"{名}{'✓' if 在 else '✗'}" for 名, 在 in 有.items())
          + f"、Python {'.'.join(map(str, sys.version_info[:3]))}✓（Claude Code / Codex 至少一个）")


def 读选择(提示: str) -> str:
    try:
        return input(提示).strip()
    except EOFError:
        print("\n输入已结束，按默认选项处理。")
        return ""


def 显示命令(命令: tuple[str, ...], 系统: str) -> str:
    if 系统 == "Windows":
        return subprocess.list2cmdline(命令)
    return shlex.join(命令)


def 规划工具(参数: argparse.Namespace, 系统: str, 有: dict[str, bool], 环境: dict[str, str], 交互: bool):
    # Scoop 添加 magpie bucket 时会用到 Git。
    缺少 = [名 for 名 in ("git", "magpie", "gh", "orca") if not 有[名]]
    if 参数.codex or 参数.宿主 == "both":
        缺少.extend(名 for 名 in ("claude", "codex") if not 有[名])
    elif 参数.宿主:
        名 = "claude" if 参数.宿主 == "claude-code" else "codex"
        if not 有[名]:
            缺少.append(名)
    elif not (有["claude"] or 有["codex"]):
        选择 = 读选择("安装哪个宿主？1. Claude Code（默认）  2. Codex：") if 交互 and not 参数.yes else ""
        缺少.append("codex" if 选择.lower() in ("2", "codex") else "claude")

    平台命令 = 安装命令.get(系统, {})
    计划: dict[str, list[tuple[str, ...]]] = {}
    if 系统 == "Windows":
        有winget = {"git", "gh"}.intersection(缺少) and 查找命令("winget", 环境)
        有scoop = "magpie" in 缺少 and 查找命令("scoop", 环境)
        可装 = {"claude", "codex"}
        if 有winget:
            可装.update(("git", "gh"))
        if 有scoop:
            可装.add("magpie")
    elif 系统 == "Darwin":
        可装 = {"claude"}
        需brew = any(平台命令[名][0][0] == "brew" for 名 in 缺少)
        if 需brew:
            有brew = 查找命令("brew", 环境)
            if not 有brew:
                print("缺少 Homebrew，官方安装命令：" + 显示命令(平台命令["brew"][0], 系统))
                同意 = 参数.yes or not 交互 or 读选择("安装 Homebrew？[y/N] ").lower() in ("y", "yes")
                if 同意:
                    计划["brew"] = 平台命令["brew"]
            if 有brew or "brew" in 计划:
                可装.update(平台命令)
    else:
        可装 = set()

    for 名 in 缺少:
        if 名 in 可装:
            计划[名] = 平台命令[名]
    print("缺少必装工具：" + ("、".join(缺少) if 缺少 else "无"))
    if 计划:
        print("将运行的官方安装命令：")
        for 命令们 in 计划.values():
            for 命令 in 命令们:
                print(f"  {显示命令(命令, 系统)}")
    手动 = [名 for 名 in 缺少 if 名 not in 计划]
    if 手动:
        print("需手动安装：")
        for 名 in 手动:
            print(f"  {名}：{工具下载页[名]}")
        if "orca" in 手动:
            print("  Orca 安装后，在 Settings → General → Orca CLI 注册命令行。")
        if 系统 not in 安装命令 and not (有["claude"] or 有["codex"]) and len({"claude", "codex"}.intersection(手动)) == 1:
            备选 = "codex" if "claude" in 手动 else "claude"
            print(f"  也可以用 {备选}：{工具下载页[备选]}")
    print("可选工具（手动安装）：WSL 开发机、远程执行机、MCP 服务、mattpocock/skills。")
    return 计划


def 按计划安装工具(计划: dict[str, list[tuple[str, ...]]], 环境: dict[str, str], 家目录: Path, 系统: str) -> dict[str, str]:
    失败: dict[str, str] = {}
    依赖 = {命令们[0][0] for 命令们 in 计划.values()} & {"brew", "winget", "scoop"}
    可用 = {名: 检测工具(名, 环境) for 名 in sorted(依赖 - 计划.keys())}
    for 名, 命令们 in 计划.items():
        依赖名 = 命令们[0][0]
        if 依赖名 in 依赖 and not 可用.get(依赖名):
            失败[名] = f"{依赖名} --version 不可用"
            continue
        for 命令 in 命令们:
            print(f"执行 {显示命令(命令, 系统)}")
            try:
                结果 = 执行命令(命令, env=环境)
                if 结果.returncode != 0:
                    失败[名] = f"安装命令退出码 {结果.returncode}"
                    break
            except (OSError, subprocess.SubprocessError) as 错误:
                失败[名] = str(错误)
                break
        if 名 in ("brew", "git") and 名 not in 失败:
            刷新PATH(环境, 家目录, 系统, 安装后=True)
            if 名 == "brew":
                可用[名] = 检测工具(名, 环境)
                if not 可用[名]:
                    失败[名] = "安装后 brew --version 仍不可用"
    刷新PATH(环境, 家目录, 系统, 安装后=True)
    return 失败


def Codex家目录(家目录: Path, 指定家目录: bool = False) -> Path:
    return Path(os.environ["CODEX_HOME"]).expanduser() if not 指定家目录 and os.environ.get("CODEX_HOME") else 家目录 / ".codex"


def 选择宿主(参数: argparse.Namespace, 有: dict[str, bool], 家目录: Path, Codex家: Path) -> str | None:
    if 参数.codex:
        print("--codex 已改为 --宿主 both")
        return "both"
    if 参数.宿主:
        return 参数.宿主
    有Claude = 有["claude"] or (家目录 / ".claude").exists()
    有Codex = 有["codex"] or Codex家.exists()
    if 有Claude and 有Codex:
        return "both"
    if 有Claude:
        return "claude-code"
    return "codex" if 有Codex else None


def 生成角色toml(文本: str) -> str:
    """读取简单 frontmatter，去掉正文首部空行，其余正文逐字保留并转义。"""
    行 = 文本.splitlines(keepends=True)
    if not 行 or 行[0].strip() != "---":
        raise ValueError("角色文件缺少 frontmatter")
    结束 = next((i for i in range(1, len(行)) if 行[i].strip() == "---"), None)
    if 结束 is None:
        raise ValueError("角色文件 frontmatter 没有结束标记")
    元数据: dict[str, str] = {}
    for 项 in 行[1:结束]:
        if ":" in 项:
            键, 值 = 项.split(":", 1)
            元数据[键.strip()] = 值.strip()
    禁用 = {项.strip() for 项 in 元数据.get("disallowedTools", "").split(",")}
    if {"Edit", "Write"} <= 禁用:
        前言 = "本角色只读：不修改、新建或删除任何文件，不改任何配置，不 commit、不 push；结论直接写在回复里交回。主会话会在派你前后各看一次 git status，出现新改动会当作违规上报。"
    else:
        前言 = "只写任务明确指定的输出路径，不改别的文件和配置，不 commit、不 push。"
    if any(项.startswith("mcp__") for 项 in 禁用):
        前言 += "不调用会写入外部系统的工具（上传或更新文档、生成图片、往远程机器上传文件）。"
    开始 = 结束 + 1
    while 开始 < len(行) and not 行[开始].strip():
        开始 += 1
    正文 = "".join(行[开始:])
    数据 = {"name": 元数据["name"], "description": 元数据["description"], "developer_instructions": 前言 + "\n\n" + 正文}
    return "".join(f"{键} = {json.dumps(值, ensure_ascii=False)}\n" for 键, 值 in 数据.items())


def 仓库提交(环境: dict[str, str] | None = None) -> str | None:
    try:
        结果 = 执行命令(("git", "rev-parse", "HEAD"), env=环境, cwd=仓库,
                      stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return (结果.stdout.strip() or None) if 结果.returncode == 0 else None


def 找SOUL片段(内容: str) -> tuple[int, int, str] | None:
    # UTF-8 BOM 属于原文件，替换范围从真正的开始标记算起。
    偏移 = int(内容.startswith(chr(0xFEFF)))
    标记 = list(标记行.finditer(内容[偏移:]))
    if not 标记:
        return None
    if len(标记) == 2 and 标记[1][0] == 结束标记:
        开始 = 开始标记.fullmatch(标记[0][0])
        if 开始:
            return 标记[0].start() + 偏移, 标记[1].end() + 偏移, 开始[1]
    raise ValueError("派活片段标记残缺、重复或顺序错误")


def 追加Markdown(原文: str, 片段: str) -> str:
    间隔 = ""
    if 原文.removeprefix(chr(0xFEFF)):
        if not 原文.endswith("\n"):
            间隔 = "\n\n"
        elif not re.search(r"(?:^|\n)[ \t]*\r?\n\Z", 原文):
            间隔 = "\n"
    return 原文 + 间隔 + 片段 + "\n"


def 检查Markdown目标(路径: Path):
    if 路径.is_symlink():
        raise ValueError("目标是符号链接，已跳过")


def 替换Markdown(路径: Path, 内容: str):
    路径.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".dispatch-安装-", dir=路径.parent) as 临时:
        暂存 = Path(临时) / 路径.name
        暂存.write_text(内容, encoding="utf-8", newline="\n")
        检查Markdown目标(路径)
        if 路径.exists():
            shutil.copymode(路径, 暂存)
        暂存.replace(路径)


class 安装器:
    def __init__(self, 家目录: Path, 演练: bool):
        self.家目录 = 家目录
        self.演练 = 演练
        self.备份时间 = time.strftime("%Y%m%d-%H%M%S")
        self.备份根: Path | None = None
        self.记录: list[str] = []

    def 分配备份根(self) -> Path:
        父目录 = self.家目录 / ".dispatch" / "备份"
        if not self.演练:
            父目录.mkdir(parents=True, exist_ok=True)
        序号 = 0
        while True:
            后缀 = f"-{序号}" if 序号 else ""
            目录 = 父目录 / f"{self.备份时间}{后缀}-安装前"
            if self.演练:
                if not (目录.exists() or 目录.is_symlink()):
                    return 目录
            else:
                try:
                    目录.mkdir()
                except FileExistsError:
                    pass
                else:
                    return 目录
            序号 += 1

    def 做(self, 说明: str, 动作=None):
        self.记录.append(说明)
        print(("  [演练] " if self.演练 else "  ") + 说明)
        if not self.演练 and 动作:
            动作()

    def 备份(self, 原: Path, 相对: str, *, 移动链接: bool = False, 复制: bool = False) -> Path:
        if self.备份根 is None:
            self.备份根 = self.分配备份根()
        目标 = self.备份根 / 相对

        def 动作():
            目标.parent.mkdir(parents=True, exist_ok=True)
            if 复制:
                shutil.copy2(原, 目标, follow_symlinks=原.exists())
            elif 原.is_symlink() and not 移动链接:
                目标.with_name(目标.name + ".链接.txt").write_text(str(原.readlink()), encoding="utf-8", newline="\n")
                原.unlink()
            else:
                shutil.move(str(原), str(目标))
        self.做(f"备份 {原} → {目标}", 动作)
        return 目标

    def 装bot技能(self, bot目录: Path, 安装信息: str):
        目标根 = bot目录 / "skills"
        标签 = f"bots/{bot目录.name}/skills"
        信息路径 = "dispatch/安装信息.json"

        def 替换技能(暂存: Path | None):
            旧技能: dict[Path, Path] = {}
            已替换: set[Path] = set()
            try:
                for 名 in 技能列表:
                    目标 = 目标根 / 名
                    if 目标.exists() or 目标.is_symlink():
                        旧技能[目标] = self.备份(目标, f"{标签}/{名}", 移动链接=True)
                    self.做(f"安装 {标签}/{名}")
                    if 暂存 is not None:
                        (暂存 / 名).rename(目标)
                        已替换.add(目标)
                self.做(f"写入 {标签}/{信息路径}")
                if 暂存 is not None:
                    (暂存 / "安装信息.json").replace(目标根 / 信息路径)
            except OSError as 错误:
                if 暂存 is not None:
                    for 名 in reversed(技能列表):
                        目标 = 目标根 / 名
                        try:
                            if 目标 in 已替换:
                                目标.rename(暂存 / 名)
                            if 目标 in 旧技能:
                                if 目标.exists() or 目标.is_symlink():
                                    raise FileExistsError(f"{目标} 已被占用")
                                shutil.move(str(旧技能[目标]), str(目标))
                        except OSError as 恢复错误:
                            错误.add_note(f"恢复 {目标} 失败：{恢复错误}；备份目录：{self.备份根}")
                raise

        if self.演练:
            替换技能(None)
            return
        目标根.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix=".dispatch-安装-", dir=目标根) as 临时:
            暂存 = Path(临时)
            for 名 in 技能列表:
                shutil.copytree(仓库 / "skills" / 名, 暂存 / 名, ignore=忽略)
            # 安装信息单独暂存，全部技能就位后才写入生效目录。
            (暂存 / "安装信息.json").write_text(安装信息, encoding="utf-8", newline="\n")
            替换技能(暂存)

    def 处理SOUL(self, bot目录: Path, 片段: str, 写入: bool):
        相对路径 = f"bots/{bot目录.name}/SOUL.md"
        路径 = bot目录 / "SOUL.md"
        检查Markdown目标(路径)
        try:
            # 禁用换行转换，保留标记外每个字节，包括原有 CRLF。
            with 路径.open(encoding="utf-8", newline="") as 文件:
                原文 = 文件.read()
        except FileNotFoundError:
            原文 = ""
        范围 = 找SOUL片段(原文)

        if 范围 is None:
            print(f"  将追加到 {相对路径} 末尾的片段：\n{片段}")
            新文 = 追加Markdown(原文, 片段)
        else:
            起, 止, _ = 范围
            旧段 = 原文[起:止].replace("\r\n", "\n")
            if 旧段 == 片段:
                print("  SOUL 片段已是最新。")
                return
            差异 = unified_diff(
                旧段.split("\n"), 片段.split("\n"),
                fromfile=f"{相对路径}（当前）", tofile=f"{相对路径}（安装后）", lineterm="",
            )
            print("\n".join(差异))
            新文 = 原文[:起] + 片段 + 原文[止:]

        if not 写入:
            print("  加 --写SOUL 才会写入这段改动。")
            return

        检查Markdown目标(路径)
        if 路径.exists():
            self.备份(路径, 相对路径, 复制=True)

        self.做(f"写入 {相对路径}", lambda: 替换Markdown(路径, 新文))

    def 写全局片段(self, 来源: Path, 目标: Path, 备份名: str):
        文档 = 来源.read_text(encoding="utf-8")
        匹配 = re.search(r"(?ms)^```markdown[ \t]*\n(.*?)^```[ \t]*$", 文档)
        if not 匹配 or not 匹配[1].strip():
            raise ValueError(f"{来源} 缺少 Markdown 片段")
        片段 = 匹配[1].rstrip("\n")
        有标记 = 找SOUL片段(片段) is not None
        检查Markdown目标(目标)
        try:
            with 目标.open(encoding="utf-8", newline="") as 文件:
                原文 = 文件.read()
        except FileNotFoundError:
            def 新建():
                目标.parent.mkdir(parents=True, exist_ok=True)
                with 目标.open("x", encoding="utf-8", newline="\n") as 文件:
                    文件.write(片段 + "\n")

            self.做(f"写入 {目标}", 新建)
            return
        归一文本 = 原文.removeprefix(chr(0xFEFF)).replace("\r\n", "\n")
        已有 = 找SOUL片段(归一文本) is not None if 有标记 else f"\n{片段}\n" in f"\n{归一文本}\n"
        if 已有:
            print(f"  {目标} 已有这段规则，跳过。")
            return
        检查Markdown目标(目标)
        self.备份(目标, 备份名, 复制=True)
        self.做(f"写入 {目标}", lambda: 替换Markdown(目标, 追加Markdown(原文, 片段)))

    def 处理旧技能(self, 清理: bool, bot目录们: list[Path]):
        旧副本: list[tuple[Path, str]] = []
        for 标签 in (".claude/skills", ".agents/skills"):
            for 名 in 技能列表:
                目录 = self.家目录 / 标签 / 名
                if 目录.exists() or 目录.is_symlink():
                    旧副本.append((目录, f"{标签}/{名}"))
        if not 旧副本:
            return

        print("  发现旧全局技能。v4 起技能在 bot 目录里，旧副本会被 Claude Code / Codex 继续读到：")
        for 目录, _ in 旧副本:
            print(f"    {目录}")
        if not 清理:
            print("  加 --清理旧技能 可将旧副本移入备份目录。")
        新路径 = "、".join(str(目录 / "skills" / "dispatch") for 目录 in bot目录们)
        print("  自动化或脚本如果引用了旧路径（例如每小时落点检查的预检命令 "
              "`python ~/.claude/skills/dispatch/脚本/落点检查.py --precheck`），"
              f"请改用对应 bot 的 skills/dispatch（本次安装位置：{新路径}），否则清理后会跑不起来。")
        if 清理:
            for 目录, 相对 in 旧副本:
                self.备份(目录, 相对, 移动链接=True)

    def 装agent(self, 覆盖: bool):
        目标根 = self.家目录 / ".claude" / "agents"
        for 源 in sorted((仓库 / "agents").glob("*.md")):
            目标 = 目标根 / 源.name
            if 目标.exists() and filecmp.cmp(源, 目标, shallow=False):
                print(f"  agents/{源.name} 已是最新，跳过")
                continue
            if 目标.exists() and not 覆盖:
                print(f"  agents/{源.name} 已存在且内容不同，保留你的版本（要覆盖加 --覆盖agent，旧的会备份）")
                continue
            if 目标.exists() or 目标.is_symlink():
                self.备份(目标, f".claude/agents/{源.name}")
            self.做(f"安装 agents/{源.name}", lambda 源=源, 目标=目标: (目标根.mkdir(parents=True, exist_ok=True), shutil.copy2(源, 目标)))

    def 装Codex角色(self, 目标根: Path, 覆盖: bool):
        for 源 in sorted((仓库 / "agents").glob("*.md")):
            内容 = 生成角色toml(源.read_text(encoding="utf-8"))
            目标 = 目标根 / f"{源.stem}.toml"
            if 目标.exists() and 目标.read_text(encoding="utf-8") == 内容:
                print(f"  Codex agents/{目标.name} 已是最新，跳过")
                continue
            if 目标.exists() and not 覆盖:
                print(f"  Codex agents/{目标.name} 已存在且内容不同，保留你的版本（要覆盖加 --覆盖agent，旧的会备份）")
                continue
            if 目标.exists() or 目标.is_symlink():
                self.备份(目标, f".codex/agents/{目标.name}")
            self.做(f"安装 Codex agents/{目标.name}", lambda 目标=目标, 内容=内容: (目标根.mkdir(parents=True, exist_ok=True), 目标.write_text(内容, encoding="utf-8", newline="\n")))

    def 装默认配置(self) -> Path | None:
        新文件 = self.家目录 / ".dispatch" / "config.toml"
        旧目录 = self.家目录 / ".claude" / "派活配置"
        环境 = os.environ.get("DISPATCH_CONFIG_DIR")
        if 新文件.is_symlink():
            print(f"个人配置 {新文件} 是链接，未改动。")
            return None
        if 环境 or 新文件.exists() or 旧目录.is_dir():
            位置 = Path(环境).expanduser() if 环境 else (新文件 if 新文件.exists() else 旧目录)
            print(f"个人配置在 {位置}，保留现有配置。")
            return None
        模板 = 仓库 / "skills" / "dispatch" / "模板" / "个人配置-Codex默认.toml"
        if self.演练:
            self.做(f"写入默认个人配置 {新文件}")
            return 新文件
        内容 = 模板.read_bytes()
        新文件.parent.mkdir(parents=True, exist_ok=True)
        try:
            with 新文件.open("xb") as 文件:
                文件.write(内容)
        except FileExistsError:
            if 新文件.is_symlink():
                print(f"个人配置 {新文件} 是链接，未改动。")
            else:
                print(f"个人配置在 {新文件}，保留现有配置。")
            return None
        self.做(f"写入默认个人配置 {新文件}")
        return 新文件

    def 装配置骨架(self, 宿主: str | None):
        配置根 = self.家目录 / ".dispatch"
        配置根.mkdir(parents=True, exist_ok=True)
        if 宿主 in ("codex", "both"):
            self.装默认配置()
        组合 = 配置根 / "组合"
        try:
            组合.mkdir()
        except FileExistsError:
            pass
        else:
            self.做(f"创建 {组合}")
        检查配置 = {
            "检查超时秒": 30, "远程环境": [], "扩展检查": [],
            "落点检查": {"兜底最少请求数": 10, "兜底占比阈值": 0.3},
        }
        骨架 = {
            "复盘记录.md": "# 复盘记录\n",
            "检查配置.json": json.dumps(检查配置, ensure_ascii=False, indent=2) + "\n",
        }
        for 名, 内容 in 骨架.items():
            目标 = 配置根 / 名
            try:
                with 目标.open("x", encoding="utf-8", newline="\n") as 文件:
                    文件.write(内容)
            except FileExistsError:
                print(f"  保留已有配置 {目标}")
            else:
                self.做(f"写入 {目标}")


def 读取bot(bots目录: Path) -> dict[Path, tuple[str, str]]:
    已有: dict[Path, tuple[str, str]] = {}
    for 配置 in sorted(bots目录.glob("*/bot.json")):
        try:
            数据 = json.loads(配置.read_text(encoding="utf-8"))
            名字, agent = 数据["name"], 数据["agent"]
            if not isinstance(名字, str) or not isinstance(agent, str):
                raise ValueError("name 和 agent 应为字符串")
        except (OSError, ValueError, KeyError, TypeError) as 错误:
            print(f"跳过无法读取的 bot 配置 {配置}：{错误}")
            continue
        已有[配置.parent] = 名字, agent
    return 已有


def 选择bot(bots目录: Path, 指定: list[str], 全部: bool) -> dict[Path, str] | None:
    if not bots目录.is_dir():
        print(f"错误：v4 需要 Orca，未找到 {bots目录}。")
        return None
    已有 = 读取bot(bots目录)

    def 列出():
        print("已有 bot（名字 / agent / 目录）：")
        for 目录, (名字, agent) in 已有.items():
            print(f"  {名字} / {agent} / {目录.name}")
        if not 已有:
            print("  无")
        print("用法：--bot <名字或目录名>（可重复），或 --全部bot 升级装过的 bot。")

    if not 指定 and not 全部:
        列出()
        return None

    选中: dict[Path, str] = {}
    for 查询 in 指定:
        匹配 = [目录 for 目录, (名字, _) in 已有.items() if 名字 == 查询]
        if not 匹配:
            匹配 = [目录 for 目录 in 已有 if 目录.name == 查询]
        if len(匹配) != 1:
            print(f"错误：{查询} 对应多个 bot，请指定目录名。" if 匹配 else f"错误：找不到 bot {查询}。")
            列出()
            return None
        目录 = 匹配[0]
        选中[目录] = 已有[目录][0]

    if 全部:
        装过 = {目录: 名字 for 目录, (名字, _) in 已有.items() if bot装过(目录)}
        if not 装过:
            print("错误：没有已安装的 bot，请用 --bot 指定。")
            列出()
            return None
        选中.update(装过)
    return 选中


def bot装过(目录: Path) -> bool:
    if (目录 / "skills" / "dispatch").is_dir():
        return True
    SOUL = 目录 / "SOUL.md"
    try:
        内容 = SOUL.read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    except (OSError, UnicodeError) as 错误:
        print(f"无法读取 {SOUL} 以判断是否装过：{错误}")
        return False
    return any(标记[0].startswith("<!-- dispatch:begin") for 标记 in 标记行.finditer(内容.removeprefix(chr(0xFEFF))))


def 初始化选bot(参数: argparse.Namespace, 家目录: Path, 仅预览: bool = False) -> dict[Path, str] | None:
    bots目录 = 家目录 / ".orca" / "bots"
    if 参数.bot or 参数.全部bot:
        return 选择bot(bots目录, 参数.bot, 参数.全部bot)
    已有 = list(读取bot(bots目录).items())
    if not 已有:
        print("先在 Orca 里建一个 bot，再跑 安装.py --bot <名字> --写SOUL。")
        return {}
    print("已有 bot（名字 / agent / 目录）：")
    for 序号, (目录, (名字, agent)) in enumerate(已有, 1):
        print(f"  {序号}. {名字} / {agent} / {目录.name}")
    if 参数.yes or 仅预览:
        print("  默认跳过 bot 安装。要安装可用 --bot 指定。")
        return {}
    回答 = 读选择("要装进哪些 bot？输入编号，可用空格或逗号分隔，回车跳过：")
    try:
        编号 = [int(项) for 项 in re.split(r"[,，\s]+", 回答) if 项]
        if any(项 < 1 or 项 > len(已有) for 项 in 编号):
            raise ValueError
    except ValueError:
        print("bot 编号无效。要安装可再运行 安装.py --bot <名字> --写SOUL。")
        return None
    return {已有[项 - 1][0]: 已有[项 - 1][1][0] for 项 in 编号}


def 执行步骤(失败: dict[str, str], 名称: str, 动作: Callable[[], object]) -> bool:
    try:
        动作()
    except (OSError, ValueError, subprocess.SubprocessError) as 错误:
        失败[名称] = str(错误)
        return False
    return True


def 装bots(
    装: 安装器, bots: dict[Path, str], 写SOUL: bool, 环境: dict[str, str] | None = None,
    *, 本地失败: dict[str, str] | None = None,
) -> bool:
    if not bots:
        return True
    失败 = {} if 本地失败 is None else 本地失败
    之前 = len(失败)
    try:
        for 名 in 技能列表:
            if not (仓库 / "skills" / 名).is_dir():
                raise ValueError(f"仓库里缺 skills/{名}")
        片段来源 = (仓库 / "SOUL片段.md").read_text(encoding="utf-8")
        范围 = 找SOUL片段(片段来源)
        if 范围 is None:
            raise ValueError("没有带标记的派活片段")
        起, 止, 版本 = 范围
        片段 = 片段来源[起:止]
    except (OSError, ValueError) as 错误:
        if 本地失败 is None:
            print(f"错误：无法准备仓库 bot 技能和 SOUL 片段：{错误}")
        else:
            失败["准备 bot 技能和 SOUL 片段"] = str(错误)
        return False
    安装信息 = json.dumps({
        "版本": 版本,
        "来源": str(仓库),
        "提交": None if 装.演练 else 仓库提交(环境),
        "时间": datetime.now().astimezone().isoformat(timespec="seconds"),
    }, ensure_ascii=False) + "\n"
    for 目录, 名字 in bots.items():
        print(f"bot {目录.name}（{名字}）")
        if 本地失败 is None:
            装.装bot技能(目录, 安装信息)
        elif not 执行步骤(失败, f"bots/{目录.name}/skills", lambda: 装.装bot技能(目录, 安装信息)):
            continue
        try:
            装.处理SOUL(目录, 片段, 写SOUL)
        except (OSError, ValueError) as 错误:
            路径 = f"bots/{目录.name}/SOUL.md"
            if 写SOUL:
                失败[路径] = str(错误)
            else:
                print(f"  {路径}：{错误}")
            continue
        print("  从这个 bot 的下一个新聊天起生效。")
    if 本地失败 is None:
        打印安装失败({}, 失败)
    return len(失败) == 之前


def 全局规则位置(家目录: Path, Codex家: Path, 宿主: str | None) -> list[tuple[Path, Path, str]]:
    位置 = []
    if 宿主 in ("claude-code", "both"):
        位置.append((仓库 / "CLAUDE.md片段.md", 家目录 / ".claude/CLAUDE.md", ".claude/CLAUDE.md"))
    if 宿主 in ("codex", "both"):
        位置.append((仓库 / "AGENTS.md片段.md", Codex家 / "AGENTS.md", ".codex/AGENTS.md"))
    return 位置


def 运行体检(参数: argparse.Namespace, 家目录: Path, Codex家: Path, 环境: dict[str, str]):
    体检环境 = {**环境, "PYTHONIOENCODING": "utf-8"}
    if 参数.家目录:
        体检环境.update(HOME=str(家目录), USERPROFILE=str(家目录), CODEX_HOME=str(Codex家))
        体检环境.pop("DISPATCH_CONFIG_DIR", None)
    执行命令((sys.executable, "-B", "-X", "utf8", str(仓库 / "skills/dispatch/脚本/体检.py")), env=体检环境)


def 打印安装失败(工具失败: dict[str, str], 本地失败: dict[str, str]):
    if not 工具失败 and not 本地失败:
        return
    print("\n安装失败汇总：")
    for 名, 原因 in 工具失败.items():
        print(f"  {名}：{原因}。手动安装：{工具下载页[名]}")
    for 名, 原因 in 本地失败.items():
        print(f"  {名}：{原因}")


def 初始化(参数: argparse.Namespace, 家目录: Path, Codex家: Path) -> int:
    if sys.version_info < (3, 11):
        print("初始化需要 Python 3.11 或更高版本：https://www.python.org/downloads/")
        return 2
    系统 = 当前平台()
    环境 = os.environ.copy()
    刷新PATH(环境, 家目录, 系统)
    交互 = sys.stdin.isatty() and not 参数.演练
    路径可见 = {名: 查找命令(名, 环境) is not None for 名 in 必需工具}
    print(f"agent-dispatch 初始化：{仓库} → {家目录}")
    列出检测(路径可见, "路径检测（未执行 --version）")
    计划 = 规划工具(参数, 系统, 路径可见, 环境, 交互)
    print("框架安装计划：")
    print(f"  1. 按宿主检测结果安装 7 个角色：{家目录 / '.claude/agents'}、{Codex家 / 'agents'}。")
    print("  2. 补齐 ~/.dispatch 下的 检查配置.json、复盘记录.md 和 组合/。Codex 宿主另补默认 config.toml，本机条件由 bot 引导填写。")
    print(f"  3. 经确认后备份并写入全局片段：{家目录 / '.claude/CLAUDE.md'}、{Codex家 / 'AGENTS.md'}（限已选宿主）。")
    print("  4. 给选中的 bot 安装技能并备份、写入 SOUL.md。")
    print("  5. 运行 体检.py，显示体检结果。")
    if 参数.演练:
        bots = 初始化选bot(参数, 家目录, 仅预览=True)
        if bots is None or not 装bots(安装器(家目录, True), bots, True):
            return 2
        打印下一步(路径可见)
        print("\n以上是演练，未执行外部命令或写入文件。")
        return 0
    if not 参数.yes and not 交互:
        print("当前输入不是终端。请在终端运行，或加 --yes 按默认选项继续。")
        return 2
    if not 参数.yes:
        if 计划:
            print("将安装第三方工具并执行上面的框架安装计划。")
        if 读选择("开始安装？[y/N] ").lower() not in ("y", "yes"):
            print("已取消安装。")
            return 0

    有 = {名: 检测工具(名, 环境) for 名 in 必需工具}
    列出检测(有, "工具版本检测")
    工具失败: dict[str, str] = {}
    if 计划:
        工具失败 = 按计划安装工具(计划, 环境, 家目录, 系统)
        有 = {名: 检测工具(名, 环境) for 名 in 必需工具}
        列出检测(有, "安装后复查")
        for 名 in 计划:
            # Orca 桌面应用装好后仍可能需要用户注册 CLI。
            if 名 not in ("brew", "orca") and not 有[名]:
                工具失败.setdefault(名, "安装后 --version 仍不可用")
    for 名, 在 in 路径可见.items():
        if 在 and not 有[名]:
            工具失败.setdefault(名, "发现可执行文件，但 --version 未能成功运行")

    宿主 = 选择宿主(参数, 有, 家目录, Codex家)
    装 = 安装器(家目录, False)
    本地失败: dict[str, str] = {}
    if 宿主 is None:
        print("没有检测到可用宿主，装好 Claude Code 或 Codex 后再运行初始化。")
    else:
        print(f"宿主：{宿主}")
        装角色(装, 宿主, Codex家, 参数.覆盖agent, 本地失败=本地失败)
    执行步骤(本地失败, "配置骨架", lambda: 装.装配置骨架(宿主))

    全局位置 = 全局规则位置(家目录, Codex家, 宿主)
    if 全局位置:
        print("全局规则片段：")
        for 来源, 目标, _ in 全局位置:
            print(f"  {来源} → {目标}")
        if 参数.yes or 读选择("写入全局规则片段（先备份）？[y/N] ").lower() in ("y", "yes"):
            for 来源, 目标, 备份名 in 全局位置:
                执行步骤(本地失败, str(目标), lambda: 装.写全局片段(来源, 目标, 备份名))

    try:
        bots = 初始化选bot(参数, 家目录)
    except (OSError, ValueError) as 错误:
        本地失败["选择 bot"] = str(错误)
    else:
        if bots is None:
            本地失败["选择 bot"] = "未能解析指定的 bot"
        elif 装bots(装, bots, True, 环境, 本地失败=本地失败):
            执行步骤(本地失败, "处理旧技能", lambda: 装.处理旧技能(参数.清理旧技能, list(bots)))
    print("\n体检")
    执行步骤(本地失败, "启动体检", lambda: 运行体检(参数, 家目录, Codex家, 环境))
    打印安装失败(工具失败, 本地失败)
    打印下一步(有)
    return int(bool(工具失败 or 本地失败))


def 打印下一步(有: dict[str, bool]):
    print("\n下一步")
    print("  登录已安装的宿主：Claude Code 启动后输入 /login，Codex 用 codex login，GitHub 用 gh auth login。")
    if not 有["orca"]:
        print("  在 Orca 的 Settings → General → Orca CLI 注册命令行，再打开一个新终端。")
    print("  magpie 的模型来源和路由请查 magpie 文档，或问你的 magpie bot。")
    print("  在安装了技能的 bot 聊天里运行 /dispatch-retro（Codex 中用 $dispatch-retro），按引导完成配置。")


def 装角色(
    装: 安装器, 宿主: str | None, Codex家: Path, 覆盖: bool,
    *, 本地失败: dict[str, str] | None = None,
):
    print("角色：")
    动作们: dict[str, Callable[[], object]] = {
        "claude-code": lambda: 装.装agent(覆盖),
        "codex": lambda: 装.装Codex角色(Codex家 / "agents", 覆盖),
    }
    for 工具, 动作 in 动作们.items():
        if 宿主 not in (工具, "both"):
            continue
        if 本地失败 is None:
            动作()
        else:
            执行步骤(本地失败, f"安装 {工具} 角色", 动作)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="安装或升级 agent-dispatch", allow_abbrev=False)
    p.add_argument("子命令", nargs="?", choices=("初始化",), help="首次安装和工具检测")
    p.add_argument("--yes", action="store_true", help="同意安装工具和写入全局规则，未指定的 bot 不安装")
    p.add_argument("--bot", action="append", default=[], help="安装到指定 Orca bot，接受名字或目录名，可重复")
    p.add_argument("--全部bot", action="store_true", help="升级装过派活技能或 SOUL 片段的 bot")
    p.add_argument("--清理旧技能", action="store_true", help="将旧全局派活技能移入备份目录")
    p.add_argument("--写SOUL", action="store_true", help="备份并追加或更新 bot 的 SOUL 片段")
    p.add_argument("--宿主", choices=("claude-code", "codex", "both"), help="角色文件装给哪个宿主，默认自动检测")
    p.add_argument("--演练", action="store_true", help="只打印要做什么，不改文件")
    p.add_argument("--codex", action="store_true", help="兼容旧参数，等同 --宿主 both")
    p.add_argument("--覆盖agent", action="store_true", help="覆盖内容不同的已有 agent（先备份）")
    p.add_argument("--家目录", help="装到别的家目录（测试用），忽略 CODEX_HOME")
    参数 = p.parse_args(argv)
    家目录 = Path(参数.家目录).expanduser().absolute() if 参数.家目录 else Path.home()
    Codex家 = Codex家目录(家目录, 参数.家目录 is not None)
    if 参数.子命令 == "初始化":
        return 初始化(参数, 家目录, Codex家)
    bots = 选择bot(家目录 / ".orca" / "bots", 参数.bot, 参数.全部bot)
    if bots is None:
        return 2
    环境配置 = os.environ.get("DISPATCH_CONFIG_DIR")
    新目录 = 家目录 / ".dispatch"
    旧目录 = 家目录 / ".claude" / "派活配置"
    个人配置 = (Path(环境配置).expanduser() if 环境配置 else
                新目录 if (新目录 / "config.toml").is_file() else
                旧目录 if 旧目录.is_dir() else None)
    print(f"agent-dispatch 安装：{仓库} → {家目录}")
    有 = {名: 查找命令(名) is not None for 名 in ("claude", "codex", "orca", "magpie")}
    print("检测到的工具：" + "、".join(f"{名}{'✓' if 在 else '✗'}" for 名, 在 in 有.items()))
    缺少 = [名 for 名 in ("orca", "magpie") if not 有[名]]
    if 缺少:
        print(f"警告：v4 需要 Orca 和 magpie，没装 {'、'.join(缺少)}")
    宿主 = 选择宿主(参数, 有, 家目录, Codex家)
    if 宿主 is None:
        print("没有检测到 Claude Code 或 Codex，请用 --宿主 claude-code|codex|both 指定。")
        return 2
    print(f"宿主：{宿主}")
    装 = 安装器(家目录, 参数.演练)
    if not 装bots(装, bots, 参数.写SOUL):
        return 1
    装.处理旧技能(参数.清理旧技能, list(bots))
    装角色(装, 宿主, Codex家, 参数.覆盖agent)
    默认配置 = 装.装默认配置() if 宿主 in ("codex", "both") else None
    print()
    if not 装.记录:
        print("没有需要改动的文件。")
    elif 参数.演练:
        print("以上是演练，没有改任何文件。")
    else:
        print("完成。" + (f"被替换的旧文件在 {装.备份根}" if 装.备份根 is not None else ""))
    if 宿主 in ("claude-code", "both"):
        if 个人配置 is not None:
            print(f"个人配置 {个人配置} 已存在，没动它。升级后可以输入 /dispatch-retro 复盘，看看要不要调整。")
            print(f"全局规则片段 {仓库 / 'CLAUDE.md片段.md'} 可以加进 ~/.claude/CLAUDE.md。")
        else:
            print("下一步：在刚安装的 bot 中新开 Claude Code 聊天，输入 /dispatch-retro，按引导生成个人配置。")
            print(f"全局规则片段在 {仓库 / 'CLAUDE.md片段.md'}，初始化引导会问你要不要加进 ~/.claude/CLAUDE.md。")
    if 宿主 in ("codex", "both"):
        if 个人配置 is not None:
            print(f"个人配置 {个人配置} 已存在，没动它。升级后可以输入 $dispatch-retro 复盘，看看要不要调整。")
        else:
            print("下一步：在刚安装的 bot 中新开 Codex 聊天，输入 $dispatch-retro 走初始化引导。")
        if 默认配置:
            print(f"默认个人配置{'将写在' if 参数.演练 else '写在'} {默认配置}")
        print(f"全局规则片段 {仓库 / 'AGENTS.md片段.md'} 可以加进 {Codex家 / 'AGENTS.md'}。")
    if 个人配置 == 旧目录:
        print(f"个人配置的新位置是 {家目录 / '.dispatch'}，旧位置照样能用；要搬就把整个目录挪过去并在里面放一份 config.toml。")
    return 0


if __name__ == "__main__":
    for 流 in (sys.stdout, sys.stderr):
        重设编码 = getattr(流, "reconfigure", None)
        if 重设编码 is not None:
            重设编码(encoding="utf-8", errors="replace")
    sys.exit(main())
