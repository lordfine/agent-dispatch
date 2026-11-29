#!/usr/bin/env python3
"""给 Orca bot 安装或升级 agent-dispatch v4。

用 --bot <名字或目录名> 指定目标（可重复），或用 --全部bot 升级装过的 bot。
技能装进各 bot 的 skills/，从其下一次新聊天起生效。默认预览 SOUL 片段，
加 --写SOUL 才追加或更新。加 --清理旧技能 可将旧全局技能移入备份目录。

--宿主 claude-code|codex|both 选择角色文件的全局宿主，默认自动检测。
--codex 等同 --宿主 both。--覆盖agent 先备份再覆盖角色，--演练 只打印。
备份统一放到 ~/.dispatch/备份/<时间>-安装前/。
"""
import argparse
from datetime import datetime
from difflib import unified_diff
import filecmp
import json
import os
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from pathlib import Path

仓库 = Path(__file__).resolve().parent
技能列表 = ["dispatch", "dispatch-retro", "dispatch-feedback"]
忽略 = shutil.ignore_patterns("__pycache__", "*.pyc", "本机", "当前组合.txt", "安装信息.json")
开始标记 = re.compile(r"<!-- dispatch:begin (\S+) -->")
结束标记 = "<!-- dispatch:end -->"
标记行 = re.compile(r"^<!-- dispatch:(?:begin|end)\b[^\r\n]*", re.M)


def Codex家目录(家目录: Path, 指定家目录: bool = False) -> Path:
    return Path(os.environ["CODEX_HOME"]).expanduser() if not 指定家目录 and os.environ.get("CODEX_HOME") else 家目录 / ".codex"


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


def 仓库提交() -> str | None:
    try:
        提交 = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=仓库, stderr=subprocess.DEVNULL, encoding="utf-8",
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return 提交.strip() or None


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
        try:
            try:
                # 禁用换行转换，保留标记外每个字节，包括原有 CRLF。
                with 路径.open(encoding="utf-8", newline="") as 文件:
                    原文 = 文件.read()
            except FileNotFoundError:
                原文 = ""
            范围 = 找SOUL片段(原文)
        except (OSError, ValueError) as 错误:
            print(f"  错误：{相对路径}：{错误}，跳过该 SOUL。")
            return

        if 范围 is None:
            print(f"  将追加到 {相对路径} 末尾的片段：\n{片段}")
            间隔 = ""
            if 原文.removeprefix(chr(0xFEFF)):
                if not 原文.endswith("\n"):
                    间隔 = "\n\n"
                elif not re.search(r"(?:^|\n)[ \t]*\r?\n\Z", 原文):
                    间隔 = "\n"
            新文 = 原文 + 间隔 + 片段 + "\n"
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

        if 路径.exists() or 路径.is_symlink():
            self.备份(路径, 相对路径, 复制=True)

        def 写新文():
            with TemporaryDirectory(prefix=".dispatch-安装-", dir=bot目录) as 临时:
                暂存 = Path(临时) / 路径.name
                暂存.write_text(新文, encoding="utf-8", newline="\n")
                if 路径.exists():
                    shutil.copymode(路径, 暂存)
                暂存.replace(路径)

        self.做(f"写入 {相对路径}", 写新文)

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


def 选择bot(bots目录: Path, 指定: list[str], 全部: bool) -> dict[Path, str] | None:
    if not bots目录.is_dir():
        print(f"错误：v4 需要 Orca，未找到 {bots目录}。")
        return None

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


def main(argv=None):
    p = argparse.ArgumentParser(description="安装或升级 agent-dispatch", allow_abbrev=False)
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
    家目录 = Path(参数.家目录).expanduser() if 参数.家目录 else Path.home()
    bots = 选择bot(家目录 / ".orca" / "bots", 参数.bot, 参数.全部bot)
    if bots is None:
        return 2
    Codex家 = Codex家目录(家目录, 参数.家目录 is not None)
    环境配置 = os.environ.get("DISPATCH_CONFIG_DIR")
    新目录 = 家目录 / ".dispatch"
    旧目录 = 家目录 / ".claude" / "派活配置"
    个人配置 = (Path(环境配置).expanduser() if 环境配置 else
                新目录 if (新目录 / "config.toml").is_file() else
                旧目录 if 旧目录.is_dir() else None)
    print(f"agent-dispatch 安装：{仓库} → {家目录}")
    有 = {名: shutil.which(名) is not None for 名 in ("claude", "codex", "orca", "magpie")}
    print("检测到的工具：" + "、".join(f"{名}{'✓' if 在 else '✗'}" for 名, 在 in 有.items()))
    缺少 = [名 for 名 in ("orca", "magpie") if not 有[名]]
    if 缺少:
        print(f"警告：v4 需要 Orca 和 magpie，没装 {'、'.join(缺少)}")
    宿主 = 参数.宿主
    if 参数.codex:
        print("--codex 已改为 --宿主 both")
        宿主 = "both"
    if 宿主 is None:
        有Claude = 有["claude"] or (家目录 / ".claude").exists()
        有Codex = 有["codex"] or Codex家.exists()
        if not 有Claude and not 有Codex:
            print("没有检测到 Claude Code 或 Codex，请用 --宿主 claude-code|codex|both 指定。")
            return 2
        宿主 = "claude-code" if 有Claude else "codex"
        if 有Claude and 有Codex:
            print("要同时给 Codex 装，加 --宿主 both")
    print(f"宿主：{宿主}")
    for 名 in 技能列表:
        if not (仓库 / "skills" / 名).is_dir():
            print(f"仓库里缺 skills/{名}，安装中止。")
            return 1
    try:
        片段来源 = (仓库 / "SOUL片段.md").read_text(encoding="utf-8")
        范围 = 找SOUL片段(片段来源)
        if 范围 is None:
            raise ValueError("没有带标记的派活片段")
        起, 止, 版本 = 范围
        片段 = 片段来源[起:止]
    except (OSError, ValueError) as 错误:
        print(f"错误：无法读取仓库 SOUL 片段：{错误}")
        return 1
    安装信息 = json.dumps({
        "版本": 版本,
        "提交": 仓库提交(),
        "时间": datetime.now().astimezone().isoformat(timespec="seconds"),
    }, ensure_ascii=False) + "\n"

    装 = 安装器(家目录, 参数.演练)
    for 目录, 名字 in bots.items():
        print(f"bot {目录.name}（{名字}）")
        装.装bot技能(目录, 安装信息)
        装.处理SOUL(目录, 片段, 参数.写SOUL)
        print("  从这个 bot 的下一个新聊天起生效。")
    装.处理旧技能(参数.清理旧技能, list(bots))
    print("角色：")
    if 宿主 in ("claude-code", "both"):
        装.装agent(参数.覆盖agent)
    默认配置 = None
    if 宿主 in ("codex", "both"):
        装.装Codex角色(Codex家 / "agents", 参数.覆盖agent)
        默认配置 = 装.装默认配置()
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
