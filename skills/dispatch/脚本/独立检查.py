"""本机 Orca 独立检查：退出 1 跳过，2 检查失败；只在项目预检通过时返回 0。"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime

from typing import Any

from 事项取证 import (取证, 取证错误, 对象, 字符串, 执行命令, 整理回查证据, 事项身份,
                  派工引用, 是事件号)

宽限毫秒 = 5 * 60 * 1000


@dataclass(frozen=True)
class 目标:
    事项: int
    标识: str
    所属: str
    来源: str
    类型: str
    起点: int

    def 摘要(self, 现在: int) -> dict[str, str | int]:
        return {"事项": self.事项, "来源": self.来源, "类型": self.类型, "延迟秒": (现在 - self.起点) // 1000}


def 本机命令(命令):
    程序 = os.environ.get("ORCA_CLI_COMMAND") or ("orca-dev" if os.environ.get("ORCA_DEV_REPO_ROOT") else
                                           "orca-ide" if sys.platform.startswith("linux") else "orca")
    return 执行命令([程序, *命令[1:]])


def 在途(查询器, 名称):
    游标集, 已见 = set(), set()
    参数 = ["bot", "item", "list", "--bot", 名称, "--limit", "100"]
    所属 = None
    for _ in range(100):
        页 = 查询器.orca(*参数)
        当前 = 字符串(页.get("botId"))
        if not 当前 or 页.get("botName") != 名称 or (所属 and 当前 != 所属) or not isinstance(页.get("items"), list):
            raise 取证错误("事项列表归属或格式异常")
        所属 = 当前
        for 行 in 页["items"]:
            编号, 标识, 主人 = 事项身份(对象(行))
            if type(编号) is not int or 编号 <= 0 or not 标识 or 主人 != 所属 or 编号 in 已见:
                raise 取证错误("事项身份缺失或列表发生变化")
            已见.add(编号)
            if 行.get("status") != "planned":
                yield 编号, 标识, 所属
        游标 = 页.get("nextCursor")
        if 游标 is None:
            return
        if not 字符串(游标) or 游标 in 游标集 or not 页["items"]:
            raise 取证错误("事项列表分页异常")
        游标集.add(游标)
        参数 = [*参数[:7], "--cursor", 游标]
    raise 取证错误("事项列表超过分页上限")


def 读取(查询器, 身份):
    首批 = 查询器.orca("bot", "item", "show", str(身份[0]))
    事项 = 对象(首批.get("item"))
    if 事项身份(事项) != 身份 or not 是事件号(事项.get("lastEventId")):
        raise 取证错误("事项归属或末事件无法核实")
    事件, 分页 = 查询器.事项事件(身份[0], 首批, True)
    if 分页["状态"] != "完整":
        raise 取证错误("事项事件不完整")
    回查 = 整理回查证据(事项, 事件, 分页, True)
    return 事项, 事件, 回查


def 毫秒(时刻):
    if isinstance(时刻, str):
        try:
            日期 = datetime.fromisoformat(时刻)
            if 日期.tzinfo:
                return int(日期.timestamp() * 1000)
        except (ValueError, OverflowError, OSError):
            pass
    return None


def 未解(回查, 来源: str) -> bool:
    # 能定位到另一项约定的缺口不连坐。无法归属的异常标记仍需人工核对。
    return any(行["约定事件号"] in {None, 来源} for 行 in 回查["待核实"])


def 发现(记录, 现在: int, *, 忽略本次登记: str | None = None) -> list[目标]:
    事项, _, 回查 = 记录
    if 事项.get("status") not in {"in_progress", "needs_you", "waiting"}:
        return []
    已处置 = {行["来源"] for 行 in 回查["处置"] if 行["事件号"] != 忽略本次登记}
    候选: dict[str, 目标] = {}

    def 加入(来源: str, 类型: str, 起点, 宽限: int = 0):
        if 来源 not in 已处置 and type(起点) is int and 0 < 起点 <= 现在 - 宽限:
            候选[来源] = 目标(事项["number"], 事项["uid"], 事项["owner"]["botId"], 来源, 类型, 起点)

    for 约 in 回查["约定"]:
        if not 约["原生等待有效"] and not 约["结果事件"] and 约["状态"] != "待核实":
            加入(约["事件号"], "约定未回填", 毫秒(约["起算时间"]), 宽限毫秒)
    for 行 in 回查["异常"]:
        加入(行["事件号"], 行["原因"], 毫秒(行["时间"]))
    # 失败只是一条调查线索。停止、取消、失联和长时间无更新都不证明意外退出。
    链接 = 事项.get("links")
    if not isinstance(链接, list) or not all(isinstance(行, dict) for 行 in 链接):
        raise 取证错误("执行者链接缺失")
    for 行 in 链接:
        if 行.get("kind") == "dispatch" and 行.get("state") == "failed":
            派工 = (字符串(行.get("ref")) or "").removeprefix("dispatch:")
            if 派工引用.fullmatch(派工):
                加入(派工, "派工失败", 行.get("settledAt"))
    return list(候选.values())


@dataclass(frozen=True, kw_only=True)
class 现场:
    """项目按本地证据逐项核实。原执行指回查人或中断的执行者，不是被查业务。"""
    目标项: 目标
    原号已核实: bool = False
    只读已授权: bool = False
    无人接手: bool = False
    原执行已停: bool = False
    平台未恢复中: bool = False
    窗口有效: bool = False
    未暂停或交还: bool = False
    普通档已核实: bool = False
    允许主会话接续: bool = False


def 允许(查询器, 项: 目标, 核实, *, 接续=False) -> bool:
    if 核实 is None:
        raise 取证错误("项目未提供核实入口")
    if 项.类型 == "派工失败":
        原 = 查询器.orca("orchestration", "worker-show", "--dispatch", 项.来源)
        if (原.get("dispatchId") != 项.来源 or 原.get("state") != "failed"
                or 原.get("stage") != "settled" or 原.get("liveness") != "exited"
                or 原.get("waitingOnHuman") is True):
            return False
    当前 = 核实(项)
    if not isinstance(当前, 现场) or 当前.目标项 != 项:
        raise 取证错误("核实对象不匹配")
    return all(值 is True for 值 in (
        当前.原号已核实, 当前.只读已授权, 当前.无人接手, 当前.原执行已停,
        当前.平台未恢复中, 当前.窗口有效, 当前.未暂停或交还, 当前.普通档已核实,
        当前.允许主会话接续 if 接续 else True,
    ))


def 扫描(名称, *, execute=本机命令, now=None, 核实=None, 预检=False):
    """只读。仅在完整扫描成功后交出可复核的目标，预检结果本身不授权执行。"""
    现在 = int(time.time() * 1000) if now is None else now
    查询器 = 取证(execute, None)
    候选, 放行 = [], []
    计数 = 缺证 = 待核 = 0
    for 身份 in 在途(查询器, 名称):
        记录 = 读取(查询器, 身份)
        计数 += 1
        回查 = 记录[2]
        待核 += len(回查["补查待核"])
        不能判定 = bool(回查["待核实"]) or any(约["状态"] == "待核实" for 约 in 回查["约定"])
        缺证 += int(不能判定)
        for 项 in 发现(记录, 现在):
            候选.append(项.摘要(现在))
            if 预检 and not 未解(回查, 项.来源) and 允许(查询器, 项, 核实):
                放行.append(项)
    return {"检查时间": 现在, "已查事项": 计数, "待核实事项": 缺证,
            "补查待核数": 待核, "候选": 候选, "放行数": len(放行)}, 放行


def 登记(查询器, 项: 目标, 动作: str) -> str:
    # 只追加本 bot 的短回执。用原事项事件顺序裁定，不覆盖状态、等待说明或待答问题。
    文本 = "回查处置 " + json.dumps({"来源": 项.来源, "动作": 动作}, ensure_ascii=False)
    回执 = 查询器.orca("bot", "item", "comment", str(项.事项), "--text", 文本)
    号 = 回执.get("eventId")
    if not 是事件号(号) or 事项身份(对象(回执.get("item"))) != (项.事项, 项.标识, 项.所属):
        raise 取证错误("登记未确认")
    return 号


def 本次处置(记录, 项: 目标):
    return [行 for 行 in 记录[2]["处置"] if 行["来源"] == 项.来源]


def 核对回填(记录, 项: 目标, 登记号: str, 回填号: str, 接续号=None):
    事项, _, 回查 = 记录
    if (事项.get("status") not in {"in_progress", "needs_you", "waiting"} or 未解(回查, 项.来源)
            or not 是事件号(回填号) or int(回填号[1:]) <= int(登记号[1:])):
        return None
    处置 = 本次处置(记录, 项)
    预期 = [("补查", 登记号)]
    if 接续号:
        预期.append(("接续", 接续号))
    if [(行["动作"], 行["事件号"]) for 行 in 处置 if 行["动作"] != "已核实"] != 预期:
        return None
    if 项.类型 == "约定未回填":
        for 约 in 回查["约定"]:
            if 约["事件号"] == 项.来源 and 约["状态"] != "待核实":
                结果 = 约["结果事件"]
                if len(结果) == 1 and 结果[0]["事件号"] == 回填号:
                    return 结果[0]["结果"]
    else:
        核查 = [行 for 行 in 处置 if 行["动作"] == "已核实"]
        if len(核查) == 1 and 核查[0]["事件号"] == 回填号 and 核查[0]["依据可定位"]:
            return 核查[0]["结果"]
    return None


def 补查一次(项: 目标, *, 核实, 查原号, 请求接续=None, execute=本机命令, 时钟=None) -> str:
    """仅供已选用补查的项目调用。项目只读查原号、回填原事项并返回回填事件号。

    登记消耗本次机会，未知时不重试。请求只是通知原主会话，返回 True 仅表示请求已确认。
    """
    查询器 = 取证(execute, None)
    身份 = (项.事项, 项.标识, 项.所属)
    当前毫秒 = 时钟 or (lambda: int(time.time() * 1000))
    try:
        记录 = 读取(查询器, 身份)
        if 未解(记录[2], 项.来源) or 项 not in 发现(记录, 当前毫秒()):
            return "已失效或已有处理"
        if not 允许(查询器, 项, 核实):
            return "复核未通过"
        登记号 = 登记(查询器, 项, "补查")
        记录 = 读取(查询器, 身份)
        处置 = 本次处置(记录, 项)
        # 两个会话同时进入时，只认本次新写且读回唯一的登记；相互冲突宁可都不做。
        if (len(处置) != 1 or 处置[0]["事件号"] != 登记号 or 处置[0]["动作"] != "补查"
                or 未解(记录[2], 项.来源) or 项 not in 发现(记录, 当前毫秒(), 忽略本次登记=登记号)
                or not 允许(查询器, 项, 核实)):
            return "复核未通过"
        回填号 = 查原号(项)
        记录 = 读取(查询器, 身份)
        结果 = 核对回填(记录, 项, 登记号, 回填号)
        if 结果 not in {"成功", "失败"}:
            return "仍在运行，核对下次安排" if 结果 == "运行中" else "结果未知，人工核对原事项"
        if 请求接续 is None or not 允许(查询器, 项, 核实, 接续=True):
            return "仅回填，需人工接手"
        接续号 = 登记(查询器, 项, "接续")
        记录 = 读取(查询器, 身份)
        if (核对回填(记录, 项, 登记号, 回填号, 接续号) != 结果
                or not 允许(查询器, 项, 核实, 接续=True)):
            return "接续复核未通过"
        return "已请求接续" if 请求接续(项, 回填号) is True else "接续请求未确认，不重发"
    except Exception:
        # 包括平台已写入但回执丢失、回填后读取失败；绝不再次调用业务入口。
        return "结果未知，人工核对原事项"


def main(argv=None, *, execute=本机命令, now=None, 核实=None):
    解析器 = argparse.ArgumentParser(description=__doc__, allow_abbrev=False, add_help=False)
    解析器.add_argument("--模式", choices=("关闭", "观察", "预检"), default="关闭")
    解析器.add_argument("--bot")
    解析器.add_argument("--help", "-h", action="store_true")
    参数 = 解析器.parse_args(argv)
    if 参数.help:
        解析器.print_help()
        return 1  # 帮助命令也不能放行模型
    报告: dict[str, Any] = {"模式": 参数.模式, "放行数": 0}
    码 = 1
    if 参数.模式 != "关闭":
        if not 字符串(参数.bot):
            解析器.error("启用检查须明确 --bot")
        try:
            统计, 放行 = 扫描(参数.bot, execute=execute, now=now, 核实=核实, 预检=参数.模式 == "预检")
            报告.update(统计)
            if 放行:
                码 = 0
        except Exception as exc:
            # 预检失败必须跳过，不能向调度日志转抄项目返回内容。
            报告["错误"] = "本地取证或现场核实失败"
            报告["类别"] = type(exc).__name__
            码 = 2
    print(json.dumps(报告, ensure_ascii=False, separators=(",", ":")))
    return 码


if __name__ == "__main__":
    raise SystemExit(main())
