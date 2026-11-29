#!/usr/bin/env python3
"""切换派活组合：校验目标文件后逐行执行 magpie 命令，任何一行执行失败就停下并报错。

Windows：python  "%USERPROFILE%\\.claude\\skills\\dispatch\\组合\\切换组合.py" Codex
WSL：    python3 <本技能目录>/组合/切换组合.py Codex      # 本技能目录是 bot 目录下的 skills/dispatch

组合文件是 <组合名>.txt，每行一条 magpie 命令，# 开头是注释。先找个人配置目录（环境变量
DISPATCH_CONFIG_DIR；默认 ~/.dispatch，那里还没有 config.toml 时用旧位置）下的 组合/，找不到再用本脚本同目录的示例组合；
当前组合.txt 写回个人配置的 组合/（没有个人配置目录时写在本脚本同目录）。
WSL 里没有 Linux 版 magpie 时，自动改用 Windows 的 magpie.exe（经 WSL 互通调用）。
文件通过校验才会开始执行。组合文件内的命令执行失败时，显示行号、实际执行的参数和退出码。
这类报错和切换前的校验失败消息都会遮盖账号锁，五位起保留前四位，四位及以下只显示 #…。
全部成功后，最后展示的 magpie groups 输出原样送到终端，保留其中的账号锁。
"""
from __future__ import annotations

import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
from collections.abc import Iterable
from pathlib import Path
from typing import NoReturn

目录 = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(目录, "..", "脚本"))
from 组合解析 import config_root, parse_combination_text, redact_account_lock  # noqa: E402

# 拆词后引号可能是锁的一部分。只认逗号和 ASCII 空白为分隔符。
账号锁样式 = re.compile(r"#[^\s,]+", re.ASCII)


def 账号锁遮盖表(参数们: Iterable[str]) -> dict[str, str]:
    """收集参数里的账号锁和遮盖后的样子，用来处理错误输出。"""
    return {锁: redact_account_lock(锁) for 参数 in 参数们 for 锁 in 账号锁样式.findall(参数)}


def 遮盖文本(文本: str, 账号锁们: dict[str, str]) -> str:
    """遮盖原样回显的账号锁。长锁也可能省略井号单独出现。"""
    if not 账号锁们:
        return 文本
    替换表 = 账号锁们.copy()
    for 锁, 遮盖 in 账号锁们.items():
        if len(遮盖) > len("#…"):
            替换表.setdefault(锁[1:], 遮盖[1:])
    # 长锁优先，只匹配一遍，避免把遮盖后的长锁再次当成短锁。
    # 省略井号的长锁只匹配完整字样，免得误改别的锁或无关文字。
    样式 = "|".join(
        ("" if 锁.startswith("#") else r"(?<![\w.#-])") + re.escape(锁)
        for 锁 in sorted(替换表, key=len, reverse=True)
    )
    # 英文句号后还有名字字符才算锁的一部分，否则保留句号并遮盖锁。
    return re.sub(rf"(?:{样式})(?![\w-]|\.[\w-])", lambda 匹配: 替换表[匹配[0]], 文本)


def 报错并停止(行号: int, 原因: str, 参数: list[str], 账号锁们: dict[str, str], 原始错误: str | None = None) -> NoReturn:
    """停下并报错。原始错误是 magpie 的标准错误，没有这一段就不带。"""
    命令 = " ".join(shlex.quote(账号锁样式.sub(lambda 段: redact_account_lock(段[0]), 词)) for 词 in 参数)
    消息 = f"第 {行号} 行{原因}：{命令}"
    sys.exit(消息 if 原始错误 is None else f"{消息}\n{遮盖文本(原始错误, 账号锁们).strip()}")


def 个人组合目录():
    根 = config_root(Path(目录).parent)
    return os.path.join(根, "组合") if 根.is_dir() else None


def 候选目录():
    return [d for d in (个人组合目录(), 目录) if d and os.path.isdir(d)]


def 找magpie():
    for name in ("magpie", "magpie.exe"):
        p = shutil.which(name)
        if p:
            return p
    候选 = glob.glob("/mnt/c/Users/*/AppData/Local/Programs/magpie/magpie.exe")
    if 候选:
        return 候选[0]
    sys.exit("找不到 magpie：Windows 上应在 PATH 里；WSL 里应能看到 /mnt/c/Users/<用户>/AppData/Local/Programs/magpie/magpie.exe")


def main():
    if len(sys.argv) != 2:
        可选 = sorted({os.path.splitext(f)[0] for d in 候选目录() for f in os.listdir(d) if f.endswith(".txt") and f != "当前组合.txt"})
        sys.exit(f"用法：切换组合.py <组合名>，可选：{'、'.join(可选)}")
    组合名 = sys.argv[1]
    文件 = next((os.path.join(d, f"{组合名}.txt") for d in 候选目录() if os.path.isfile(os.path.join(d, f"{组合名}.txt"))), None)
    if not 文件:
        sys.exit(f"找不到组合文件 {组合名}.txt，找过：{'、'.join(候选目录())}")
    with open(文件, encoding="utf-8-sig") as f:
        文本 = f.read()
    命令行 = [(行号, 行) for 行号, 原行 in enumerate(文本.splitlines(), 1)
            if (行 := 原行.strip()) and not 行.startswith("#")]
    try:
        parse_combination_text(文本)
    except ValueError as 异常:
        消息 = 遮盖文本(str(异常), 账号锁遮盖表(行 for _, 行 in 命令行))
        sys.exit(f"组合文件 {组合名}.txt 没有通过校验，一条命令都没有执行：{消息}")
    命令列表 = [(行号, shlex.split(行)) for 行号, 行 in 命令行]
    账号锁们 = 账号锁遮盖表(参数 for _, 命令 in 命令列表 for 参数 in 命令)
    magpie = 找magpie()
    for 行号, 参数 in 命令列表:
        if 参数[0] != "magpie":
            报错并停止(行号, "不是 magpie 命令，已停止", 参数, 账号锁们)
        r = subprocess.run([magpie, *参数[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            报错并停止(行号, f"执行失败（退出码 {r.returncode}）", 参数, 账号锁们, r.stderr)
    写入目录 = 个人组合目录() or 目录
    os.makedirs(写入目录, exist_ok=True)
    with open(os.path.join(写入目录, "当前组合.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(组合名 + "\n")
    print(f"已切换到：{组合名}")
    subprocess.run([magpie, "groups"])


if __name__ == "__main__":
    main()
