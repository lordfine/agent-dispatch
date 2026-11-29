"""通过命令行入口回放合成的 Orca 回执和会话日志。"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import 事项取证


夹具 = Path(__file__).parent / "夹具" / "事项取证"


@pytest.fixture
def 环境(tmp_path: Path):
    orca = json.loads((夹具 / "Orca.json").read_text(encoding="utf-8"))
    git = json.loads((夹具 / "Git.json").read_text(encoding="utf-8"))
    速度回执 = json.loads((夹具 / "速度档.json").read_text(encoding="utf-8"))
    工作区 = tmp_path / "工作区"
    工作区.mkdir()
    交付目录 = tmp_path / "Git目录" / "交付"
    交付目录.mkdir(parents=True)
    速度脚本 = tmp_path / "Codex速度档.py"
    对应日志 = {}
    for 标识, 名字 in {
        "00000000-0000-4000-8000-000000000001": "Claude.jsonl",
        "00000000-0000-4000-8000-000000000007": "Codex.jsonl",
        "00000000-0000-4000-8000-000000000004": "Claude主会话.jsonl",
        "00000000-0000-4000-8000-000000000005": "Claude实施会话.jsonl",
        "00000000-0000-4000-8000-000000000006": "Claude续派.jsonl",
    }.items():
        路径 = tmp_path / 名字
        shutil.copyfile(夹具 / 名字, 路径)
        对应日志[标识] = 路径
    已执行 = []

    for 派活号, 回执 in orca["详情"].items():
        worker = 回执["result"]["worker"]
        if "::" in worker["worktreeId"]:
            worker["worktreeId"] = f"仓库::{工作区 if 派活号 == 'ctx_000000000002' else tmp_path / '已删除'}"
    for 回执 in orca["搜索"].values():
        for 命中 in 回执["result"]["hits"]:
            路径 = 对应日志.get(命中["sessionId"], tmp_path / "未保存的日志.jsonl")
            命中["source"]["filePath"] = str(路径)
    orca["工作区"]["result"]["worktree"]["path"] = str(tmp_path / "已删除")

    def 执行(命令):
        已执行.append(命令)
        if 命令[0] == "git":
            子命令 = 命令[命令.index("-C") + 2:]
            标识 = 子命令[0]
            if 标识 == "rev-parse":
                if "--show-toplevel" in 子命令:
                    return subprocess.CompletedProcess(命令, 0, str(工作区) + "\n", "")
                标识 = "gitDir" if "--absolute-git-dir" in 子命令 else "head"
            标识 = {"symbolic-ref": "branch", "reflog": "base", "rev-list": "count"}.get(标识, 标识)
            值 = str(交付目录.parent) if 标识 == "gitDir" else git[标识]
            输出 = "\n".join(值) if isinstance(值, list) else 值
            return subprocess.CompletedProcess(命令, 0, 输出 + "\n", "")
        if 命令[0] == sys.executable:
            assert 命令[-2:] == ["--dispatch", "ctx_000000000001"]
            return subprocess.CompletedProcess(命令, 速度回执["exit"], 速度回执["stdout"] + "\n", "")
        assert 命令[0] == "orca"
        类别 = {
            ("bot", "item", "show"): "事项", ("bot", "work", "list"): "工作",
            ("orchestration", "worker-show"): "详情", ("orchestration", "dispatch-show"): "派活",
            ("orchestration", "task-list"): "任务", ("search",): "搜索",
            ("automations", "list"): "自动化", ("worktree", "show"): "工作区",
        }
        for 前缀, 分组 in 类别.items():
            if tuple(命令[1:1 + len(前缀)]) == 前缀:
                break
        else:
            pytest.fail(f"出现规格外的命令 {命令}")
        if 分组 == "事项":
            assert "--bot" not in 命令
            回执 = orca[f"事项{命令[4]}"]
        elif 分组 in {"详情", "派活", "任务", "搜索"}:
            参数 = {"详情": "--dispatch", "派活": "--task", "任务": "--run"}.get(分组)
            标识 = 命令[命令.index(参数) + 1] if 参数 else 命令[2]
            回执 = orca[分组].get(标识, {"ok": False, "error": {"code": "not_found"}})
        else:
            回执 = orca[分组]
        return subprocess.CompletedProcess(命令, 0 if 回执["ok"] else 1, json.dumps(回执), "")

    def 运行(*参数):
        return 事项取证.main(list(参数), execute=执行, speed_script=速度脚本)

    return 运行, 交付目录, 速度脚本, 已执行, orca


def test_公开取证夹具使用合成标识和模型():
    标识格式 = re.compile(r"(?:ctx|task|run)_[0-9a-f]{12}")
    合成格式 = re.compile(r"(?:ctx|task|run)_000000000[0-9]{3}")
    模型格式 = re.compile(r'"model"\s*:\s*"([^"]+)"')
    for 文件 in 夹具.iterdir():
        内容 = 文件.read_text(encoding="utf-8")
        assert all(合成格式.fullmatch(标识) for 标识 in 标识格式.findall(内容)), 文件.name
        assert set(模型格式.findall(内容)) <= {"provider/model-a", "provider/model-b", "group/example"}, 文件.name
    回执 = json.loads((夹具 / "Orca.json").read_text(encoding="utf-8"))
    assert {行["result"]["item"]["number"] for 行 in 回执.values() if "item" in 行.get("result", {})} == {101, 102, 103, 104, 105}
    自动化, = 回执["自动化"]["result"]["automations"]
    assert 自动化["id"].startswith("00000000-0000-4000-8000-")


def test_正常事项包含模型与两种会话统计(环境, capsys):
    运行, 交付目录, _, _, _ = 环境
    shutil.copyfile(夹具 / "交付.md", 交付目录 / "task_000000000002.md")
    assert 运行("102", "--bot", "示例项目", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["事项"]["编号"] == 102
    assert 结果["事项"]["状态"] == "进行中"
    assert "负责人确认" in 结果["事项"]["完成条件"]
    assert not 结果["返工链"]
    codex, claude = 结果["未成链"]
    assert codex["派活号"] == "ctx_000000000001"
    assert codex["会话用量"]["输入"] == 28899
    assert codex["会话用量"]["缓存读"] == 89472
    assert codex["会话用量"]["输出"] == 888
    assert codex["会话用量"]["合计"] == 119259
    assert codex["模型与档位"]["实际模型"] == ["provider/model-a"]
    assert codex["模型与档位"]["实际推理档"] == ["high"]
    assert codex["模型与档位"]["速度档"] == "未核对（缺速度档脚本）"
    assert codex["候选提交"]["说明"] == "工作区已不在"
    assert codex["证据覆盖"]["存在"] is False
    assert claude["会话用量"]["合计"] == 39152
    assert claude["模型与档位"]["请求模型"] == "group/example"
    assert "未核对" in claude["模型与档位"]["实际模型"]
    assert claude["模型与档位"]["实际推理档"] == ["high"]
    assert claude["候选提交"]["提交数"] == 0
    assert claude["候选提交"]["未提交行数"] == 1
    assert claude["证据覆盖"]["门禁"].startswith("安装器定向测试 31/31 通过")
    assert claude["证据覆盖"]["全量"] == "交主会话排队。"
    assert len(结果["主会话用量"]) == 2
    主会话 = 结果["主会话用量"][0]
    assert 主会话["会话号"] == "00000000-0000-4000-8000-000000000004"
    assert 主会话["缓存写"] == 65229
    assert 主会话["合计"] == 65338
    assert 结果["事项"]["PR编号引用"] == ["1"]


def test_以真实续派关系排列轮次(环境, capsys):
    运行, *_ = 环境
    assert 运行("101", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert not 结果["未成链"]
    首轮, 次轮 = 结果["返工链"][0]
    assert (首轮["派活号"], 首轮["轮次"]) == ("ctx_000000000003", 1)
    assert (次轮["派活号"], 次轮["轮次"]) == ("ctx_000000000004", 2)
    assert 次轮["续派自"] == 首轮["派活号"]
    assert "第二轮" in 次轮["标题"]
    assert 首轮["会话用量"]["合计"] == 42273
    assert 次轮["会话用量"] == 首轮["会话用量"]
    assert "该轮会话无推理档" in 次轮["模型与档位"]["实际推理档"]


def test_使用显式重试关系且标题不参与成链(环境, capsys):
    运行, _, _, _, orca = 环境
    次轮 = orca["详情"]["ctx_000000000004"]["result"]["dispatch"]
    次轮["retryOfDispatchId"] = 次轮.pop("followUpOf")
    上下文 = orca["派活"]["task_000000000004"]["result"]["dispatch"]
    上下文["retry_of_dispatch_id"] = 上下文.pop("follow_up_of_dispatch_id")
    assert 运行("101", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    首轮, 次轮 = 结果["返工链"][0]
    assert 次轮["重试自"] == 首轮["派活号"]
    assert 次轮["续派自"] is None


def test_等待说明和经核对的自动化(环境, capsys):
    运行, *_ = 环境
    assert 运行("103", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["事项"]["状态"] == "等待中"
    assert "等示例 bot 回覆改法" in 结果["下次唤醒"]["等待说明"]
    assert 结果["下次唤醒"]["自动化"] == []
    assert 运行("105", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["下次唤醒"]["自动化"][0]["名称"] == "复查事项105返工名额"
    assert 结果["下次唤醒"]["自动化"][0]["启用"] is False


def test_提取事项正文中的完整PR链接(环境, capsys):
    运行, *_ = 环境
    assert 运行("104", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["事项"]["PR链接"] == ["https://github.com/example/repo/pull/1"]


def test_取证命令失败时保留其他信息(环境, capsys):
    运行, _, _, _, orca = 环境
    orca["自动化"] = {"ok": False, "error": {"code": "runtime_timeout"}}
    orca["搜索"].clear()
    assert 运行("102") == 0
    输出 = capsys.readouterr().out
    assert "自动化：取不到：Orca 返回 runtime_timeout" in 输出
    assert "未统计" in 输出
    assert "ctx_000000000001" in 输出
    assert len(输出.splitlines()) <= 40


def test_事项多轮时文本保留所有worker且不超过40行(环境, capsys):
    运行, _, _, _, orca = 环境
    链接 = orca["事项102"]["result"]["item"]["links"]
    for 编号 in range(40):
        链接.append({**链接[0], "ref": f"ctx_额外worker{编号}"})
    assert 运行("102") == 0
    输出 = capsys.readouterr().out
    assert len(输出.splitlines()) == 40
    assert all(f"ctx_额外worker{编号} " in 输出 for 编号 in range(40))


def test_速度脚本存在时转述它的结果(环境, capsys):
    运行, _, 速度脚本, 已执行, _ = 环境
    速度脚本.touch()
    assert 运行("102") == 0
    assert "派活 ctx_000000000001 的会话：模型 provider/model-a，速度档标准" in capsys.readouterr().out
    assert any(命令[0] == sys.executable for 命令 in 已执行)


@pytest.mark.parametrize(("情况", "说明"), [
    ("子进程超时", "命令超时"),
    ("Orca错误", "Orca 返回 runtime_timeout"),
    ("无效JSON", "Orca 未返回 JSON"),
    ("缺事项对象", "Orca 未返回事项对象"),
])
def test_根事项查询失败退出2且不执行后续查询(情况, 说明, capsys):
    def 执行(命令):
        assert 命令[1:5] == ["bot", "item", "show", "101"]
        if 情况 == "子进程超时":
            raise subprocess.TimeoutExpired(命令, 1)
        if 情况 == "Orca错误":
            return subprocess.CompletedProcess(命令, 1, '{"ok":false,"error":{"code":"runtime_timeout"}}', "")
        if 情况 == "无效JSON":
            return subprocess.CompletedProcess(命令, 0, "不是 JSON", "")
        return subprocess.CompletedProcess(命令, 0, '{"ok":true,"result":{}}', "")

    退出码 = 事项取证.main(["101"], execute=执行)
    assert f"事项：取不到：{说明}" in capsys.readouterr().out
    assert 退出码 == 2


def test_不存在的事项退出2(环境, capsys):
    运行, *_, 已执行, _ = 环境
    assert 运行("99999999", "--json") == 2
    assert "事项不存在" in json.loads(capsys.readouterr().out)["错误"]
    assert len(已执行) == 1


def test_事项与显式传入的bot不符时退出2(环境, capsys):
    运行, *_ = 环境
    assert 运行("102", "--bot", "其他机器人") == 2
    assert "事项不存在" in capsys.readouterr().err


def test_找不到orca时说明依赖并退出2(capsys):
    def 执行(命令):
        raise FileNotFoundError(命令[0])

    assert 事项取证.main(["62"], execute=执行) == 2
    assert "v4 需要 Orca" in capsys.readouterr().err
