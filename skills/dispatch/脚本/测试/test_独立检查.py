"""模拟本机 Orca 只读回执；不调用模型、定时计划或外部业务。"""

import json
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import 独立检查 as 检查


到期 = 1700000000000
归属 = {"name": "示例项目", "botId": "bot-A"}


def 评论(序号, 内容, 偏移=0):
    return {"id": f"e{序号}", "kind": "commented", "at": 到期 + 偏移,
            "actor": {"kind": "bot", "botId": "bot-A", "chatId": "聊天甲"}, "data": {"text": 内容}}


def 期限记录():
    return [评论(10, '回查约定 {"步骤":"验收","原号":"job-7","版本":"r3","计划":"timer-1"}', -60000),
            {"id": "e11", "kind": "wait_ended", "actor": {"kind": "orca"}, "at": 到期 + 20000,
             "data": {"id": "timer-1", "ending": {"kind": "deadline", "at": 到期}}}]


class 本机:
    def __init__(self):
        self.事件: list[dict[str, Any]] = 期限记录()
        self.事项: dict[str, Any] = {"number": 101, "uid": "item-A", "owner": 归属, "status": "needs_you",
                   "links": [], "title": "不应输出的事项内容"}
        self.命令 = []

    def __call__(self, 命令):
        assert 命令[-3:] == ["--environment", "local", "--json"]
        参数 = 命令[1:-3]
        self.命令.append(参数)
        项 = {**self.事项, "lastEventId": self.事件[-1]["id"]}
        if 参数[:3] == ["bot", "item", "list"]:
            数据 = {"botId": "bot-A", "botName": "示例项目", "items": [项]}
        elif 参数 == ["bot", "item", "show", "101"]:
            数据 = {"item": 项, "events": self.事件}
        else:
            pytest.fail("出现未获准的调用")
        return subprocess.CompletedProcess(命令, 0, json.dumps({"ok": True, "result": 数据}), "")


def 运行(本地, capsys, *参数, 偏移=300000, **选项):
    码 = 检查.main(["--bot", "示例项目", *参数], execute=本地, now=到期 + 偏移, **选项)
    文本 = capsys.readouterr().out
    assert "不应输出" not in 文本 and "job-7" not in 文本
    return 码, json.loads(文本)


def test_默认关闭且观察只列满宽限的缺口不放行模型(capsys):
    本地 = 本机()
    assert 运行(本地, capsys)[0] == 1 and not 本地.命令
    码, 先 = 运行(本地, capsys, "--模式", "观察", 偏移=299999)
    assert 码 == 1 and 先["候选"] == []
    码, 后 = 运行(本地, capsys, "--模式", "观察")
    assert 码 == 1 and 后["候选"] == [{"事项": 101, "来源": "e10", "类型": "约定未回填", "延迟秒": 300}]
    assert 后["模式"] == "观察" and 后["已查事项"] == 1


def test_计划已消失仍能靠明确时间发现而不能靠事项沉默猜测(capsys):
    本地 = 本机()
    本地.事件 = [评论(10, '回查约定 {"步骤":"验收","原号":"job-7","版本":"r3","到期":"2023-11-14T22:13:20Z"}', -60000)]
    码, 报告 = 运行(本地, capsys, "--模式", "观察", 偏移=1199000)
    assert 码 == 1 and 报告["候选"][0]["延迟秒"] == 1199
    本地.事件 = [评论(11, "等下一次正式发布", -864000000)]
    assert 运行(本地, capsys, "--模式", "观察")[1]["候选"] == []


@pytest.mark.parametrize("结果", ["成功", "失败", "运行中", "未知"])
def test_有回填或明确未知时不重复补查(结果, capsys):
    本地 = 本机()
    本地.事件.append(评论(12, '回查结果 {"约定":"e10","原号":"job-7","版本":"r3","结果":"' + 结果 + '"}'))
    assert not 运行(本地, capsys, "--模式", "观察")[1]["候选"]


def test_无约定时收集异常交回和已失败的派工不把其他终态算停工(capsys):
    本地 = 本机()
    本地.事件 = [评论(11, '回查异常 {"原因":"交回未接手"}')]
    本地.事项["links"] = [{"kind": "dispatch", "ref": f"ctx_{序号:012d}", "state": 状态, "settledAt": 到期}
                           for 序号, 状态 in enumerate(["failed", "completed", "stopped", "lost", "canceled"])]
    码, 报告 = 运行(本地, capsys, "--模式", "观察")
    assert 码 == 1
    assert {(行["来源"], 行["类型"]) for 行 in 报告["候选"]} == {("e11", "交回未接手"), ("ctx_000000000000", "派工失败")}
    本地.事件.append(评论(12, '回查处置 {"来源":"e11","动作":"已接手"}'))
    assert [行["来源"] for 行 in 运行(本地, capsys, "--模式", "观察")[1]["候选"]] == ["ctx_000000000000"]


def test_等待撤销和改期不拿旧期限补查(capsys):
    本地 = 本机()
    本地.事件[-1]["data"]["ending"]["kind"] = "cancelled"
    assert 运行(本地, capsys, "--模式", "观察")[1]["候选"] == []
    本地.事件 = 期限记录() + [评论(12, '回查处置 {"来源":"e10","动作":"改期"}')]
    assert 运行(本地, capsys, "--模式", "观察")[1]["候选"] == []


def 现场(任务: 检查.目标, **覆盖) -> 检查.现场:
    字段 = dict(原号已核实=True, 只读已授权=True, 无人接手=True, 原执行已停=True,
              平台未恢复中=True, 窗口有效=True, 未暂停或交还=True, 普通档已核实=True, 允许主会话接续=True)
    return 检查.现场(目标项=任务, **{**字段, **覆盖})


def test_预检仅允许已核实的候选唤醒而观察不访问项目(capsys):
    本地 = 本机()
    码, 报告 = 运行(本地, capsys, "--模式", "预检")
    assert 码 == 2 and "错误" in 报告
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 核实=现场)
    assert 码 == 0 and 报告["放行数"] == 1
    码, 报告 = 运行(本地, capsys, "--模式", "观察", 核实=lambda _: pytest.fail("观察不该探测项目"))
    assert 码 == 1 and 报告["放行数"] == 0
    本地.事件 = [评论(9, "正常运行")]
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 核实=lambda _: pytest.fail("无事不探测项目"))
    assert 码 == 1 and 报告["候选"] == []


@pytest.mark.parametrize("缺口", ["原号已核实", "只读已授权", "无人接手", "原执行已停", "平台未恢复中",
                            "普通档已核实", "窗口有效", "未暂停或交还"])
def test_任一前提不是明确肯定均不放行(缺口, capsys):
    本地 = 本机()
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 核实=lambda 项: 现场(项, **{缺口: None}))
    assert 码 == 1 and 报告["放行数"] == 0


def test_平台超时和跨项目不能当作空闲(capsys):
    本地 = 本机()
    本地.事项["owner"] = {"botId": "bot-B"}
    assert 运行(本地, capsys, "--模式", "观察")[0] == 2

    def 断开(命令):
        raise subprocess.TimeoutExpired(命令, 20)

    码, 报告 = 运行(断开, capsys, "--模式", "预检", 核实=现场)
    assert 码 == 2 and "错误" in 报告
    assert 检查.main(["--help"], execute=断开) != 0


class 模拟补查(本机):
    def __init__(self):
        super().__init__()
        self.次数 = {"查询": 0, "请求": 0}
        self.登记后: Callable[[], None] | None = None
        self.任务 = 检查.扫描("示例项目", execute=self, now=到期 + 300000, 预检=True, 核实=现场)[1][0]

    def 添加(self, 文字):
        行 = 评论(len(self.事件) + 10, 文字, 300000)
        self.事件.append(行)
        return 行["id"]

    def __call__(self, 命令):
        if 命令[1:6] != ["bot", "item", "comment", "101", "--text"]:
            return super().__call__(命令)
        assert 命令[-3:] == ["--environment", "local", "--json"]
        assert 命令[6].startswith("回查处置 ")
        号 = self.添加(命令[6])
        if self.登记后:
            self.登记后()
        数据 = {"item": self.事项, "eventId": 号}
        return subprocess.CompletedProcess(命令, 0, json.dumps({"ok": True, "result": 数据}), "")

    def 核查(self, 项):
        self.次数["查询"] += 1
        return self.添加('回查结果 {"约定":"e10","版本":"r3","原号":"job-7","结果":"失败"}')

    def 接续(self, 项, 回填事件号):
        self.次数["请求"] += 1
        return True

    def 执行(self, **覆盖):
        参数 = dict(核实=现场, 查原号=self.核查, 请求接续=self.接续, execute=self)
        return 检查.补查一次(self.任务, **{**参数, **覆盖})


def test_查明失败也能回填和申请接续但不会再次执行():
    本地 = 模拟补查()
    assert 本地.执行() == "已请求接续"
    assert 本地.执行() == "已失效或已有处理"
    assert 本地.次数 == {"查询": 1, "请求": 1}
    assert [行["kind"] for 行 in 本地.事件[2:]] == ["commented"] * 3
    assert 本地.事项["status"] == "needs_you"


@pytest.mark.parametrize("变化", ["无人接手", "只读已授权", "原执行已停", "平台未恢复中", "窗口有效", "未暂停或交还"])
def test_预检后或登记期间现场变化则终止(变化):
    本地 = 模拟补查()
    现状 = {}
    本地.登记后 = lambda: 现状.update({变化: False})
    assert 本地.执行(核实=lambda 项: 现场(项, **现状)) == "复核未通过"
    assert 本地.次数 == {"查询": 0, "请求": 0}


def test_预检之后原会话已有回填则不登记():
    本地 = 模拟补查()
    本地.添加('回查结果 {"约定":"e10","版本":"r3","原号":"job-7","结果":"运行中"}')
    assert 本地.执行() == "已失效或已有处理"
    assert len(本地.事件) == 3


def test_登记后响应丢失或查询超时都不重发():
    for 位置 in ["登记后", "查询"]:
        本地 = 模拟补查()

        def 超时(*_):
            raise TimeoutError("不应输出")

        if 位置 == "登记后":
            本地.登记后 = 超时
        assert 本地.执行(查原号=超时) == "结果未知，人工核对原事项"
        assert 本地.执行() == "已失效或已有处理"
        assert 本地.次数["请求"] == 0


def test_查询后授权变化或原会话模型不适合则只回填():
    本地 = 模拟补查()
    assert 本地.执行(核实=lambda 项: 现场(项, 允许主会话接续=False)) == "仅回填，需人工接手"
    assert 本地.次数 == {"查询": 1, "请求": 0}


def test_接续登记后有人接手也不再申请():
    本地 = 模拟补查()
    def 竞争():
        if len(本地.事件) == 5:
            本地.添加('回查处置 {"来源":"e10","动作":"已接手"}')
    本地.登记后 = 竞争
    assert 本地.执行() == "接续复核未通过"
    assert 本地.次数 == {"查询": 1, "请求": 0}


def test_不能用无关的回填或平台事件申请接续():
    本地 = 模拟补查()
    assert 本地.执行(查原号=lambda _: 本地.添加("其他工作的进展")) == "结果未知，人工核对原事项"
    assert 本地.次数["请求"] == 0


def test_一条约定缺证不能阻塞同事项另一条(capsys):
    本地 = 本机()
    本地.事件.extend([评论(12, '回查约定 {"步骤":"构建","版本":"v1","原号":"b"}'),
                    评论(13, '回查结果 {"约定":"e12","版本":"v2","原号":"b","结果":"成功"}')])
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 核实=现场)
    assert 码 == 0 and 报告["放行数"] == 1 and 报告["待核实事项"] == 1
    assert 报告["候选"][0]["来源"] == "e10"


def test_事件触发用实际事件时刻而非兜底期限(capsys):
    本地 = 本机()
    # 实际触发在第 3 秒，平台第 20 秒才写入等待结束。独立检查从第 3 秒算。
    本地.事件[-1]["data"]["ending"] = {"kind": "event", "at": 到期 + 3000}
    assert not 运行(本地, capsys, "--模式", "观察", 偏移=302999)[1]["候选"]
    assert 运行(本地, capsys, "--模式", "观察", 偏移=303000)[1]["候选"][0]["延迟秒"] == 300


def test_同一计划不同原期限或自然过期时明确列出缺证(capsys):
    本地 = 本机()
    本地.事件[0] = 评论(10, '回查约定 {"步骤":"验收","原号":"job-7","版本":"r3","计划":"timer-1","到期":"2023-11-14T22:13:21Z"}', -60000)
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 偏移=600000, 核实=现场)
    assert 码 == 1 and 报告["待核实事项"] == 1 and not 报告["候选"]
    本地.事件[-1]["data"]["ending"]["kind"] = "expired"
    assert not 运行(本地, capsys, "--模式", "观察", 偏移=600000)[1]["候选"]


def test_已登记无结果的尝试单列不算空闲或第二次补查(capsys):
    本地 = 本机()
    本地.事件.append(评论(12, '回查处置 {"来源":"e10","动作":"补查"}'))
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 核实=现场)
    assert 码 == 1 and 报告["候选"] == [] and 报告["补查待核数"] == 1


def test_整刻钟调度的五分钟和二十分钟边界(capsys):
    for 时刻, 应命中 in [(1199000, True), (299000, False), (300000, True)]:
        码, 报告 = 运行(本机(), capsys, "--模式", "观察", 偏移=时刻)
        assert 码 == 1 and bool(报告["候选"]) is 应命中


def test_后到的并发登记不能启动第二次查询():
    本地 = 模拟补查()
    def 同时登记():
        本地.添加('回查处置 {"来源":"e10","动作":"补查"}')
    本地.登记后 = 同时登记
    assert 本地.执行() == "复核未通过"
    assert 本地.执行() == "已失效或已有处理"
    assert 本地.次数["查询"] == 0


def test_无定时交回独立补核并按原事件去重():
    本地 = 模拟补查()
    本地.事件 = [评论(10, '回查异常 {"原因":"意外停止"}')]
    本地.任务 = 检查.扫描("示例项目", execute=本地, 预检=True, 核实=现场)[1][0]

    def 回填(_):
        本地.添加("已核对原业务回执，交付仍待验收。")
        return 本地.添加('回查处置 {"来源":"e10","动作":"已核实","结果":"成功","依据":"e12"}')

    assert 本地.执行(查原号=回填) == "已请求接续"
    assert 本地.执行() == "已失效或已有处理"
    assert 本地.次数["请求"] == 1


def test_预检全量翻页最后一页失败时绝不放行(capsys):
    本地 = 本机()
    def 末页出错(命令):
        if "--cursor" in 命令:
            return subprocess.CompletedProcess(命令, 1, "不是有效的数据", "")
        回执 = 本地(命令)
        if "list" in 命令:
            数据 = json.loads(回执.stdout)
            数据["result"]["nextCursor"] = "下一页"
            回执.stdout = json.dumps(数据)
        return 回执
    码, 报告 = 运行(末页出错, capsys, "--模式", "预检", 核实=现场)
    assert 码 == 2 and 报告["放行数"] == 0


@pytest.mark.parametrize("活动,期望码", [("live", 1), ("unverifiable", 1), ("exited", 0)])
def test_派工失败还需证明执行者确实退出(活动, 期望码, capsys):
    本地 = 本机()
    本地.事件 = [评论(11, "候选交回")]
    本地.事项["links"] = [{"kind": "dispatch", "ref": "ctx_000000000001", "state": "failed", "settledAt": 到期}]
    def 派工状态(命令):
        if 命令[1:3] == ["orchestration", "worker-show"]:
            原 = {"state": "failed", "stage": "settled", "dispatchId": "ctx_000000000001", "liveness": 活动}
            return subprocess.CompletedProcess(命令, 0, json.dumps({"ok": True, "result": 原}), "")
        return 本地(命令)
    assert 运行(派工状态, capsys, "--模式", "预检", 核实=现场)[0] == 期望码


def test_同一原生等待还在运行时不抢接且不干扰其他约定(capsys):
    本地 = 本机()
    标记 = '回查约定 {"步骤":"检查","版本":"r3","原号":"job-7","计划":"%s","到期":"2023-11-14T22:13:20Z"}'
    本地.事件 = [评论(10, 标记 % "timer-1", -30000), 评论(11, 标记 % "timer-2", -20000)]
    本地.事项["links"] = [{"kind": "automation", "ref": "automation:timer-1", "active": True}]
    码, 报告 = 运行(本地, capsys, "--模式", "预检", 核实=现场)
    assert 码 == 0 and [行["来源"] for 行 in 报告["候选"]] == ["e11"]


def test_有登记但依据不存在时不能计为已有效补查(capsys):
    本地 = 本机()
    本地.事件 = [评论(10, '回查异常 {"原因":"交回未接手"}'),
               评论(11, '回查处置 {"来源":"e10","动作":"补查"}'),
               评论(13, '回查处置 {"来源":"e10","动作":"已核实","结果":"成功","依据":"e12"}')]
    码, 报告 = 运行(本地, capsys, "--模式", "观察")
    assert 码 == 1 and 报告["补查待核数"] == 1
