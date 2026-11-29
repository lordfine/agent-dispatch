"""通过命令行入口回放本机 Orca 和会话日志的实测片段。"""

import json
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
        "a3fedb63-7e1d-47b7-ad24-5a3adf2783ec": "Claude.jsonl",
        "01a22709-b6c2-7c11-841e-6c7e4babf771": "Codex.jsonl",
        "42fe8743-ba98-4e27-9a89-7fdee6e50770": "Claude主会话.jsonl",
        "560d3789-87a5-4620-a422-7d0279d334dc": "Claude实施会话.jsonl",
        "5467b0fa-a2cd-42c0-914c-8e136115707a": "Claude续派.jsonl",
    }.items():
        路径 = tmp_path / 名字
        shutil.copyfile(夹具 / 名字, 路径)
        对应日志[标识] = 路径
    已执行 = []

    for 派活号, 回执 in orca["详情"].items():
        worker = 回执["result"]["worker"]
        if "::" in worker["worktreeId"]:
            worker["worktreeId"] = f"仓库::{工作区 if 派活号 == 'ctx_9cd21b261eef' else tmp_path / '已删除'}"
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
            assert 命令[-2:] == ["--dispatch", "ctx_0e2cb3ff8af1"]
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


def test_正常事项包含模型与两种会话统计(环境, capsys):
    运行, 交付目录, _, _, _ = 环境
    shutil.copyfile(夹具 / "交付.md", 交付目录 / "task_0c7203113b91.md")
    assert 运行("62", "--bot", "agent-dispatch", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["事项"]["编号"] == 62
    assert 结果["事项"]["状态"] == "进行中"
    assert "负责人确认" in 结果["事项"]["完成条件"]
    assert not 结果["返工链"]
    codex, claude = 结果["未成链"]
    assert codex["派活号"] == "ctx_0e2cb3ff8af1"
    assert codex["会话用量"]["输入"] == 28899
    assert codex["会话用量"]["缓存读"] == 89472
    assert codex["会话用量"]["输出"] == 888
    assert codex["会话用量"]["合计"] == 119259
    assert codex["模型与档位"]["实际模型"] == ["gpt-6.2-sol"]
    assert codex["模型与档位"]["实际推理档"] == ["high"]
    assert codex["模型与档位"]["速度档"] == "未核对（缺速度档脚本）"
    assert codex["候选提交"]["说明"] == "工作区已不在"
    assert codex["证据覆盖"]["存在"] is False
    assert claude["会话用量"]["合计"] == 39152
    assert claude["模型与档位"]["请求模型"] == "group/impl"
    assert "未核对" in claude["模型与档位"]["实际模型"]
    assert claude["模型与档位"]["实际推理档"] == ["high"]
    assert claude["候选提交"]["提交数"] == 0
    assert claude["候选提交"]["未提交行数"] == 1
    assert claude["证据覆盖"]["门禁"].startswith("安装器定向测试 31/31 通过")
    assert claude["证据覆盖"]["全量"] == "交主会话排队。"
    assert len(结果["主会话用量"]) == 2
    主会话 = 结果["主会话用量"][0]
    assert 主会话["会话号"] == "42fe8743-ba98-4e27-9a89-7fdee6e50770"
    assert 主会话["缓存写"] == 65229
    assert 主会话["合计"] == 65338
    assert 结果["事项"]["PR编号引用"] == ["1"]


def test_以真实续派关系排列轮次(环境, capsys):
    运行, *_ = 环境
    assert 运行("61", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert not 结果["未成链"]
    首轮, 次轮 = 结果["返工链"][0]
    assert (首轮["派活号"], 首轮["轮次"]) == ("ctx_ef7edd1e5388", 1)
    assert (次轮["派活号"], 次轮["轮次"]) == ("ctx_c0947b6890b3", 2)
    assert 次轮["续派自"] == 首轮["派活号"]
    assert "第二轮" in 次轮["标题"]
    assert 首轮["会话用量"]["合计"] == 42273
    assert 次轮["会话用量"] == 首轮["会话用量"]
    assert "该轮会话无推理档" in 次轮["模型与档位"]["实际推理档"]


def test_使用显式重试关系且标题不参与成链(环境, capsys):
    运行, _, _, _, orca = 环境
    次轮 = orca["详情"]["ctx_c0947b6890b3"]["result"]["dispatch"]
    次轮["retryOfDispatchId"] = 次轮.pop("followUpOf")
    上下文 = orca["派活"]["task_f8eaf7b5ffa4"]["result"]["dispatch"]
    上下文["retry_of_dispatch_id"] = 上下文.pop("follow_up_of_dispatch_id")
    assert 运行("61", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    首轮, 次轮 = 结果["返工链"][0]
    assert 次轮["重试自"] == 首轮["派活号"]
    assert 次轮["续派自"] is None


def test_等待说明和经核对的自动化(环境, capsys):
    运行, *_ = 环境
    assert 运行("63", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["事项"]["状态"] == "等待中"
    assert "等 magpie bot 回改法" in 结果["下次唤醒"]["等待说明"]
    assert 结果["下次唤醒"]["自动化"] == []
    assert 运行("57", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["下次唤醒"]["自动化"][0]["名称"] == "复查事项57返工名额"
    assert 结果["下次唤醒"]["自动化"][0]["启用"] is False


def test_提取事项正文中的真实PR链接(环境, capsys):
    运行, *_ = 环境
    assert 运行("46", "--json") == 0
    结果 = json.loads(capsys.readouterr().out)
    assert 结果["事项"]["PR链接"] == ["https://github.com/lordfine/agent-dispatch/pull/1"]


def test_取证命令失败时保留其他信息(环境, capsys):
    运行, _, _, _, orca = 环境
    orca["自动化"] = {"ok": False, "error": {"code": "runtime_timeout"}}
    orca["搜索"].clear()
    assert 运行("62") == 0
    输出 = capsys.readouterr().out
    assert "自动化：取不到：Orca 返回 runtime_timeout" in 输出
    assert "未统计" in 输出
    assert "ctx_0e2cb3ff8af1" in 输出
    assert len(输出.splitlines()) <= 40


def test_事项多轮时文本保留所有worker且不超过40行(环境, capsys):
    运行, _, _, _, orca = 环境
    链接 = orca["事项62"]["result"]["item"]["links"]
    for 编号 in range(40):
        链接.append({**链接[0], "ref": f"ctx_额外worker{编号}"})
    assert 运行("62") == 0
    输出 = capsys.readouterr().out
    assert len(输出.splitlines()) == 40
    assert all(f"ctx_额外worker{编号} " in 输出 for 编号 in range(40))


def test_速度脚本存在时转述它的结果(环境, capsys):
    运行, _, 速度脚本, 已执行, _ = 环境
    速度脚本.touch()
    assert 运行("62") == 0
    assert "派活 ctx_0e2cb3ff8af1 的会话：模型 gpt-6.2-sol，速度档标准" in capsys.readouterr().out
    assert any(命令[0] == sys.executable for 命令 in 已执行)


def test_不存在的事项退出2(环境, capsys):
    运行, *_, 已执行, _ = 环境
    assert 运行("99999999", "--json") == 2
    assert "事项不存在" in json.loads(capsys.readouterr().out)["错误"]
    assert len(已执行) == 1


def test_事项与显式传入的bot不符时退出2(环境, capsys):
    运行, *_ = 环境
    assert 运行("62", "--bot", "其他机器人") == 2
    assert "事项不存在" in capsys.readouterr().err


def test_找不到orca时说明依赖并退出2(capsys):
    def 执行(命令):
        raise FileNotFoundError(命令[0])

    assert 事项取证.main(["62"], execute=执行) == 2
    assert "v4 需要 Orca" in capsys.readouterr().err
