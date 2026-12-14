"""按 Orca 事项号取证。只读事项、工作区和精确匹配的会话日志。"""

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TypedDict, TypeGuard


事项状态 = {
    "planned": "计划中", "in_progress": "进行中", "waiting": "等待中",
    "needs_you": "需要你", "done": "已完成", "canceled": "已取消",
    "cancelled": "已取消",
}
派活状态 = {
    "dispatched": "运行中", "working": "运行中", "ready": "运行中",
    "completed": "已完成", "succeeded": "已完成", "failed": "失败",
    "cancelled": "已取消", "canceled": "已取消", "abandoned": "已放弃",
    "stopped": "已停止", "lost": "已失联", "unsupervised": "未受监督",
}
PR地址 = re.compile(
    r"https?://[\w.-]+(?::\d+)?/[^\s\[\]<>\"'`?#，。；）]+?"
    r"/(?:pull|pull-requests|pullrequest|merge_requests)/\d+\b",
    re.IGNORECASE,
)
PR编号 = re.compile(r"\bPR\s*#(\d+)\b", re.IGNORECASE)
提交号 = re.compile(r"[0-9a-f]{7,64}", re.IGNORECASE)
任务号 = re.compile(r"task_[0-9a-z]+", re.IGNORECASE)
事项事件号 = re.compile(r"e(?:0|[1-9][0-9]{0,19})")
回查标记 = re.compile(r"^(回查约定|回查结果|回查异常|回查处置)(?=$|[ \t{])")
回查结果值 = {"成功", "失败", "运行中", "未知"}
异常原因 = {"交回未接手", "意外停止"}
处置动作 = {"已接手", "暂停", "撤销", "改期", "交还", "已提醒", "补查", "接续", "已核实"}
派工引用 = re.compile(r"ctx_[a-f0-9]{12}")
事件页数上限 = 100


@dataclass
class 派活详情:
    链接: dict[str, Any]
    工作项: dict[str, Any]
    主机: str
    派活: dict[str, Any]
    worker: dict[str, Any]
    任务号: str | None
    上下文: dict[str, Any]
    任务: dict[str, Any]
    重试: str | None
    续派: str | None


class 会话日志(TypedDict):
    观察: list[tuple[datetime | None, str | None, str | None]]
    用量: dict[str, str | int]


class 取证错误(Exception):
    def __init__(self, 说明, 代码=None):
        super().__init__(说明)
        self.代码 = 代码


def 取不到(原因):
    return f"取不到：{原因}"


def 对象(值):
    return 值 if isinstance(值, dict) else {}


def 行列表(值):
    return [行 for 行 in 值 if isinstance(行, dict)] if isinstance(值, list) else []


def 引用列表(值):
    return [引用 for 引用 in 值 if isinstance(引用, str)] if isinstance(值, list) else []


def 字符串(值: object) -> str | None:
    return 值.strip() if isinstance(值, str) and 值.strip() else None


def 执行命令(命令):
    return subprocess.run(
        命令, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
    )


def 时间(值):
    try:
        if isinstance(值, (int, float)):
            return datetime.fromtimestamp(值 / 1000, tz=timezone.utc)
        if isinstance(值, str):
            时刻 = datetime.fromisoformat(值.replace("Z", "+00:00"))
            return 时刻 if 时刻.tzinfo else 时刻.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        pass
    return None


def 时间文本(时刻):
    return 时刻.astimezone(timezone.utc).isoformat(timespec="seconds") if 时刻 else None


def PR链接(值):
    if not isinstance(值, str):
        return []
    链接 = PR地址.findall(值)
    if re.fullmatch(r"(?:pr:)?[\w.-]+/[\w.-]+#\d+", 值):
        路径, 编号 = 值.removeprefix("pr:").split("#")
        链接.append(f"https://github.com/{路径}/pull/{编号}")
    return 链接


def 是事件号(值: object) -> TypeGuard[str]:
    return isinstance(值, str) and 事项事件号.fullmatch(值) is not None


def 事项身份(事项):
    return 事项.get("number"), 字符串(事项.get("uid")), 字符串(对象(事项.get("owner")).get("botId"))


def 评论标记(行):
    正文 = 对象(行.get("data")).get("text")
    首行 = 正文.partition("\n")[0].removesuffix("\r") if isinstance(正文, str) else ""
    return 回查标记.match(首行), 首行


def 标记对象(字段对):
    载荷 = dict(字段对)
    if len(载荷) != len(字段对):
        raise ValueError("重复字段")
    return 载荷


def 解析回查标记(首行, 类型):
    前缀 = 类型 + " "
    if not 首行.startswith(前缀) or len(首行) > 2048:
        return {}
    try:
        载荷 = 对象(json.loads(首行[len(前缀):], object_pairs_hook=标记对象))
    except (ValueError, RecursionError):
        return {}
    if not all(isinstance(值, str) and 0 < len(值) <= 128 and 值 == 值.strip() and 值.isprintable()
               for 值 in 载荷.values()):
        return {}
    if 类型 == "回查异常":
        return 载荷 if set(载荷) == {"原因"} and 载荷["原因"] in 异常原因 else {}
    if 类型 == "回查处置":
        来源, 动作 = 载荷.get("来源", ""), 载荷.get("动作")
        if not (是事件号(来源) or 派工引用.fullmatch(来源)) or 动作 not in 处置动作:
            return {}
        if 动作 == "已核实":
            return 载荷 if (set(载荷) == {"来源", "动作", "结果", "依据"} and 是事件号(载荷["依据"])
                          and 载荷["结果"] in 回查结果值) else {}
        return 载荷 if set(载荷) == {"来源", "动作"} else {}
    if 类型 == "回查结果":
        return 载荷 if (set(载荷) == {"版本", "原号", "约定", "结果"} and 是事件号(载荷["约定"])
                      and 载荷["结果"] in 回查结果值) else {}
    if not {"版本", "原号", "步骤"} <= 载荷.keys() <= {"版本", "原号", "步骤", "计划", "到期"}:
        return {}
    if "到期" in 载荷:
        try:
            日期 = datetime.fromisoformat(载荷["到期"])
            if 日期.tzinfo is None:
                return {}
            载荷["到期"] = 日期.astimezone(timezone.utc).isoformat()
        except (ValueError, OverflowError):
            return {}
    return 载荷


def 事件时间(值):
    时刻 = 时间(值) if type(值) is int else None
    return 时刻.isoformat() if 时刻 else None


def 整理回查证据(事项, 事件, 分页, 归属已核对):
    bot号 = 事项身份(事项)[2] if 归属已核对 else None
    约定表, 等待表, 计划计数 = {}, defaultdict(list), defaultdict(int)
    等待结束, 待核实, 异常, 处置 = [], [], [], []
    for 行 in 事件:
        事件号 = 行.get("id") if 是事件号(行.get("id")) else None
        位置 = {"事件号": 事件号, "时间": 事件时间(行.get("at"))}
        数据 = 对象(行.get("data"))
        if 行.get("kind") == "wait_ended":
            if 对象(行.get("actor")).get("kind") != "orca" or not 事件号:
                待核实.append({**位置, "类型": "等待结束", "约定事件号": None, "缺证原因": "平台事件未核实"})
                continue
            结束 = 对象(数据.get("ending"))
            种类 = 字符串(结束.get("kind"))
            等待结束.append({
                **位置, "来源": "平台",
                "结束类型": 种类 if 种类 in {"deadline", "event", "expired", "cancelled"} else "未知",
                "原期限": 事件时间(结束.get("at")) if 种类 == "deadline" else None,
                "发生时间": 事件时间(结束.get("at")) if 种类 == "event" else None,
            })
            计划 = 字符串(数据.get("id"))
            if 计划 and 事件号:
                等待表[计划].append(事件号)
        if 行.get("kind") != "commented":
            continue
        匹配, 首行 = 评论标记(行)
        if not 匹配:
            continue
        类型 = 匹配[1]
        载荷 = 解析回查标记(首行, 类型)
        作者 = 对象(行.get("actor"))
        作者bot = 字符串(作者.get("botId"))
        会话 = 字符串(作者.get("chatId"))
        约定号 = 载荷.get("约定")
        关联 = 约定表.get(约定号)
        if not 事件号 or not 载荷:
            缺因 = "标记或事件号无效"
        elif not bot号 or 作者.get("kind") == "bot" and not 作者bot:
            缺因 = "评论归属未知"
        elif 作者.get("kind") != "bot" or 作者bot != bot号:
            缺因 = "非事项所属 bot 的评论"
        elif 类型 == "回查异常":
            异常.append({**位置, "原因": 载荷["原因"]})
            continue
        elif 类型 == "回查处置":
            处置.append({**位置, **载荷})  # 仅枚举与经校验的事件号、派工号
            continue
        elif 类型 == "回查约定":
            约定表[事件号] = (载荷, 会话, {**位置, "到期": 载荷.get("到期"), "结果事件": [], "缺证原因": []})
            if "计划" in 载荷:
                计划计数[载荷["计划"]] += 1
            continue
        elif not 关联:
            缺因 = "约定事件未见或待核实"
        elif any(载荷[键] != 关联[0][键] for 键 in ("版本", "原号")):
            缺因 = "版本或业务原号与约定不符"
        else:
            原会话 = 关联[1]
            关系 = "会话未知"
            if 会话 and 原会话:
                关系 = "同会话" if 会话 == 原会话 else "同 bot 跨会话"
            关联[2]["结果事件"].append({**位置, "会话关系": 关系, "结果": 载荷["结果"]})
            continue
        待核实.append({**位置, "类型": 类型, "约定事件号": 约定号, "缺证原因": 缺因})

    待核实约定 = {行["约定事件号"] for 行 in 待核实}
    活动等待 = {
        行["ref"].removeprefix("automation:") for 行 in 行列表(事项.get("links"))
        if 行.get("kind") == "automation" and 行.get("active") is True and 字符串(行.get("ref"))
    }
    等待明细 = {行["事件号"]: 行 for 行 in 等待结束}
    约定列表 = []
    for 约定号, (载荷, _, 摘要) in 约定表.items():
        缺证 = 摘要["缺证原因"]
        摘要["等待事件号"] = None
        摘要["起算时间"] = 摘要["到期"]
        计划 = 载荷.get("计划")
        摘要["原生等待有效"] = 计划 in 活动等待
        if 计划:
            等待 = 等待表.get(计划, [])
            if 计划计数[计划] > 1 or len(等待) > 1:
                缺证.append("等待结束无法唯一对应")
                待核实约定.add(约定号)
                摘要["起算时间"] = None
            elif 等待:
                摘要["等待事件号"] = 等待[0]
                明细 = 等待明细[等待[0]]
                # event 按实际发生时刻，deadline 按原期限；撤销、到期未命中不算触发。
                摘要["起算时间"] = 明细["发生时间"] or 明细["原期限"]
                if 明细["结束类型"] not in {"expired", "cancelled"} and (
                    not 摘要["起算时间"] or 明细["原期限"] and 摘要["到期"] and 明细["原期限"] != 摘要["到期"]
                ):
                    缺证.append("触发时刻缺失或期限不一致")
                    待核实约定.add(约定号)
                    摘要["起算时间"] = None
            else:
                缺证.append("未见对应等待结束")
        if 分页["状态"] != "完整":
            缺证.append("事件覆盖未核实")
        if 约定号 in 待核实约定 and not 缺证:
            缺证.append("有待核实的结果标记")
        结果序列 = [行["结果"] for 行 in 摘要["结果事件"]]
        终态 = {值 for 值 in 结果序列 if 值 in {"成功", "失败"}}
        if len(终态) > 1:
            缺证.append("业务终态冲突")
        if not 结果序列:
            缺证.append("未见可核实回填")
        if 分页["状态"] != "完整" or len(终态) > 1 or 约定号 in 待核实约定:
            摘要["状态"] = "待核实"
        elif not 结果序列 or 结果序列[-1] == "未知":
            摘要["状态"] = "未知"
        else:
            摘要["状态"] = "有回填"
        约定列表.append(摘要)
    已补查 = {行["来源"] for 行 in 处置 if 行["动作"] == "补查"}
    已回填 = {行["事件号"] for 行 in 约定列表 if 行["状态"] == "有回填"}
    证据号 = {
        行["id"] for 行 in 事件 if 是事件号(行.get("id")) and 行.get("kind") == "commented"
        and bot号 and 对象(行.get("actor")).get("botId") == bot号
        and 对象(行.get("actor")).get("kind") == "bot" and not 评论标记(行)[0]
    }
    登记表 = {}
    for 行 in 处置:
        来源 = 行["来源"]
        if 行["动作"] == "补查":
            登记表[来源] = 行["事件号"]
        elif 行["动作"] == "已核实":
            登记号 = 登记表.get(来源)
            行["依据可定位"] = bool(登记号 and 行["依据"] in 证据号 and
                                  int(登记号[1:]) < int(行["依据"][1:]) < int(行["事件号"][1:]))
            if 行["依据可定位"] and 行["结果"] != "未知":
                已回填.add(来源)
    return {
        "约定": 约定列表, "等待结束": 等待结束, "待核实": 待核实, "异常": 异常, "处置": 处置,
        "补查待核": sorted(已补查 - 已回填),
        "预检": {"状态": "未知", "缺证原因": "按 bot 定时计划的运行回执另核，不从事项推断"},
        "人工复核": "回原事项按事件号核对等待和评论",
    }


def 关联自动化(列表, 事项, 链接, 直接链接):
    编号, 标识 = 事项.get("number"), 事项.get("uid")
    bot号 = 对象(事项.get("owner")).get("botId")
    编号匹配 = re.compile(rf"(?:事项\s*#?\s*|\bitem\s+(?:show\s+)?#?){re.escape(str(编号))}(?!\d)")
    结果 = []
    for 行 in 列表:
        匹配 = None
        上下文 = 对象(行.get("sourceContext"))
        来源 = {"ref": 上下文.get("ref"), "url": 上下文.get("url")}
        文本 = " ".join(值 for 值 in (行.get("name"), 行.get("prompt")) if isinstance(值, str))
        if 行.get("id") in 直接链接 or 标识 and (
            上下文.get("itemUid") == 标识 or 来源["ref"] == f"bot-item:{标识}"
        ):
            匹配 = "事项挂接"
        elif any(链接项 in PR链接(文本) + PR链接(来源["url"]) + PR链接(来源["ref"]) for 链接项 in 链接):
            匹配 = "PR 链接"
        elif bot号 and 对象(行.get("bot")).get("botId") == bot号 and 编号匹配.search(文本):
            匹配 = "同 bot 的事项号"
        if 匹配:
            计划 = 行.get("nextRunAt") or 对象(行.get("once")).get("by")
            结果.append({
                "编号": 行.get("id"), "名称": 行.get("name"), "匹配依据": 匹配,
                "启用": 行.get("enabled"), "计划时间": 时间文本(时间(计划)), "周期": 行.get("rrule"),
            })
    return 结果


class 取证:
    def __init__(self, execute, speed_script):
        self.execute = execute
        self.speed_script = speed_script
        self.缺项 = {}
        self.任务表 = {}
        self.会话 = {}

    def 运行(self, 命令):
        try:
            return self.execute(命令)
        except FileNotFoundError as exc:
            raise 取证错误(f"找不到 {Path(命令[0]).name}", "命令不存在") from exc
        except subprocess.TimeoutExpired as exc:
            raise 取证错误("命令超时") from exc
        except OSError as exc:
            raise 取证错误(f"命令无法执行（{type(exc).__name__}）") from exc

    def orca(self, *参数, 主机="local"):
        命令 = ["orca", *参数, "--environment", 主机, "--json"]
        回执 = self.运行(命令)
        try:
            原文 = json.loads(回执.stdout)
        except ValueError as exc:
            raise 取证错误(f"Orca 未返回 JSON（退出码 {回执.returncode}）") from exc
        错误码 = 对象(对象(原文).get("error")).get("code")
        if 回执.returncode or 对象(原文).get("ok") is not True:
            raise 取证错误(f"Orca 返回 {错误码 or f'退出码 {回执.returncode}'}", 错误码)
        结果 = 原文.get("result")
        if not isinstance(结果, dict):
            raise 取证错误("Orca JSON 缺少 result 对象")
        return 结果

    def 查询(self, 名称, *参数, 主机="local"):
        try:
            return self.orca(*参数, 主机=主机)
        except 取证错误 as exc:
            self.缺项[名称] = 取不到(exc)
            return {}

    def 事项事件(self, 编号, 首批, 归属已核对):
        事项 = 对象(首批.get("item"))
        身份 = 事项身份(事项)
        末事件号 = 事项.get("lastEventId")
        页面 = 首批
        事件, 已见, 已查游标 = [], {}, set()
        冲突, 缺证 = {}, {}
        页数, 重复数, 最大事件序号 = 0, 0, -1
        while True:
            页数 += 1
            原事件 = 页面.get("events")
            if not isinstance(原事件, list):
                缺证["缺事件页"] = None
                break
            批次 = 行列表(原事件)
            if len(批次) != len(原事件):
                缺证["事件格式无效"] = None
            游标 = 页面.get("nextCursor")
            有事件号 = 游标 is not None or "lastEventId" in 事项 or 页数 > 1
            新增 = 0
            for 行 in 批次:
                事件号 = 行.get("id")
                if not 是事件号(事件号):
                    if 有事件号 or "id" in 行:
                        缺证["事件号无效"] = None
                    事件.append(行)
                    continue
                if 事件号 in 已见:
                    重复数 += 1
                    if 已见[事件号] != 行:
                        冲突[事件号] = None
                    continue
                序号 = int(事件号[1:])
                if 序号 <= 最大事件序号:
                    缺证["事件顺序异常"] = None
                最大事件序号 = max(最大事件序号, 序号)
                已见[事件号] = 行
                事件.append(行)
                新增 += 1
            if 冲突:
                缺证["同一事件号的内容冲突"] = None
                break
            if 是事件号(游标) and 游标 in 已查游标:
                缺证["重复游标"] = None
                break
            if 页数 > 1 and not 新增:
                缺证["续页无新事件"] = None
                break
            if 游标 is None:
                if "lastEventId" in 事项 and (事件[-1].get("id") if 事件 else None) != 末事件号:
                    缺证["末事件号未覆盖"] = None
                break
            if not 是事件号(游标) or not 批次 or 批次[-1].get("id") != 游标:
                缺证["分页游标无效"] = None
                break
            if not 归属已核对 or 身份[0] != 编号 or not all(身份[1:]):
                缺证["无法核对分页归属"] = None
                break
            if 页数 >= 事件页数上限:
                缺证["达到分页上限"] = None
                break
            已查游标.add(游标)
            try:
                页面 = self.orca("bot", "item", "show", str(编号), "--after", 游标)
            except 取证错误:
                缺证["续页读取失败"] = None
                break
            续页事项 = 对象(页面.get("item"))
            if 事项身份(续页事项) != 身份:
                缺证["续页事项或 bot 不一致"] = None
                break
            if 续页事项.get("lastEventId") != 末事件号:
                缺证["分页期间末事件号变化"] = None
                break
        状态 = "不完整" if 缺证 else "完整"
        if not 缺证 and "lastEventId" not in 事项:
            状态 = "未知"
            缺证["缺事项末事件号"] = None
        事件 = [行 for 行 in 事件 if not 是事件号(行.get("id")) or 行["id"] not in 冲突]
        return 事件, {
            "状态": 状态, "页数": 页数, "事件数": len(事件), "重复数": 重复数,
            "冲突事件号": list(冲突), "缺证原因": list(缺证),
        }

    def git(self, 路径, *参数, 允许分离=False):
        回执 = self.运行(["git", "--no-optional-locks", "-c", "core.fsmonitor=false", "-C", str(路径), *参数])
        if 允许分离 and 回执.returncode == 1:
            return "分离 HEAD"
        if 回执.returncode:
            raise 取证错误(f"git {参数[0]} 退出码 {回执.returncode}")
        return 回执.stdout.strip()

    def 工作区(self, 派活号, worker, 主机, 有创建记录):
        标识 = 字符串(worker.get("worktreeId"))
        if 主机 != "local":
            return None, {"说明": 取不到(f"工作区位于远端 {主机}，本机不能读取其 Git")}
        if not 标识:
            return None, {"说明": 取不到("Orca 未记录工作区 ID")}
        文件夹 = False
        if "::" in 标识:
            路径值 = 字符串(标识.split("::", 1)[1])
        else:
            回执 = self.查询(f"{派活号} 工作区", "worktree", "show", "--worktree", 标识)
            工作区 = 对象(回执.get("worktree"))
            路径值 = 字符串(工作区.get("path"))
            文件夹 = 标识.startswith("folder:") and not 对象(工作区.get("git")).get("head")
        if not 路径值 or not Path(路径值).is_absolute():
            return None, {"说明": 取不到("Orca 未提供可读取的本机工作区路径")}
        路径 = Path(路径值)
        try:
            路径.stat()
        except (FileNotFoundError, NotADirectoryError):
            return None, {"说明": "工作区已不在"}
        except OSError as exc:
            return None, {"说明": 取不到(f"工作区无法访问（{type(exc).__name__}）")}
        if 文件夹:
            return None, {"说明": 取不到("Orca 工作区是普通文件夹，未记录 Git 仓库")}
        try:
            git目录 = Path(self.git(路径, "rev-parse", "--absolute-git-dir"))
            根目录 = Path(self.git(路径, "rev-parse", "--show-toplevel"))
            if 路径.resolve() != 根目录.resolve():
                raise 取证错误("该路径不是 Git 工作区根目录")
        except (取证错误, OSError) as exc:
            return None, {"说明": 取不到(exc)}

        结果 = {}
        for 字段, 参数 in (
            ("分支", ("symbolic-ref", "--quiet", "--short", "HEAD")),
            ("HEAD", ("rev-parse", "HEAD")),
            ("未提交行数", ("status", "--porcelain")),
        ):
            try:
                值 = self.git(路径, *参数, 允许分离=字段 == "分支")
                结果[字段] = len(值.splitlines()) if 字段 == "未提交行数" else 值
            except 取证错误 as exc:
                结果[字段] = 取不到(exc)
        行数 = 结果["未提交行数"]
        结果["有未提交改动"] = bool(行数) if isinstance(行数, int) else 行数

        基线 = 字符串(对象(worker.get("startOptions")).get("baseBranch"))
        try:
            if not 基线 or not 提交号.fullmatch(基线):
                if not 有创建记录:
                    raise 取证错误("Orca 未记录基线提交，也未查到工作区创建记录")
                reflog = self.git(路径, "reflog", "show", "--format=%H:%gs", "HEAD").splitlines()
                基线, _, 标记 = reflog[-1].partition(":") if reflog else ("", "", "")
                if not 提交号.fullmatch(基线) or 标记:
                    raise 取证错误("工作区 reflog 无法确认创建时的提交")
            结果["基线"] = 基线
            结果["提交数"] = int(self.git(路径, "rev-list", "--count", f"{基线}..HEAD"))
        except (取证错误, ValueError) as exc:
            结果["提交数"] = 取不到(exc if isinstance(exc, 取证错误) else "Git 提交数不是整数")
        return git目录, 结果

    def 交付(self, git目录, 任务, 主机):
        if not isinstance(任务, str) or not 任务号.fullmatch(任务):
            return {"存在": None, "说明": 取不到("Orca 未记录任务 ID")}
        if 主机 != "local":
            return {"存在": None, "说明": 取不到("交付目录位于远端")}
        if git目录 is None:
            # 工作区删除或本身是文件夹时，当前仓库可能仍有该任务的交付。
            try:
                git目录 = Path(self.git(Path.cwd(), "rev-parse", "--absolute-git-dir"))
            except 取证错误:
                return {"存在": None, "说明": 取不到("工作区与当前目录都未提供可读的 Git 目录")}
        路径 = git目录 / "交付" / f"{任务}.md"
        try:
            结果 = {"存在": True, "路径": str(路径)}
            with 路径.open(encoding="utf-8-sig") as 文件:
                for 行 in 文件:
                    字段 = re.match(r"^\s*(?:[-*]\s+)?\**(门禁|全量)\**\s*[：:]\s*\**(.*?)\s*$", 行)
                    if 字段:
                        名称, 值 = 字段.groups()
                        结果.setdefault(名称, 值.strip("*").strip())
                    if "门禁" in 结果 and "全量" in 结果:
                        break
            for 名称 in ("门禁", "全量"):
                结果.setdefault(名称, 取不到(f"交付文件未写{名称}"))
            return 结果
        except FileNotFoundError:
            return {"存在": False, "路径": str(路径)}
        except (OSError, UnicodeError) as exc:
            return {"存在": None, "说明": 取不到(f"交付文件无法读取（{type(exc).__name__}）")}

    def 会话文件(self, Orca会话号, agent, 线索):
        for 查询词 in dict.fromkeys((线索, Orca会话号)):
            if not 查询词:
                continue
            参数 = ["search", 查询词, "--limit", "100"]
            if agent in ("claude", "codex"):
                参数 += ["--agent", agent]
            try:
                页面 = self.orca(*参数)
            except 取证错误 as exc:
                raise 取证错误(f"会话检索失败（{exc}）") from exc
            候选 = set()
            已读游标 = set()
            while True:
                for 命中 in 行列表(页面.get("hits")):
                    原生号 = 字符串(命中.get("sessionId"))
                    来源 = 对象(命中.get("source"))
                    文件 = 字符串(来源.get("filePath"))
                    宿主 = 命中.get("agent")
                    结构化 = 对象(命中.get("structuredSession")).get("sessionId")
                    if Orca会话号 not in (结构化, 原生号) or not 原生号 or not 文件:
                        continue
                    if 宿主 in ("claude", "codex") and (agent is None or 宿主 == agent):
                        if 来源.get("presence") == "present" and Path(文件).is_absolute():
                            候选.add((宿主, 原生号, 文件))
                游标 = 字符串(对象(页面.get("page")).get("nextCursor"))
                if not 游标:
                    break
                if 游标 in 已读游标:
                    raise 取证错误("Orca 会话检索返回重复的分页游标")
                已读游标.add(游标)
                页面 = self.orca(*参数, "--cursor", 游标)
            if len(候选) == 1:
                return 候选.pop()
            if 候选:
                raise 取证错误("Orca 会话号匹配到多份原生日志")
        raise 取证错误("Orca 索引未给出与该会话号精确对应的本机日志")

    def 会话证据(self, Orca会话号: str | None, agent=None, 线索=None) -> tuple[会话日志 | None, str | None]:
        if not Orca会话号:
            return None, "Orca 未记录会话号"
        if Orca会话号 in self.会话:
            return self.会话[Orca会话号], None
        try:
            宿主, 原生号, 文件 = self.会话文件(Orca会话号, agent, 线索)
            日志 = 统计会话(Path(文件), 宿主, 原生号)
            日志["用量"]["会话号"] = 原生号
            日志["用量"]["Agent"] = 宿主
        except 取证错误 as exc:
            return None, str(exc)
        self.会话[Orca会话号] = 日志
        return 日志, None

    def 速度档(self, 派活号, 主机):
        try:
            if not self.speed_script.is_file():
                return "未核对（缺速度档脚本）"
            回执 = self.运行([sys.executable, "-B", "-X", "utf8", str(self.speed_script), "--dispatch", 派活号])
        except (取证错误, OSError) as exc:
            return f"未核对（速度档脚本无法执行，{type(exc).__name__}）"
        输出 = 回执.stdout.strip()
        if 主机 != "local":
            return f"未核对（{主机} 的原生日志在远端；本机速度档脚本：{输出 or '无结果'}）"
        if 输出 and 回执.returncode in (0, 1):
            return 输出
        if 输出:
            return f"未核对（{输出}）"
        return f"未核对（速度档脚本无结果，退出码 {回执.returncode}）"

    def 任务(self, run, task, host):
        if not run or not task or host != "local":
            return {}
        if run not in self.任务表:
            来源 = self.查询(f"{run} 任务列表", "orchestration", "task-list", "--run", run)
            self.任务表[run] = {行.get("id"): 行 for 行 in 行列表(来源.get("tasks"))}
        return self.任务表[run].get(task, {})

    def 派活记录(self, 事项, 事件, 工作):
        事项标识 = 事项.get("uid")
        链接表 = {}
        for 链接 in 行列表(事项.get("links")):
            if 链接.get("kind") != "dispatch" or not 字符串(链接.get("ref")):
                continue
            锚点 = 链接["ref"].removeprefix("dispatch:")
            最新 = 字符串(链接.get("latest"))
            链接表.setdefault(锚点, {"host": 链接.get("host")})
            链接表[最新 or 锚点] = 链接
        for 事件项 in 事件:
            if 事件项.get("kind") == "linked":
                for 引用 in 引用列表(对象(事件项.get("data")).get("links")):
                    if 引用.startswith("dispatch:"):
                        链接表.setdefault(引用.removeprefix("dispatch:"), {})
        待查 = deque(链接表)
        记录, 已查 = {}, set()
        while 待查:
            派活号 = 待查.popleft()
            if 派活号 in 已查:
                continue
            已查.add(派活号)
            链接 = 链接表.get(派活号, {})
            工作项 = 工作.get(派活号, {})
            主机 = 主机名(链接.get("host")) or 主机名(工作项.get("server")) or "local"
            详情 = self.查询(f"{派活号} worker", "orchestration", "worker-show", "--dispatch", 派活号, "--full", 主机=主机)
            派活 = 对象(详情.get("dispatch"))
            worker = 对象(详情.get("worker"))
            task = 字符串(派活.get("taskId") or 派活.get("task_id"))
            上下文 = {}
            任务最新派活 = None
            if task:
                回执 = self.查询(f"{派活号} 派活上下文", "orchestration", "dispatch-show", "--task", task, 主机=主机)
                上下文 = 对象(回执.get("dispatch"))
                if 上下文.get("id") != 派活号:
                    任务最新派活 = 字符串(上下文.get("id"))
                    上下文 = {}
            归属 = 上下文.get("origin_ref")
            if 派活号 not in 链接表 and 归属 and 归属 != f"bot-item:{事项标识}":
                continue
            if 派活号 not in 链接表 and not 派活:
                continue
            重试 = 字符串(派活.get("retryOfDispatchId") or 上下文.get("retry_of_dispatch_id"))
            续派 = 字符串(派活.get("followUpOf") or 上下文.get("follow_up_of_dispatch_id"))
            移交 = 字符串(详情.get("handedOnTo"))
            任务行 = self.任务(派活.get("runId"), task, 主机)
            当前派活 = 字符串(任务行.get("dispatchId"))
            待查.extend(值 for 值 in (重试, 续派, 移交, 当前派活, 任务最新派活) if 值 and 值 not in 已查)
            记录[派活号] = 派活详情(链接, 工作项, 主机, 派活, worker, task, 上下文, 任务行, 重试, 续派)
        return 记录

    def worker证据(self, 派活号, 记录: 派活详情, 已知工作区):
        链接, 工作项, 派活, worker = 记录.链接, 记录.工作项, 记录.派活, 记录.worker
        主机, task = 记录.主机, 记录.任务号
        启动 = 对象(worker.get("startOptions"))
        launch = 对象(启动.get("launch"))
        请求 = 对象(launch.get("requested"))
        生效 = 对象(launch.get("effective"))
        agent = 生效.get("agent") or 启动.get("agent") or 工作项.get("agent")
        开始 = 时间(链接.get("startedAt") or 派活.get("dispatchedAt") or 工作项.get("startedAt"))
        结束 = 时间(链接.get("settledAt") or 派活.get("completedAt"))
        状态 = 字符串(派活.get("status") or 链接.get("state") or 工作项.get("state")) or ""
        会话号 = 记录.上下文.get("assignee_orca_session_id") or next((
            效果.get("sessionId") for 效果 in 行列表(worker.get("effects"))
            if 效果.get("kind") == "terminal" and 效果.get("role") == "agent" and 效果.get("sessionId")
        ), None)
        if 主机 == "local":
            日志, 缺因 = self.会话证据(会话号, agent, 派活号)
        else:
            日志, 缺因 = None, "原生日志位于远端"
        启动值 = "未传" if "requested" in launch else 取不到("Orca 未记录启动请求")
        模型 = {
            "请求模型": 请求.get("model") or 启动值, "请求推理档": 请求.get("effort") or 启动值,
            "实际模型": 实际值(日志, 缺因, "模型", 开始, 结束),
            "实际推理档": 实际值(日志, 缺因, "推理档", 开始, 结束),
        }
        if agent == "codex":
            模型["速度档"] = self.速度档(派活号, 主机)
        有创建记录 = (主机, 字符串(worker.get("worktreeId"))) in 已知工作区
        git目录, 候选 = self.工作区(派活号, worker, 主机, 有创建记录)
        墙钟结束 = 结束 or (datetime.now(timezone.utc) if 状态 in ("dispatched", "working", "ready") else None)
        墙钟 = int((墙钟结束 - 开始).total_seconds()) if 开始 and 墙钟结束 and 墙钟结束 >= 开始 else None
        return {
            "派活号": 派活号, "任务号": task, "重试自": 记录.重试, "续派自": 记录.续派,
            "标题": 记录.任务.get("title") or 工作项.get("title") or 链接.get("title") or 取不到("Orca 未记录标题"),
            "Agent": agent or 取不到("Orca 未记录 agent"),
            "状态": 派活状态.get(状态, 状态) or 取不到("Orca 未记录状态"),
            "开始": 时间文本(开始) or 取不到("Orca 未记录开始时间"),
            "结束": 时间文本(结束) or ("进行中" if 墙钟结束 else 取不到("Orca 未记录结束时间")),
            "墙钟秒": 墙钟 if 墙钟 is not None else 取不到("缺可核对的起止时间"),
            "模型与档位": 模型, "候选提交": 候选, "证据覆盖": self.交付(git目录, task, 主机),
            "会话用量": 日志["用量"] if 日志 else {"说明": f"未统计（{缺因}）"},
        }

    def 汇总(self, 事项, 事件, 首批评论):
        owner = 对象(事项.get("owner"))
        工作参数 = ["--bot", owner["name"]] if 字符串(owner.get("name")) else []
        工作 = self.查询("bot 工作列表", "bot", "work", "list", *工作参数)
        工作表 = {行.get("dispatchId"): 行 for 行 in 行列表(工作.get("items"))}
        记录表 = self.派活记录(事项, 事件, 工作表)
        已知工作区 = set()
        for 记录 in 记录表.values():
            标识 = 字符串(记录.worker.get("worktreeId"))
            if 标识 and any(
                效果.get("kind") == "worktree" and str(效果.get("action")).startswith("created_")
                for 效果 in 行列表(记录.worker.get("effects"))
            ):
                已知工作区.add((记录.主机, 标识))
        执行者 = {编号: self.worker证据(编号, 记录, 已知工作区) for 编号, 记录 in 记录表.items()}
        返工链, 未成链 = 返工(执行者)
        链接 = 行列表(事项.get("links"))
        文本来源 = [事项.get("description"), 事项.get("doneMeans"), *首批评论]
        链接来源 = []
        自动化链接 = set()
        for 行 in 链接:
            if 行.get("kind") in ("pr", "url"):
                链接来源.extend((行.get("url"), 行.get("ref")))
            if 行.get("kind") == "automation" and 字符串(行.get("ref")):
                自动化链接.add(行["ref"].removeprefix("automation:"))
        for 记录 in 记录表.values():
            工作PR = 记录.工作项.get("pr")
            链接来源.extend((工作PR, 对象(工作PR).get("url")))
        for 行 in 事件:
            数据 = 对象(行.get("data"))
            if 行.get("kind") == "linked":
                for 引用 in 引用列表(数据.get("links")):
                    链接来源.append(引用)
                    if 引用.startswith("automation:"):
                        自动化链接.add(引用.removeprefix("automation:"))
        候选PR = list(dict.fromkeys(地址 for 来源 in [*链接来源, *文本来源] for 地址 in PR链接(来源)))
        编号引用 = list(dict.fromkeys(编号 for 文本 in 文本来源 if isinstance(文本, str) for 编号 in PR编号.findall(文本)))
        状态 = 字符串(事项.get("status")) or ""
        等待 = None
        if 状态 == "waiting":
            等待 = 对象(事项.get("wait")).get("text") or 取不到("Orca 未记录等待说明")
        自动化 = self.查询("自动化", "automations", "list")
        自动化结果 = self.缺项.get("自动化")
        if 自动化结果 is None:
            if isinstance(自动化.get("automations"), list):
                自动化结果 = 关联自动化(行列表(自动化["automations"]), 事项, 候选PR, 自动化链接)
            else:
                自动化结果 = 取不到("Orca 未返回自动化列表")

        主会话线索 = {字符串(对象(事项.get("chat")).get("id")): None}
        for 派活号, 记录 in 记录表.items():
            创建者 = 字符串(记录.上下文.get("creator_orca_session_id"))
            if 创建者 and 记录.主机 == "local":
                主会话线索[创建者] = 派活号
        主会话 = []
        for Orca会话号, 线索 in 主会话线索.items():
            if Orca会话号:
                日志, 原因 = self.会话证据(Orca会话号, 线索=线索)
                用量 = 日志["用量"] if 日志 else {"说明": f"未统计（{原因}）"}
                主会话.append({"Orca会话号": Orca会话号, **用量})
        if not 主会话:
            主会话.append({"说明": "未统计（Orca 未给出事项聊天或发起派活的会话号）"})
        if not isinstance(事项.get("links"), list):
            self.缺项["事项链接"] = 取不到("Orca 未返回事项挂接列表")
        return {
            "事项": {
                "编号": 事项.get("number"), "Bot": owner.get("name") or 取不到("Orca 未记录所属 bot"),
                "标题": 事项.get("title") or 取不到("Orca 未记录标题"),
                "状态": 事项状态.get(状态, 状态) or 取不到("Orca 未记录状态"),
                "完成条件": 事项.get("doneMeans") or 取不到("事项未填写完成条件"),
                "PR链接": 候选PR, "PR编号引用": 编号引用,
            },
            "返工链": 返工链, "未成链": 未成链, "主会话用量": 主会话,
            "下次唤醒": {"等待说明": 等待, "自动化": 自动化结果}, "证据缺项": self.缺项,
        }


def 主机名(值):
    if isinstance(值, str):
        return 值 or None
    主机 = 对象(值)
    return 主机.get("environmentId") or 主机.get("hostId") or 主机.get("name")


def 用量字段(用量, *名称):
    值 = [用量.get(键, 0) for 键 in 名称]
    return tuple(值) if all(type(项) is int and 项 >= 0 for 项 in 值) else None


def 统计会话(路径: Path, agent: str, 原生号: str) -> 会话日志:
    观察: list[tuple[datetime | None, str | None, str | None]] = []
    请求: dict[str, tuple[int, ...]] = {}
    历段 = [0, 0, 0, 0]
    累计 = None
    确认 = False
    残行 = 0
    try:
        with 路径.open(encoding="utf-8-sig") as 文件:
            for 行 in 文件:
                try:
                    记录 = 对象(json.loads(行))
                except ValueError:
                    残行 += bool(行.strip())
                    continue
                时刻 = 时间(记录.get("timestamp"))
                if agent == "claude":
                    if 记录.get("sessionId") != 原生号 or 记录.get("type") != "assistant":
                        continue
                    确认 = True
                    消息 = 对象(记录.get("message"))
                    使用 = 对象(消息.get("usage"))
                    请求号 = 消息.get("id") or 记录.get("requestId") or 记录.get("uuid")
                    字段 = 用量字段(使用, "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
                    if 使用 and 字段 is not None and 请求号:
                        请求[请求号] = 字段
                    观察.append((时刻, 字符串(消息.get("model")), 字符串(记录.get("effort"))))
                else:
                    载荷 = 对象(记录.get("payload"))
                    if 记录.get("type") == "session_meta":
                        确认 = 载荷.get("id") == 原生号
                    if not 确认:
                        continue
                    if 记录.get("type") == "turn_context":
                        观察.append((时刻, 字符串(载荷.get("model")), 字符串(载荷.get("effort"))))
                    if 载荷.get("type") == "token_count":
                        使用 = 对象(对象(载荷.get("info")).get("total_token_usage"))
                        字段 = 用量字段(使用, "input_tokens", "cache_write_input_tokens", "cached_input_tokens", "output_tokens")
                        if 使用 and 字段 is not None and 字段[0] >= 字段[1] + 字段[2]:
                            if 累计 and 字段[0] < 累计[0]:
                                历段 = [总 + 本轮 for 总, 本轮 in zip(历段, 累计)]
                            累计 = 字段
    except (OSError, UnicodeError) as exc:
        raise 取证错误(f"原生日志无法读取（{type(exc).__name__}）") from exc
    if not 确认:
        raise 取证错误("原生日志中的会话号与 Orca 索引不符")
    if agent == "claude" and 请求:
        输入, 写入, 读取, 输出 = map(sum, zip(*请求.values()))
    elif agent == "codex" and 累计:
        输入, 写入, 读取, 输出 = (总 + 本轮 for 总, 本轮 in zip(历段, 累计))
        输入 -= 写入 + 读取
    else:
        return {"观察": 观察, "用量": {"说明": "未统计（原生日志未记录可核对的用量）"}}
    用量 = {"输入": 输入, "缓存写": 写入, "缓存读": 读取, "输出": 输出, "合计": 输入 + 写入 + 读取 + 输出}
    if 残行:
        用量["说明"] = f"统计可能不完整（跳过 {残行} 行无效 JSON）"
    return {"观察": 观察, "用量": 用量}


def 实际值(日志, 问题, 字段, 开始, 结束):
    if 日志 is None:
        return f"未核对（{问题}）"
    位置 = 1 if 字段 == "模型" else 2
    值 = list(dict.fromkeys(
        行[位置] for 行 in 日志["观察"]
        if 行[0] and (开始 is None or 行[0] >= 开始) and (结束 is None or 行[0] <= 结束) and 行[位置]
    ))
    if 字段 == "模型":
        别名 = [项 for 项 in 值 if 项.startswith("group/")]
        值 = [项 for 项 in 值 if 项 not in 别名 and not 项.startswith("<")]
        if 别名:
            说明 = f"未核对（会话只记录路由组 {', '.join(别名)} 的组名，缺实际落点）"
            return [*值, 说明] if 值 else 说明
    return 值 or f"未核对（该轮会话无{字段}记录）"


def 返工(记录):
    顺序 = sorted(记录, key=lambda 号: (str(记录[号]["开始"]), 号))
    后续 = defaultdict(list)
    前序 = {}
    for 号 in 顺序:
        行 = 记录[号]
        上轮 = 行["续派自"] or 行["重试自"]
        if 上轮 in 记录 and 上轮 != 号:
            前序[号] = 上轮
            后续[上轮].append(号)
    链, 已列 = [], set()
    for 号 in 顺序:
        if 号 in 前序 or not 后续[号]:
            continue
        一链 = []
        待列 = deque([(号, 1)])
        while 待列:
            当前, 轮 = 待列.popleft()
            已列.add(当前)
            一链.append({"轮次": 轮, **记录[当前]})
            待列.extend((下一轮, 轮 + 1) for 下一轮 in 后续[当前])
        链.append(一链)
    return 链, [记录[号] for 号 in 顺序 if 号 not in 已列]


def 一行(值):
    if isinstance(值, list):
        值 = "、".join(map(str, 值))
    return " ".join(str(值).splitlines())


def 用量文本(值):
    if "合计" not in 值:
        return 值["说明"]
    明细 = " / ".join(f"{键} {值[键]:,}" for 键 in ("合计", "输入", "缓存写", "缓存读", "输出"))
    return f"{值['会话号']} {明细}" + (f"，{值['说明']}" if "说明" in 值 else "")


def worker文本(行):
    模型, 提交, 交付 = (行[键] for 键 in ("模型与档位", "候选提交", "证据覆盖"))
    请求 = f"请求 {模型['请求模型']}/{模型['请求推理档']}"
    实际 = f"实际 {一行(模型['实际模型'])}/{一行(模型['实际推理档'])}"
    速度 = f"，速度档 {模型['速度档']}" if "速度档" in 模型 else ""
    Git = 提交.get("说明") or (
        f"{提交['分支']} @{提交['HEAD']}，相对 {提交.get('基线', '基线')} {提交['提交数']}，未提交 {提交['未提交行数']} 行"
    )
    交付文案 = 交付.get("说明") or (
        f"已找到（门禁 {交付['门禁']}；全量 {交付['全量']}）" if 交付["存在"] else "无交付文件"
    )
    轮次 = f"第 {行['轮次']} 轮 " if "轮次" in 行 else ""
    关系 = " ".join(f"{键} {行[键]}" for 键 in ("重试自", "续派自") if 行[键])
    墙钟 = 行["墙钟秒"]
    墙钟 = f"{墙钟} 秒" if isinstance(墙钟, int) else 墙钟
    return (
        f"{轮次}{行['派活号']} {行['标题']}（{行['Agent']}，{行['状态']}） {关系} | "
        f"{行['开始']} 至 {行['结束']}，墙钟 {墙钟} | {请求}，{实际}{速度} | "
        f"候选 {Git} | 交付 {交付文案} | 整会话 token {用量文本(行['会话用量'])}"
    )


def 文本报告(报告):
    事项 = 报告["事项"]
    唤醒 = 报告["下次唤醒"]
    自动化 = 唤醒["自动化"]
    if isinstance(自动化, list):
        自动化 = "；".join(
            f"{行['名称']}（{行['编号']}，{行['匹配依据']}，启用 {行['启用']}，"
            f"计划 {行['计划时间'] or 行['周期'] or '无'}）" for 行 in 自动化
        ) or "未找到可匹配的自动化"
    PR文案 = 一行(事项["PR链接"]) or "未找到相关链接"
    if not 事项["PR链接"] and 事项["PR编号引用"]:
        编号 = "、".join(f"#{值}" for 值 in 事项["PR编号引用"])
        PR文案 = 取不到(f"事项只给出了 PR 编号 {编号}")
    行列表 = [
        f"事项 #{事项['编号']} {事项['标题']}（{事项['Bot']} · {事项['状态']}）",
        f"完成条件：{事项['完成条件']}", f"PR：{PR文案}",
        f"等待说明：{唤醒['等待说明'] or '当前没有等待条件'}", f"自动化：{自动化}",
    ]
    分页 = 报告["事件分页"]
    缺页 = "、".join(分页["缺证原因"])
    行列表.append(f"事件分页：{分页['状态']}，{分页['页数']} 页、{分页['事件数']} 条" + (f"（{缺页}）" if 缺页 else ""))
    回查 = 报告["回查证据"]
    约定 = 回查["约定"]
    有回填 = sum(行["状态"] == "有回填" for 行 in 约定)
    未知 = sum(行["状态"] == "未知" for 行 in 约定)
    未知结果 = sum(结果["结果"] == "未知" for 行 in 约定 for 结果 in 行["结果事件"])
    待查约定 = sum(行["状态"] == "待核实" for 行 in 约定)
    行列表.append(
        f"回查：约定 {len(约定)} 条，有回填 {有回填}，未知 {未知}，待核实 {待查约定}，"
        f"结果标为未知 {未知结果} 次，待核实标记 {len(回查['待核实'])} 条；"
        f"平台等待结束 {len(回查['等待结束'])} 条，预检 {回查['预检']['状态']}。{回查['人工复核']}"
    )
    for 编号, 链 in enumerate(报告["返工链"], 1):
        行列表.append(f"返工链 {编号}")
        行列表.extend(worker文本(行) for 行 in 链)
    if 报告["未成链"]:
        行列表.append("未成链的 worker")
        行列表.extend(worker文本(行) for 行 in 报告["未成链"])
    if not 报告["返工链"] and not 报告["未成链"]:
        if 分页["状态"] == "完整":
            行列表.append("事项没有可查到的 worker")
        else:
            行列表.append("已读记录未见 worker，接手情况待核实")
    行列表.extend(f"主会话 token {行.get('Orca会话号', '')}：{用量文本(行)}" for 行 in 报告["主会话用量"])
    if 报告["证据缺项"]:
        行列表.append("证据缺项：" + "；".join(f"{键} {值}" for 键, 值 in 报告["证据缺项"].items()))
    分行 = [一行(行) for 行 in 行列表]
    return "\n".join([*分行[:39], " ｜ ".join(分行[39:])] if len(分行) > 40 else 分行)


def main(argv=None, *, execute=执行命令, speed_script=None):
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="按 Orca 事项号只读取证")
    parser.add_argument("事项号", type=int)
    parser.add_argument("--bot", metavar="名称", help="核对事项所属的 bot，默认使用事项返回的归属")
    parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    参数 = parser.parse_args(argv)
    查询器 = 取证(execute, speed_script or Path(__file__).with_name("Codex速度档.py"))
    try:
        回执 = 查询器.orca("bot", "item", "show", str(参数.事项号))
        事项 = 对象(回执.get("item"))
    except 取证错误 as exc:
        退出码 = 2
        if exc.代码 == "not_found":
            报告 = {"错误": f"事项不存在（#{参数.事项号}）"}
        elif exc.代码 == "命令不存在":
            报告 = {"错误": "找不到 orca 命令，v4 需要 Orca"}
        else:
            报告 = {"事项": 取不到(exc)}
    else:
        所属bot = 字符串(对象(事项.get("owner")).get("name"))
        if not 事项:
            报告, 退出码 = {"事项": 取不到("Orca 未返回事项对象")}, 2
        elif 参数.bot and 所属bot and 参数.bot != 所属bot:
            报告, 退出码 = {"错误": f"事项不存在（{参数.bot} 没有事项 #{参数.事项号}）"}, 2
        elif "number" in 事项 and 事项["number"] != 参数.事项号:
            报告, 退出码 = {"事项": 取不到("Orca 返回的事项编号不符")}, 2
        else:
            归属已核对 = not 参数.bot or bool(所属bot)
            if not 归属已核对:
                查询器.缺项["所属 bot"] = 取不到(f"Orca 未返回所属 bot，无法核对 {参数.bot}")
            事件, 分页 = 查询器.事项事件(参数.事项号, 回执, 归属已核对)
            # 旧报告从首批普通评论提取 PR 引用。新评论只投影回查证据。
            冲突事件号 = set(分页["冲突事件号"])
            首批评论 = [
                对象(行.get("data")).get("text") for 行 in 行列表(回执.get("events"))
                if 行.get("kind") == "commented" and not 评论标记(行)[0]
                and (not 是事件号(行.get("id")) or 行["id"] not in 冲突事件号)
            ]
            报告 = 查询器.汇总(事项, 事件, 首批评论)
            报告["事件分页"] = 分页
            报告["回查证据"] = 整理回查证据(事项, 事件, 分页, 归属已核对)
            退出码 = 0
    if 参数.json:
        print(json.dumps(报告, ensure_ascii=False, indent=2))
    elif "错误" in 报告:
        print(报告["错误"], file=sys.stderr)
    elif not isinstance(报告["事项"], dict):
        print(f"事项：{报告['事项']}")
    else:
        print(文本报告(报告))
    return 退出码


if __name__ == "__main__":
    raise SystemExit(main())
