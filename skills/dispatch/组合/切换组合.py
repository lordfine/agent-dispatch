#!/usr/bin/env python3
"""切换派活组合：逐行执行组合文件里的 magpie 命令，任何一行失败就停下并报错。

Windows：python  "%USERPROFILE%\\.claude\\skills\\dispatch\\组合\\切换组合.py" Codex
WSL：    python3 ~/.claude/skills/dispatch/组合/切换组合.py Codex

组合文件是 <组合名>.txt，每行一条 magpie 命令，# 开头是注释。先找个人配置目录（环境变量
DISPATCH_CONFIG_DIR，默认 ~/.claude/派活配置）下的 组合/，找不到再用本脚本同目录的示例组合；
当前组合.txt 写回个人配置的 组合/（没有个人配置目录时写在本脚本同目录）。
WSL 里没有 Linux 版 magpie 时，自动改用 Windows 的 magpie.exe（经 WSL 互通调用）。
停下时报错保留行号、命令和退出码，但命令里的账号锁（# 后面那段）只显示前四位；magpie 的错误输出里
原样出现组合文件写过的账号锁时也照样遮盖，其余内容照旧。
"""
from __future__ import annotations

import glob
import os
import re
import shlex
import shutil
import subprocess
import sys
from typing import NoReturn

目录 = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(目录, "..", "脚本"))
from 组合解析 import redact_account_lock  # noqa: E402

# 账号锁是 # 到下一个空白、逗号或引号之间的那一段（引号是写给 shlex 的，不属于锁）。
# 空白按切换脚本切词的口径算，只认 ASCII 空白：锁里混进不换行空格时也要遮到词尾，不能断在那里露出后半截。
账号锁样式 = re.compile(r"#[^\s,\"']+", re.ASCII)


def 账号锁遮盖表(行列表: list[str]) -> dict[str, str]:
    """组合文件的命令行里出现过的账号锁和它遮盖后的样子，用来遮盖 magpie 错误输出里带出来的原值。"""
    表: dict[str, str] = {}
    for 行 in 行列表:
        if not 行.strip() or 行.strip().startswith("#"):
            continue  # 空行和注释不会交给 magpie，里面的 # 后面不是账号锁。
        for 段 in 账号锁样式.findall(行):
            表[段[1:]] = redact_account_lock(段)[1:]
    return 表


def 遮盖文本(文本: str, 账号锁们: dict[str, str]) -> str:
    """把文本里原样出现的账号锁换成遮盖后的样子，别的内容不动。"""
    # 只换五位以上的锁：更短的遮盖后还是原文，换了只会把无关的字也带上省略号。
    # 长的先换，免得一个锁是另一个的开头时换错（demo-account 和 demo-account-2）。
    for 锁, 遮盖 in sorted(账号锁们.items(), key=lambda 项: -len(项[0])):
        if len(锁) > 4:
            文本 = 文本.replace(锁, 遮盖)
    return 文本


def 报错并停止(行号: int, 原因: str, 命令: str, 账号锁们: dict[str, str], 原始错误: str | None = None) -> NoReturn:
    """停下并报错。原始错误是 magpie 的标准错误，没有这一段就不带。"""
    消息 = f"第 {行号} 行{原因}：{账号锁样式.sub(lambda 段: redact_account_lock(段[0]), 命令)}"
    sys.exit(消息 if 原始错误 is None else f"{消息}\n{遮盖文本(原始错误, 账号锁们)}")


def 个人组合目录():
    from pathlib import Path
    sys.path.insert(0, os.path.join(目录, "..", "脚本"))
    from 组合解析 import config_root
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
    magpie = 找magpie()
    with open(文件, encoding="utf-8-sig") as f:
        行列表 = f.read().splitlines()
    账号锁们 = 账号锁遮盖表(行列表)
    for 行号, 行 in enumerate(行列表, 1):
        命令 = 行.strip()
        if not 命令 or 命令.startswith("#"):
            continue
        参数 = shlex.split(命令)
        if 参数[0] != "magpie":
            报错并停止(行号, "不是 magpie 命令，已停止", 命令, 账号锁们)
        r = subprocess.run([magpie, *参数[1:]], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if r.returncode != 0:
            报错并停止(行号, f"执行失败（退出码 {r.returncode}）", 命令, 账号锁们, r.stderr.strip())
    写入目录 = 个人组合目录() or 目录
    os.makedirs(写入目录, exist_ok=True)
    with open(os.path.join(写入目录, "当前组合.txt"), "w", encoding="utf-8", newline="\n") as f:
        f.write(组合名 + "\n")
    print(f"已切换到：{组合名}")
    subprocess.run([magpie, "groups"])


if __name__ == "__main__":
    main()
