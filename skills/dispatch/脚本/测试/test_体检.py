"""体检的组合比对、额度规则和子项隔离测试。"""

import contextlib
import io
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Iterable, Mapping
from datetime import datetime, timezone
from functools import cached_property
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from 组合解析 import CommandFailure, parse_magpie_groups_output, parse_magpie_claude_output
from test_Codex速度档 import create_state_db, orca_settings

# 体检导入时就会定位配置目录，测试收集阶段也使用临时目录。
with tempfile.TemporaryDirectory() as 导入配置目录, patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": 导入配置目录}):
    from 体检 import ExtensionRule, check_extension, check_mcp, compare_combination, main, parse_orca_status


class 体检入口测试(unittest.TestCase):
    @cached_property
    def 家目录(self) -> Path:
        目录 = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(delattr, self, "家目录")
        return Path(目录)

    @property
    def orca_database(self) -> Path:
        return self.家目录 / "profile-state.db"

    def setUp(self):
        临时目录 = str(self.家目录)
        环境 = patch.dict("os.environ", {
            "HOME": 临时目录,
            "USERPROFILE": 临时目录,
            "DISPATCH_ORCA_STATE_DB": "",
            "CODEX_HOME": str(self.家目录 / ".codex"),
            "DISPATCH_CONFIG_DIR": 临时目录,
            "ORCA_CLI_COMMAND": "",
            "ORCA_DEV_REPO_ROOT": "",
        })
        环境.start()
        self.addCleanup(环境.stop)
        状态库发现 = patch("Codex速度档._orca_databases", return_value=[self.orca_database])
        状态库发现.start()
        self.addCleanup(状态库发现.stop)

    def 安装bot(self, 目录名: str, *, 版本: str = "4.0.0", 提交: str | None = "123456789abc", SOUL版本: str | None = "4.0.0") -> Path:
        bot = self.家目录 / ".orca" / "bots" / 目录名
        技能 = bot / "skills" / "dispatch"
        for 名 in ("dispatch", "dispatch-retro", "dispatch-feedback"):
            (bot / "skills" / 名).mkdir(parents=True)
        _ = (bot / "bot.json").write_text(json.dumps({"name": f"{目录名} bot", "agent": "codex"}), encoding="utf-8")
        正文 = f"<!-- dispatch:begin {SOUL版本} -->\n<!-- dispatch:end -->\n" if SOUL版本 else "# bot\n"
        _ = (bot / "SOUL.md").write_text(正文, encoding="utf-8", newline="\n")
        安装信息 = 技能 / "安装信息.json"
        _ = 安装信息.write_text(json.dumps({"版本": 版本, "提交": 提交, "时间": "2026-11-29T00:00:00Z"}), encoding="utf-8")
        return 安装信息


class 体检组合一致测试(unittest.TestCase):
    def test_只比对已声明推理档且缺失报告(self):
        self.assertEqual(compare_combination({}, {}, {}, {}, {"opus": "medium"}, {"opus": "medium", "haiku": "high"}), [])
        差异 = compare_combination({}, {}, {}, {}, {"opus": "medium", "fable": "high"}, {"opus": "high"})
        self.assertEqual(len(差异), 2)
        self.assertIn("推理档 opus", 差异[0]["message"])
        self.assertIn("缺失", 差异[1]["message"])

    def test_真实展示格式含别名路径后缀和重复effort(self):
        预期 = {"research": ["codex/主:high:fast", "来源乙/兜底:high"]}
        实际 = parse_magpie_groups_output(
            "  研究组  group/research  order · stays turn  codex/主:high:fast → 来源乙/兜底:high ← Claude Code\n"
            "  旧组 group/old order p/m\n"
        )
        档位 = parse_magpie_claude_output(
            "Claude Code group/research[1m] · opus group/research[1m] · subagents group/research[1m] · opus effort high"
        )
        self.assertEqual(compare_combination(预期, 实际, {"opus": "group/research", "subagent": "group/research"}, 档位), [])

    def test_成员顺序档位和fast变化必须报告(self):
        for 实际 in (["p/备:high", "p/主:high:fast"], ["p/主:medium:fast", "p/备:high"], ["p/主:high", "p/备:high"]):
            with self.subTest(实际=实际):
                差异 = compare_combination({"a": ["p/主:high:fast", "p/备:high"]}, {"a": 实际}, {}, {})
                self.assertTrue(any("a" in 项["message"] for 项 in 差异))

    def test_体检保留账号差异且只显示锁前四位(self):
        from 体检 import check_combination
        with tempfile.TemporaryDirectory() as 临时:
            根 = Path(临时)
            目录 = 根 / "组合"
            目录.mkdir()
            _ = (目录 / "当前组合.txt").write_text("示例\n", encoding="utf-8")
            _ = (目录 / "示例.txt").write_text("\n".join([
                "magpie model disable 来源乙/*",
                "magpie group add 示例池 models=来源/模型:medium+high+xhigh#demo-expected levels=medium,high,xhigh",
                "magpie group add review models=group/示例池,来源/兜底:high",
                'magpie group rule add review use=group/示例池 use-effort=high when="effort <= medium"',
            ]), encoding="utf-8")
            组输出 = "group/示例池 order 来源/模型:medium+high+xhigh#demo-actual\ngroup/review order group/示例池 → 来源/兜底:high"
            with patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": str(根)}), patch("体检.run_command", side_effect=[组输出, "Claude Code 来源/主会话"]):
                正常, 消息 = check_combination(30)
        self.assertFalse(正常)
        self.assertEqual(消息, "组 示例池 成员不一致：期望 来源/模型:medium+high+xhigh#demo…；实际 来源/模型:medium+high+xhigh#demo…（账号锁不同，只显示前四位）")
        self.assertNotIn("-expected", 消息)
        self.assertNotIn("-actual", 消息)

    def test_同前缀账号锁两边显示一样时注明差在账号锁上(self):
        for 期望组, 实际组, 期望档位, 实际档位, 说明 in (
            ({"a": ["p/主#demo-one"]}, {"a": ["p/主#demo-two"]}, {}, {}, "组 a 成员不一致：期望 p/主#demo…；实际 p/主#demo…（账号锁不同，只显示前四位）"),
            ({"a": ["p/主#demo-one", "p/备:high"]}, {"a": ["p/主#demo-two", "p/备:medium"]}, {}, {}, "组 a 成员不一致：期望 p/主#demo… → p/备:high；实际 p/主#demo… → p/备:medium（第 1 个成员的账号锁不同，只显示前四位）"),
            ({}, {}, {"opus": "p/主#demo-one"}, {"opus": "p/主#demo-two"}, "档位 opus 不一致：期望 p/主#demo…；实际 p/主#demo…（账号锁不同，只显示前四位）"),
            ({"a": ["p/主#abc"]}, {"a": ["p/主#xyz"]}, {}, {}, "组 a 成员不一致：期望 p/主#…；实际 p/主#…（账号锁不同，只显示前四位）"),
        ):
            with self.subTest(说明=说明):
                差异 = compare_combination(期望组, 实际组, 期望档位, 实际档位)
                self.assertEqual([项["message"] for 项 in 差异], [说明])
                self.assertNotIn("-one", 差异[0]["message"])
                self.assertNotIn("-two", 差异[0]["message"])

    def test_看得出的差异不多提账号锁(self):
        差异 = compare_combination({"a": ["p/主:high", "p/备#demo-one"]}, {"a": ["p/主:medium", "p/备#demo-one"]}, {}, {})
        self.assertEqual(差异[0]["message"], "组 a 成员不一致：期望 p/主:high → p/备#demo…；实际 p/主:medium → p/备#demo…")
        缺失 = compare_combination({"a": ["p/主#demo-one"]}, {}, {}, {})
        self.assertEqual(缺失[0]["message"], "组 a 成员不一致：期望 p/主#demo…；实际 缺失")

    def test_组或档位缺失均报告(self):
        self.assertEqual(len(compare_combination({"a": ["p/m"]}, {}, {"opus": "group/a"}, {})), 2)

    def 体检(self, 行们: list[str], 组输出: str | CommandFailure, 档位输出: str = "Claude Code 来源/主会话") -> tuple[bool, str]:
        """用一份临时组合跑组合一致检查，模拟两条 magpie 命令的结果。"""
        from 体检 import check_combination
        with tempfile.TemporaryDirectory() as 临时:
            根 = Path(临时)
            目录 = 根 / "组合"
            目录.mkdir()
            _ = (目录 / "当前组合.txt").write_text("示例\n", encoding="utf-8")
            _ = (目录 / "示例.txt").write_text("\n".join(行们), encoding="utf-8")
            with patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": str(根)}), patch("体检.run_command", side_effect=[组输出, 档位输出]):
                return check_combination(30)

    def test_magpie没有组时逐一报告缺少的组(self):
        提示 = "no routing groups yet · magpie group add <name> models=<m1>,<m2> · magpie group help"
        关闭自动组 = " found groups are off · magpie group auto on brings them back"
        for 组输出 in (提示, f"{提示}\n{关闭自动组}\n"):
            with self.subTest(组输出=组输出):
                self.assertEqual(parse_magpie_groups_output(组输出), {})
                self.assertEqual(
                    self.体检(["magpie group add explore models=p/m", "magpie group set review note=测试"], 组输出),
                    (False, "组 explore 成员不一致：期望 p/m；实际 缺失；组 review 不存在：组合文件里有 group set review，magpie 里没有这个组"),
                )

    def test_查询组命令退出非零时保留命令错误(self):
        with self.assertRaisesRegex(CommandFailure, "退出码 3"):
            _ = self.体检(["magpie group set review note=测试"], CommandFailure("命令 magpie 失败，退出码 3"))

    def test_组和档位的格式错误分别报告(self):
        for 组输出, 档位输出, 类型 in (
            ("无关文字", "Claude Code p/m", "组"),
            ("", "Claude Code p/m", "组"),
            ("  审查  group/review  order  p/m", "无关文字", "档位"),
        ):
            with self.subTest(组输出=组输出, 类型=类型):
                with self.assertRaisesRegex(ValueError, f"无法解析 magpie 的{类型}输出.*CLI 输出格式"):
                    _ = self.体检(["magpie group set review note=测试"], 组输出, 档位输出)

    def test_只有客户端名而没有主模型时报档位格式错误(self):
        with self.assertRaisesRegex(ValueError, "无法解析 magpie 的档位输出.*CLI 输出格式"):
            _ = self.体检(["magpie group set g note=测试"], "  审查组  group/g  order  p/m", "Claude Code\n")

    def test_只有有效主模型行仍可比对组合与别名(self):
        行们 = ["magpie group set g note=测试"]
        组输出 = "  审查组  group/g  order  p/m"
        档位输出 = "Claude Code 来源/模型\n"
        正常, _ = self.体检(行们, 组输出, 档位输出)
        self.assertTrue(正常)
        正常, 消息 = self.体检([*行们, "magpie claude opus group/g"], 组输出, 档位输出)
        self.assertFalse(正常)
        self.assertIn("档位 opus", 消息)
        self.assertIn("未单独设置", 消息)

    def test_组清单显示名含空格且组标识不被嵌套成员或使用者替换(self):
        组输出 = (
            "  审查 使用组  group/review  order · stays turn · 2 rules  group/gpt-terra → p/m  ← Claude Code group/other\n"
            "  自动发现组  group/auto  smart  p/主 · q/备\n"
            " found groups are off · magpie group auto on brings them back\n"
        )
        self.assertEqual(parse_magpie_groups_output(组输出), {"review": ["group/gpt-terra", "p/m"], "auto": ["p/主", "q/备"]})
        self.assertEqual(
            self.体检(["magpie group add review models=group/gpt-terra,p/m"], 组输出),
            (True, "当前组合成员、顺序、档位和推理档一致"),
        )

    def test_组名含空清单提示文字时仍按实际组比对(self):
        self.assertEqual(
            self.体检(["magpie group add review models=p/m"], "  no routing groups yet  group/review  order  p/m\n"),
            (True, "当前组合成员、顺序、档位和推理档一致"),
        )

    def test_只改组属性的group_set也查组在不在(self):
        # 组合里只有 group set review note=test，没写 models=，成员比对管不到它：组不在 magpie 里要报出来。
        for 组输出, 正常, 消息 in (
            ("group/other order p/m → q/n", False, "组 review 不存在：组合文件里有 group set review，magpie 里没有这个组"),
            # 组在 magpie 里就行，它没声明成员，不比成员。
            ("group/review order p/m → q/n", True, "当前组合成员、顺序、档位和推理档一致"),
        ):
            with self.subTest(组输出=组输出):
                self.assertEqual(self.体检(["magpie group set review note=test"], 组输出), (正常, 消息))

    def test_group_set的组声明了成员时照旧只比成员(self):
        for 组输出, 正常, 消息 in (
            ("group/review order p/m", True, "当前组合成员、顺序、档位和推理档一致"),
            ("group/review order q/n", False, "组 review 成员不一致：期望 p/m；实际 q/n"),
            ("group/other order q/n", False, "组 review 成员不一致：期望 p/m；实际 缺失"),
        ):
            with self.subTest(组输出=组输出):
                self.assertEqual(self.体检(["magpie group add review models=p/m", "magpie group set review note=test"], 组输出), (正常, 消息))

    def test_没声明成员的group_set组缺失按文件顺序逐个报告(self):
        # fast= 不声明成员；impl 在 magpie 里，不报。review、diagnose 不在，按文件里的先后各报一条（不是按字母序）。
        正常, 消息 = self.体检(
            ["magpie group set review note=test", "magpie group set diagnose note=test", "magpie group set impl fast=p/m"],
            "group/impl order p/m",
        )
        self.assertEqual((正常, 消息), (False, "组 review 不存在：组合文件里有 group set review，magpie 里没有这个组；组 diagnose 不存在：组合文件里有 group set diagnose，magpie 里没有这个组"))

    def test_compare_combination查指定组在不在且不传时行为不变(self):
        # 不传 expected_present：和以前一样只比成员、档位、推理档。
        缺失 = {"message": "组 a 成员不一致：期望 p/m；实际 缺失"}
        self.assertEqual(compare_combination({}, {}, {}, {}), [])
        self.assertEqual(compare_combination({"a": ["p/m"]}, {}, {}, {}), [缺失])
        # 传了：只查没声明成员的组在不在；声明了成员的仍按成员比，不重复报；同一个组点名两次只报一次。
        不存在 = {"message": "组 b 不存在：组合文件里有 group set b，magpie 里没有这个组"}
        self.assertEqual(compare_combination({}, {}, {}, {}, expected_present=["b"]), [不存在])
        self.assertEqual(compare_combination({}, {"b": ["p/m"]}, {}, {}, expected_present=["b"]), [])
        self.assertEqual(compare_combination({"a": ["p/m"]}, {}, {}, {}, expected_present=["a", "b", "b"]), [缺失, 不存在])
        self.assertEqual(compare_combination({"a": ["p/m"]}, {"a": ["p/m"]}, {}, {}, expected_present=["a"]), [])

    def test_别名都未单独设置时报不一致而非解析失败(self):
        from 体检 import check_combination
        输出 = {"groups": "  审查  group/review  order · stays turn  p/主:xhigh → p/备:xhigh\n",
              "claude": "  Claude Code  provider/model-a  ·  effort medium  ·  permission mode bypassPermissions  ~\\.claude\\settings.json\n"}
        组合 = {"member_specs": {"review": ["p/主:xhigh", "p/备:xhigh"]}, "claude": {"opus": "provider/model-b"}, "claude_effort": {}, "commands": []}
        with patch("体检.load_current_combination", return_value=组合), patch("体检.run_command", side_effect=lambda 命令, *_: 输出[命令[1]]):
            正常, 消息 = check_combination(30)
        self.assertFalse(正常)
        self.assertIn("档位 opus 不一致", 消息)
        self.assertIn("未单独设置", 消息)

    def test_所有成员必须解析且不得受ANSI影响(self):
        self.assertEqual(parse_magpie_groups_output("\x1b[32m名字 group/a order 来源/主:high → 来源/备:high\x1b[0m"), {"a": ["来源/主:high", "来源/备:high"]})


class 在跑worker测试(unittest.TestCase):
    def test_按任务状态计数远程无法核实存活的在跑也算(self):
        from 体检 import count_workers
        行 = [
            {"state": "ready", "liveness": "live", "terminalState": "active"},
            {"state": "succeeded", "liveness": "live", "terminalState": "retained"},
            *[{"state": "succeeded", "liveness": "exited", "terminalState": "retained"}] * 88,
            *[{"state": "stop_unknown", "liveness": "unverifiable", "terminalState": "retained"}] * 3,
            {"state": "ready", "liveness": "unverifiable", "terminalState": "retained"},
        ]
        self.assertEqual(count_workers(行), {"running": 2, "unknown": 0, "stop_unknown": 3, "exited": 88, "finished": 1})

    def test_达到上限异常且不确定项单列(self):
        from 体检 import count_workers, compare_worker_limit
        本机 = count_workers([{"state": "ready", "liveness": "live"}] * 4)
        远程 = {"示例远程": count_workers([{"state": "ready", "liveness": "live"}] * 3)}
        正常, 消息 = compare_worker_limit(本机, 远程, 7)
        self.assertFalse(正常)
        self.assertIn("已到上限，先别再派", 消息)
        正常, 消息 = compare_worker_limit(count_workers([{"liveness": "unverifiable"}]), {}, 7)
        self.assertTrue(正常)
        self.assertIn("状态不明 1", 消息)
        self.assertIn("本机账上 0（含从本机派到远程机的）/ 远程机自己账上 0，上限 7", 消息)

    def test_列表分页且本机不受当前会话绑定(self):
        import json
        from 体检 import check_workers
        页 = [
            {"ok": True, "result": {"scope": {"source": "all"}, "workers": [{"liveness": "live"}] * 2, "nextCursor": "下一页"}},
            {"ok": True, "result": {"scope": {"source": "all"}, "workers": [{"liveness": "live"}], "nextCursor": None}},
            {"ok": True, "result": {"scope": {"source": "all"}, "workers": [{"liveness": "live"}] * 4}},
        ]
        with patch("体检.run_command", side_effect=[json.dumps(项) for 项 in 页]) as 运行:
            正常, 消息 = check_workers({"远程环境": ["示例远程"], "worker上限": 7}, 30)
        self.assertFalse(正常)
        self.assertIn("本机账上 3（含从本机派到远程机的）/ 远程机自己账上 4，上限 7", 消息)
        self.assertIn("--cursor", 运行.call_args_list[1].args[0])
        self.assertIn("示例远程", 运行.call_args_list[2].args[0])
        self.assertEqual(运行.call_args_list[0].kwargs["environment_updates"], {"ORCA_AGENT_SESSION_ID": None})

    def test_首屏仍绑定时只重查一次并要求全程全机范围(self):
        import os
        from 体检 import check_workers
        局部 = '{"ok":true,"result":{"scope":{"source":"bound"},"workers":[{"state":"running"}]}}'
        全机 = '{"ok":true,"result":{"scope":{"source":"all"},"workers":[]}}'
        首屏 = 全机.replace('"workers"', '"nextCursor":"下页","workers"')
        未知 = '{"ok":true,"result":{"workers":[]}}'
        with patch.dict(os.environ, {'ORCA_TERMINAL_HANDLE': '示例', 'ORCA_USER_DATA_PATH': '示例'}, clear=True), \
                patch('体检.run_command', side_effect=[局部, 首屏, 全机]) as 运行:
            正常, _ = check_workers({'worker上限': 1}, 30)
            self.assertTrue(正常)
            self.assertEqual(运行.call_count, 3)
            for 调用 in 运行.call_args_list[1:]:
                清理 = 调用.kwargs['environment_updates']
                self.assertIn('ORCA_TERMINAL_HANDLE', 清理)
                self.assertNotIn('ORCA_USER_DATA_PATH', 清理)
            self.assertEqual(os.environ['ORCA_TERMINAL_HANDLE'], '示例')
        for 页 in ([局部, 局部], [局部, 未知], [局部, 首屏, 未知]):
            with self.subTest(页数=len(页)), patch('体检.run_command', side_effect=页) as 运行:
                with self.assertRaisesRegex(ValueError, '全机'):
                    check_workers({}, 30)
                self.assertEqual(运行.call_count, len(页))

    def test_全机查询按页报告具体原因且不泄露响应(self):
        import json
        from 体检 import check_workers, CommandFailure
        首屏 = json.dumps({'ok': True, 'result': {'workers': [], 'nextCursor': '私密值'}})
        for 字段, 原因 in [
            ({'scope': {'source': 'bound'}}, '当前会话'),
            ({'scope': {'source': 'flag'}}, '指定 Run'),
            ({'scope': {'source': '私密值'}}, '全机'),
            ({'scope': None}, 'scope'), ({'workers': None}, 'workers'),
            ({'workers': [{}, '私密值']}, '第 2 条'),
            ({'nextCursor': '私密值'}, '重复'), ({'nextCursor': ''}, '空'),
            ({'nextCursor': 1}, '字符串'),
        ]:
            响应 = json.dumps({'ok': True, 'result': {'workers': [], **字段}}, ensure_ascii=False)
            with self.subTest(原因=原因), patch('体检.run_command', side_effect=[首屏, 响应]) as 运行:
                with self.assertRaisesRegex(ValueError, f'local.*第 2 页.*{原因}') as 异常:
                    check_workers({}, 30)
                self.assertNotIn('私密值', str(异常.exception))
                self.assertEqual(运行.call_count, 2)
        for 返回, 原因 in [('私密值', 'JSON'), ('[]', '对象'), ('{}', 'ok'),
                         ('{"ok":true}', 'result'), ('{"ok":true,"result":{}}', 'workers'),
                         (CommandFailure('退出码 1'), '退出码 1'), (TimeoutError(), '超时')]:
            with self.subTest(原因=原因), patch('体检.run_command', side_effect=['{"ok":true,"result":{"workers":[]}}', 返回]):
                with self.assertRaisesRegex((ValueError, CommandFailure, TimeoutError), f'远端.*第 1 页.*{原因}'):
                    check_workers({'远程环境': ['远端']}, 30)

    def test_配置worker上限默认七且拒绝非正整数(self):
        from 组合解析 import load_config
        with tempfile.TemporaryDirectory() as 临时目录:
            文件 = Path(临时目录) / "配置.json"
            文件.write_text("{}", encoding="utf-8")
            self.assertEqual(load_config(文件)["worker上限"], 7)
            for 值 in ("7", 0, -1, 1.5, True):
                import json
                文件.write_text(json.dumps({"worker上限": 值}), encoding="utf-8")
                with self.assertRaises(ValueError):
                    load_config(文件)


class 额度规则测试(体检入口测试):
    def test_多账户取最大周用量不泄露账户(self):
        规则: ExtensionRule = {"名称": "Codex 周额度", "命令": ["magpie", "accounts", "codex"], "正则": r"\b7d\s+(\d+(?:\.\d+)?)%", "比较": ">=", "阈值": 70}
        with patch("体检.run_command", return_value="甲@example.com 7d 19%\n乙@example.com 7d 70%"):
            正常, 消息 = check_extension(规则, 30)
        self.assertFalse(正常)
        self.assertIn("70", 消息)
        self.assertNotIn("example.com", 消息)

    def test_没有匹配到额度必须报错(self):
        规则: ExtensionRule = {"名称": "额度", "命令": ["magpie", "accounts", "codex"], "正则": r"7d (\d+)%", "比较": ">=", "阈值": 70}
        with patch("体检.run_command", return_value="尚未加载额度"):
            with self.assertRaises(ValueError):
                check_extension(规则, 30)

    def test_mcp失败只列名称(self):
        输出 = "Checking MCP server health...\n正常: secret-command - ✓ Connected\n故障: https://不要输出 - ✗ Failed to connect\n"
        with patch("体检.run_command", return_value=输出):
            正常, 消息 = check_mcp(30)
        self.assertFalse(正常)
        self.assertIn("故障", 消息)
        self.assertNotIn("https", 消息)
        self.assertNotIn("secret", 消息)

    def test_错误的Orca应用字段应作为解析错误(self):
        with self.assertRaises(ValueError):
            _ = parse_orca_status('{"ok": true, "result": {"runtime": {}, "app": null}}')

    def test_一项超时仍执行其他项且隔离外部项目配置(self):
        项目 = self.家目录 / "外部项目"
        项目.mkdir()
        (项目 / ".dispatch.toml").write_text("version = [\n", encoding="utf-8", newline="\n")
        with (
            contextlib.chdir(项目),
            patch("体检.Path.cwd", return_value=self.家目录),
            patch("体检.CONFIG_ROOT", self.家目录),
            patch("体检.shutil.which", side_effect=lambda 命令: 命令),
            patch("体检.check_magpie", side_effect=TimeoutError("超时")),
            patch("体检.check_combination", return_value=(True, "一致")),
            patch("体检.check_orca", return_value=(True, "运行中")),
            patch("体检.check_workers", return_value=(True, "空闲")),
            patch("体检.check_mcp", return_value=(True, "正常")) as 后项,
            patch("体检.run_command", return_value='{"ok":true,"result":{"automations":[]}}'),
            patch("sys.stdout", new_callable=io.StringIO) as 输出,
        ):
            self.assertEqual(main([]), 1)
            后项.assert_called_once()
        self.assertIn("✗ magpie：超时", 输出.getvalue())
        self.assertIn("✓ 派活配置：没有个人或项目配置，使用默认约定", 输出.getvalue())


class 基础档体检测试(体检入口测试):
    def test_Codex速度档紧接Orca且极速时只增加一项异常(self):
        root = self.orca_database.parent
        for tier in (None, "ultrafast"):
            with self.subTest(tier=tier):
                if tier:
                    create_state_db(self.orca_database, orca_settings(tier))
                with patch("体检.CONFIG_ROOT", root), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=root), patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(main([]), 1)
                lines = output.getvalue().splitlines()
                speed_line = lines[lines.index("✗ Orca：v4 需要 Orca，没装") + 1]
                if tier:
                    self.assertTrue(speed_line.startswith("✗ Codex 速度档："))
                    self.assertIn("ultrafast（模型 示例来源/合成模型）", speed_line)
                    self.assertEqual(lines[-1], "汇总：6/13 项正常，7 项异常")
                else:
                    self.assertEqual(speed_line, "✓ Codex 速度档：没找到 Orca 的状态库，跳过")
                    self.assertEqual(lines[-1], "汇总：7/13 项正常，6 项异常")

    def test_Codex速度档读不了状态库时报异常(self):
        root = self.orca_database.parent
        self.orca_database.write_text("无效数据库", encoding="utf-8")
        with patch("体检.CONFIG_ROOT", root), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=root), patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(main([]), 1)
        lines = output.getvalue().splitlines()
        speed_line = lines[lines.index("✗ Orca：v4 需要 Orca，没装") + 1]
        self.assertTrue(speed_line.startswith("✗ Codex 速度档：读不了 Orca 的状态库，没查到"))
        self.assertIn("file is not a database", speed_line)
        self.assertEqual(lines[-1], "汇总：6/13 项正常，7 项异常")

    def test_已装命令运行失败仍异常且坏检查配置不被放过(self):
        with tempfile.TemporaryDirectory() as 临时, patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": 临时}):
            根 = Path(临时)
            组合目录 = 根 / "组合"
            组合目录.mkdir()
            _ = (组合目录 / "当前组合.txt").write_text("示例\n", encoding="utf-8")
            _ = (组合目录 / "示例.txt").write_text("magpie group add g models=p/m\n", encoding="utf-8")
            with patch("体检.CONFIG_ROOT", 根), patch("体检.shutil.which", return_value="已安装"), patch("体检.run_command", side_effect=CommandFailure("命令失败，退出码 9")) as 命令, patch("体检.Path.cwd", return_value=根), patch("sys.stdout", new_callable=io.StringIO) as 输出:
                self.assertEqual(main([]), 1)
                self.assertIn(["magpie", "groups"], [调用.args[0] for 调用 in 命令.call_args_list])
                self.assertIn("命令失败，退出码 9", 输出.getvalue())
                self.assertNotIn("跳过（没装", 输出.getvalue())
            _ = (根 / "检查配置.json").write_text("损坏的 JSON", encoding="utf-8")
            with patch("体检.CONFIG_ROOT", 根), patch("体检.run_command") as 命令, patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(main([]), 2)
                命令.assert_not_called()

    def test_远程与扩展依赖缺命令也跳过(self):
        import json
        with tempfile.TemporaryDirectory() as 临时:
            根 = Path(临时)
            (根 / "检查配置.json").write_text(json.dumps({"远程环境": ["测试机"], "扩展检查": [{"名称": "额度", "命令": ["magpie", "accounts"], "正则": "(\\d+)", "阈值": 70}]}), encoding="utf-8")
            with patch("体检.CONFIG_ROOT", 根), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=根), patch("体检.run_command") as 命令, patch("sys.stdout", new_callable=io.StringIO) as 输出:
                self.assertEqual(main([]), 1)
                命令.assert_not_called()
                self.assertIn("远程 测试机：跳过（没装 orca）", 输出.getvalue())
                self.assertIn("额度：跳过（没装 magpie）", 输出.getvalue())

    def test_缺必装工具时三项均报异常(self):
        根 = self.家目录
        with patch("体检.CONFIG_ROOT", 根), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=根), patch("体检.run_command") as 命令, patch("sys.stdout", new_callable=io.StringIO) as 输出:
            self.assertEqual(main([]), 1)
            命令.assert_not_called()
        行 = 输出.getvalue().splitlines()
        self.assertIn("没有 检查配置.json，用默认值", 行)
        self.assertIn("✗ magpie：v4 需要 magpie，没装", 行)
        self.assertIn("✗ 组合一致：v4 需要 magpie，没装", 行)
        self.assertIn("✗ Orca：v4 需要 Orca，没装", 行)
        self.assertIn("✓ MCP：跳过（没装 claude）", 行)

    def test_派活配置缺省原生方式的非法Claude模型算异常(self):
        with tempfile.TemporaryDirectory() as 临时:
            根 = Path(临时)
            (根 / "config.toml").write_text('version=1\n[roles.reviewer]\nhost="claude-code"\nmodel="group/impl"\n', encoding="utf-8")
            with patch("体检.CONFIG_ROOT", 根), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=根), patch("sys.stdout", new_callable=io.StringIO) as 输出:
                self.assertEqual(main([]), 1)
                self.assertIn("✗ 派活配置", 输出.getvalue())
                self.assertIn("roles.reviewer.model", 输出.getvalue())
                self.assertIn("共 1 条，跑 生效配置.py 看全部", 输出.getvalue())

    def test_派活配置出错列首条和总数(self):
        with tempfile.TemporaryDirectory() as 临时:
            根 = Path(临时)
            (根 / "config.toml").write_text('version=2\nmax_workers=3\n', encoding="utf-8")
            with patch("体检.CONFIG_ROOT", 根), patch("体检.shutil.which", return_value=None), patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": str(根)}), patch("体检.Path.cwd", return_value=根), patch("sys.stdout", new_callable=io.StringIO) as 输出:
                self.assertEqual(main([]), 1)
                self.assertIn("✗ 派活配置", 输出.getvalue())
                self.assertIn("共 2 条，跑 生效配置.py 看全部", 输出.getvalue())


# 按 Orca automations list --json 的结构构造的合成回执。
自动化列表片段 = r"""{
  "ok": true,
  "result": {
    "automations": [
      {
        "id": "00000000-0000-4000-8000-000000000001",
        "name": "落点检查（每小时）",
        "prompt": "",
        "precheck": {
          "command": "python C:\\Users\\示例用户\\.claude\\skills\\dispatch\\脚本\\落点检查.py --precheck",
          "timeoutSeconds": 120
        }
      }
    ],
    "items": [{"automationId": "00000000-0000-4000-8000-000000000001", "selector": {"kind": "self"}}],
    "orphanCount": 0
  }
}"""


class V4体检测试(体检入口测试):
    def 运行体检(self, 列表: str | Exception = '{"ok":true,"result":{"automations":[]}}') -> tuple[int, str]:
        Orca命令 = "指定的 Orca.exe"
        with (
            patch.dict("os.environ", {"ORCA_CLI_COMMAND": Orca命令}),
            patch("体检.CONFIG_ROOT", self.家目录),
            patch("体检.Path.cwd", return_value=self.家目录),
            patch("体检.shutil.which", side_effect=lambda 命令: None if 命令 == "orca" else 命令),
            patch("体检.check_magpie", return_value=(True, "正常")),
            patch("体检.check_combination", return_value=(True, "一致")),
            patch("体检.check_orca", return_value=(True, "运行中")),
            patch("体检.check_workers", return_value=(True, "空闲")),
            patch("体检.check_main_bot_models", return_value=(True, "正常")),
            patch("体检.check_mcp", return_value=(True, "正常")),
            patch("体检.run_command", return_value=列表, side_effect=列表 if isinstance(列表, Exception) else None) as 运行,
            patch("sys.stdout", new_callable=io.StringIO) as 输出,
        ):
            退出码 = main([])
        运行.assert_called_once()
        self.assertEqual(运行.call_args.args[0][:4], [Orca命令, "automations", "list", "--json"])
        return 退出码, 输出.getvalue()

    def test_没有bot装技能时提示安装(self):
        (self.家目录 / ".orca" / "bots" / "空 bot" / "skills").mkdir(parents=True)
        退出码, 输出 = self.运行体检()
        self.assertEqual(退出码, 1)
        self.assertIn("✗ bot 技能：还没有 bot 装过派活技能，跑 安装.py --bot <名字>", 输出)

    def test_bot技能和SOUL版本一致时汇总版本和短提交(self):
        self.安装bot("项目")
        self.安装bot("框架")
        退出码, 输出 = self.运行体检()
        self.assertEqual(退出码, 0)
        self.assertIn("✓ Orca：运行中", 输出)
        self.assertIn("✓ bot 技能：2 个 bot，版本 4.0.0，提交 1234567", 输出)
        self.assertNotIn("123456789abc", 输出)

    def test_bot只安装了部分技能时报异常并列出缺失目录(self):
        for 名 in ("dispatch", "dispatch-retro", "dispatch-feedback"):
            with self.subTest(缺失=名):
                bot名 = f"缺少{名}"
                技能根 = self.安装bot(bot名).parents[1]
                if 名 == "dispatch":
                    (技能根 / 名 / "安装信息.json").unlink()
                (技能根 / 名).rmdir()
                退出码, 输出 = self.运行体检()
                self.assertEqual(退出码, 1)
                self.assertIn("✗ bot 技能：", 输出)
                self.assertIn(f"{bot名} bot：缺少技能目录 {名}", 输出)

    def test_bot技能接受空提交(self):
        self.安装bot("项目", 提交=None)
        退出码, 输出 = self.运行体检()
        self.assertEqual(退出码, 0)
        self.assertIn("✓ bot 技能：1 个 bot，版本 4.0.0，提交 null", 输出)

    def test_bot技能版本或完整提交不同均列出每个bot(self):
        self.安装bot("项目")
        安装信息 = self.安装bot("框架", 版本="4.1.0", 提交=None, SOUL版本="4.1.0")
        for 版本, 提交, 短提交 in (("4.1.0", None, "null"), ("4.0.0", "1234567abcde", "1234567")):
            with self.subTest(版本=版本, 提交=提交):
                _ = 安装信息.write_text(json.dumps({"版本": 版本, "提交": 提交, "时间": "2026-11-29T00:00:00Z"}), encoding="utf-8")
                _ = (安装信息.parents[2] / "SOUL.md").write_text(
                    f"<!-- dispatch:begin {版本} -->\n<!-- dispatch:end -->\n", encoding="utf-8", newline="\n",
                )
                退出码, 输出 = self.运行体检()
                self.assertEqual(退出码, 1)
                self.assertIn("✗ bot 技能：", 输出)
                self.assertIn("版本或提交不一致", 输出)
                self.assertIn("项目 bot：版本 4.0.0，提交 1234567", 输出)
                self.assertIn(f"框架 bot：版本 {版本}，提交 {短提交}", 输出)
                self.assertNotIn("1234567abcde", 输出)

    def test_bot技能缺文件或损坏均列出每个bot(self):
        self.安装bot("正常")
        self.安装bot("缺文件").unlink()
        self.安装bot("损坏").write_text("{", encoding="utf-8")
        self.安装bot("字段有误").write_text('{"版本":"4.0.0","提交":42}', encoding="utf-8")
        退出码, 输出 = self.运行体检()
        self.assertEqual(退出码, 1)
        self.assertIn("✗ bot 技能：", 输出)
        self.assertIn("正常 bot：版本 4.0.0，提交 1234567", 输出)
        self.assertRegex(输出, "缺文件 bot：版本 .*提交 .*缺少 安装信息.json")
        self.assertRegex(输出, "损坏 bot：版本 .*提交 .*损坏")
        self.assertRegex(输出, "字段有误 bot：版本 .*提交 .*损坏")

    def test_SOUL缺标记或版本不同提示写SOUL(self):
        self.安装bot("旧标记", SOUL版本="3.0.0")
        self.安装bot("无标记", SOUL版本=None)
        退出码, 输出 = self.运行体检()
        self.assertEqual(退出码, 1)
        self.assertIn("✗ bot 技能：", 输出)
        self.assertIn("旧标记 bot 的 SOUL.md 标记版本 3.0.0", 输出)
        self.assertIn("无标记 bot 的 SOUL.md 没有派活标记", 输出)
        self.assertIn("--写SOUL", 输出)

    def test_SOUL残缺重复或顺序错误都报异常(self):
        安装信息 = self.安装bot("标记异常")
        文件 = 安装信息.parents[2] / "SOUL.md"
        开头 = "<!-- dispatch:begin 4.0.0 -->\n"
        结尾 = "<!-- dispatch:end -->\n"
        for 内容 in (开头, 结尾, 开头 * 2 + 结尾, 结尾 + 开头):
            with self.subTest(内容=内容):
                文件.write_text(内容, encoding="utf-8", newline="\n")
                退出码, 输出 = self.运行体检()
                self.assertEqual(退出码, 1)
                self.assertIn("✗ bot 技能：", 输出)
                self.assertIn("标记异常 bot 的 SOUL.md 派活片段标记残缺、重复或顺序错误", 输出)
                self.assertIn("--写SOUL", 输出)

    def test_三个旧技能路径都报异常且排除相似名称(self):
        self.安装bot("项目")
        列表 = json.loads(自动化列表片段)
        自动化们 = 列表["result"]["automations"]
        自动化们.extend([
            {"id": "示例1", "name": "旧复盘", "prompt": "读 ~/.agents/skills/dispatch-retro/SKILL.md"},
            {"id": "示例2", "name": "旧反馈", "prompt": "", "precheck": {"command": r"读 C:\\示例\\.claude\\skills\\dispatch-feedback\\SKILL.md"}},
        ])
        for 序号, 后缀 in enumerate(("2", "x", ".", ".bak", "-extra")):
            for 名 in ("dispatch", "dispatch-retro", "dispatch-feedback"):
                自动化们.append({"id": f"相似{序号}-{名}", "name": "相似名称", "prompt": f"读 ~/.claude/skills/{名}{后缀}"})
        退出码, 输出 = self.运行体检(json.dumps(列表))
        self.assertEqual(退出码, 1)
        self.assertIn("✗ 旧路径引用：", 输出)
        for 名 in ("落点检查（每小时）", "旧复盘（示例1）", "旧反馈（示例2）"):
            self.assertIn(名, 输出)
        self.assertNotIn("相似名称", 输出)

    def test_自动化预检和提示词引用旧路径时报告名字和id(self):
        self.安装bot("项目")
        列表 = json.loads(自动化列表片段)
        列表["result"]["automations"].append({"id": "提示词示例", "name": "复查", "prompt": "读 ~/.agents/skills/dispatch/SKILL.md", "precheck": None})
        退出码, 输出 = self.运行体检(json.dumps(列表))
        self.assertEqual(退出码, 1)
        self.assertIn("✗ 旧路径引用：", 输出)
        self.assertIn("落点检查（每小时）（00000000-0000-4000-8000-000000000001）", 输出)
        self.assertIn("复查（提示词示例）", 输出)
        self.assertIn("bot 目录", 输出)
        self.assertNotIn("读 ~/", 输出)
        self.assertNotIn("--precheck", 输出)

    def test_自动化使用bot路径时通过(self):
        self.安装bot("项目")
        列表 = json.loads(自动化列表片段)
        自动化 = 列表["result"]["automations"][0]
        自动化["precheck"]["command"] = "python ~/.orca/bots/项目/skills/dispatch/脚本/落点检查.py"
        自动化["prompt"] = "读 ~/.orca/bots/项目/skills/dispatch/SKILL.md"
        退出码, 输出 = self.运行体检(json.dumps(列表))
        self.assertEqual(退出码, 0)
        self.assertIn("✓ 旧路径引用：", 输出)

    def test_自动化列表读不到时报异常且仍检查旧副本(self):
        self.安装bot("项目")
        (self.家目录 / ".claude" / "skills" / "dispatch").mkdir(parents=True)
        (self.家目录 / ".agents" / "skills" / "dispatch-feedback").mkdir(parents=True)
        for 列表, 预期退出码, 提示 in (
            (CommandFailure("命令 orca 失败，退出码 9"), 1, "退出码 9"),
            ('{"ok":true,"result":{"automations":null}}', 2, "无法解析 Orca 自动化列表 JSON"),
        ):
            with self.subTest(预期退出码=预期退出码):
                退出码, 输出 = self.运行体检(列表)
                self.assertEqual(退出码, 预期退出码)
                self.assertRegex(输出, f"✗ 旧路径引用：.*{提示}")
                self.assertIn("✗ 旧技能副本：", 输出)
                self.assertIn("~/.claude/skills/dispatch", 输出)
                self.assertIn("~/.agents/skills/dispatch-feedback", 输出)
                self.assertIn("安装.py --清理旧技能", 输出)


class 主bot模型测试(体检入口测试):
    现在 = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
    worker提示 = (
        "You are working inside Orca, a multi-agent IDE. You are a dispatched worker.\n"
        "Your task ID is: task_example\n\n=== CLI COMMANDS ===\n"
        "orca orchestration send --type worker_done --task-id task_example --dispatch-id ctx_example\n"
    )

    def 建bot(self, 目录名: str, 名字: str, 宿主: str) -> Path:
        bot = self.家目录 / ".orca" / "bots" / 目录名
        bot.mkdir(parents=True)
        _ = (bot / "bot.json").write_text(json.dumps({"name": 名字, "agent": 宿主}), encoding="utf-8")
        return bot

    def 写日志(self, 路径: Path, 行: Iterable[Mapping[str, object]], *, 修改时间: float | None = None) -> None:
        路径.parent.mkdir(parents=True, exist_ok=True)
        _ = 路径.write_text("".join(json.dumps(记录) + "\n" for 记录 in 行), encoding="utf-8", newline="\n")
        时刻 = self.现在.timestamp() if 修改时间 is None else 修改时间
        os.utime(路径, (时刻, 时刻))

    def Claude日志目录(self, 编码后的目录名: str) -> Path:
        前缀 = re.sub(r"[^A-Za-z0-9]", "-", str(self.家目录 / ".orca" / "bots"))
        return self.家目录 / ".claude" / "projects" / f"{前缀}-{编码后的目录名}"

    def Claude请求(self, bot: Path, 模型: str, 号: str, 时分: str, *, sidechain: bool = False) -> dict[str, object]:
        return {"type": "assistant", "cwd": str(bot), "timestamp": f"2026-11-29T{时分}:00Z", "isSidechain": sidechain,
                "message": {"id": 号, "model": 模型}}

    def Codex日志(self, bot: Path, 文件名: str, 模型: str, *, 来源: str | dict[str, object] = "vscode", worker: bool = False) -> None:
        元数据 = {"type": "session_meta", "payload": {"cwd": str(bot), "source": 来源, "thread_source": "user"}}
        轮次 = {"type": "turn_context", "timestamp": "2026-11-29T11:00:00Z", "payload": {"model": 模型, "turn_id": "示例轮次"}}
        用户消息 = {"type": "response_item", "payload": {"type": "message", "role": "user", "content": [
            {"type": "input_text", "text": self.worker提示 if worker else "开始处理事项"},
        ]}}
        日志 = self.家目录 / ".codex" / "sessions" / "2026" / "11" / "29" / f"rollout-{文件名}.jsonl"
        self.写日志(日志, [元数据, 轮次, 用户消息, 轮次])

    def 检查(self, 配置: dict[str, object]) -> tuple[bool, str]:
        from 体检 import check_main_bot_models
        return check_main_bot_models(配置, now=self.现在)

    def test_Claude只统计窗口内的主bot请求并列出模型首末时间(self):
        bot = self.建bot("示例.bot_1", "项目 bot", "claude")
        日志 = self.Claude日志目录("---bot-1")
        重复请求 = self.Claude请求(bot, "provider/model-b", "请求乙", "11:30")
        self.写日志(日志 / "主会话.jsonl", [
            self.Claude请求(bot, "provider/model-a", "请求甲", "10:00"),
            重复请求,
            self.Claude请求(bot, "provider/model-b", "请求丙", "10:30"),
            重复请求,
            self.Claude请求(bot, "不应出现/过期", "旧请求", "09:59"),
            self.Claude请求(bot, "不应出现/未来", "未来请求", "12:01"),
            self.Claude请求(bot / "worker", "不应出现/其他目录", "其他请求", "11:30"),
            self.Claude请求(bot, "不应出现/原生子代理", "子请求", "11:30", sidechain=True),
            self.Claude请求(bot, "<synthetic>", "合成响应", "11:30"),
        ])
        self.写日志(日志 / "派活会话.jsonl", [
            {"type": "user", "message": {"content": [{"type": "text", "text": self.worker提示}]}},
            self.Claude请求(bot, "不应出现/Orca-worker", "派活请求", "11:30"),
        ])
        旧文件 = 日志 / "修改时间超窗.jsonl"
        旧文件.write_bytes(bytes([0xff]))
        时刻 = self.现在.timestamp() - 3 * 3600
        os.utime(旧文件, (时刻, 时刻))
        正常, 说明 = self.检查({"主bot模型窗口小时": 2, "主bot模型": {"项目 bot": "provider/model-a", "*": "provider/model-b"}})
        self.assertFalse(正常)
        self.assertIn("项目 bot", 说明)
        self.assertIn("期望 provider/model-a", 说明)
        self.assertIn("provider/model-b 2 次（首 2026-11-29T10:30:00Z，末 2026-11-29T11:30:00Z）", 说明)
        self.assertNotIn("不应出现", 说明)
        self.assertNotIn("没查到", 说明)
        self.assertNotIn("<synthetic>", 说明)

    def test_Codex仅取bot工作目录内的非worker轮次并接受默认模型(self):
        bot = self.建bot("codex", "项目 Codex", "codex")
        self.建bot("其他宿主", "跳过我", "其他宿主")
        self.Codex日志(bot, "主会话", "provider/model-a")
        self.Codex日志(bot / "worker", "其他目录", "不应出现/其他目录")
        self.Codex日志(bot, "原生子代理", "不应出现/原生子代理", 来源={"subagent": {"thread_spawn": {}}})
        self.Codex日志(bot, "Orca-worker", "不应出现/Orca-worker", worker=True)
        正常, 说明 = self.检查({"主bot模型": {"*": "provider/model-a"}})
        self.assertTrue(正常)
        self.assertIn("1 个 bot", 说明)
        self.assertIn("项目 Codex", 说明)
        self.assertIn("provider/model-a", 说明)
        self.assertNotIn("不应出现", 说明)
        self.assertNotIn("跳过我", 说明)
        _, 说明 = self.检查({})
        self.assertIn("provider/model-a 1 次", 说明)

    def test_Codex观察到的模型都在数组内时通过(self):
        bot = self.建bot("codex", "项目 Codex", "codex")
        self.Codex日志(bot, "会话甲", "provider/model-a")
        self.Codex日志(bot, "会话乙", "provider/model-b")
        正常, 说明 = self.检查({"主bot模型": {
            "项目 Codex": ["provider/model-a", "provider/model-b", "provider/model-c"],
            "*": "provider/model-c",
        }})
        self.assertTrue(正常)
        self.assertIn("项目 Codex provider/model-a、provider/model-b", 说明)
        self.assertNotIn("provider/model-c", 说明)

    def test_Codex观察到数组外的模型时报告期望和观察结果(self):
        bot = self.建bot("codex", "项目 Codex", "codex")
        self.Codex日志(bot, "会话甲", "provider/model-a")
        self.Codex日志(bot, "会话乙", "provider/model-c")
        正常, 说明 = self.检查({"主bot模型": {"*": ["provider/model-a", "provider/model-b"]}})
        self.assertFalse(正常)
        self.assertIn("期望 provider/model-a 或 provider/model-b，发现其他模型", 说明)
        self.assertIn("provider/model-c 1 次", 说明)

    def test_主会话仅报告时换模型不报错且仍列出实际型号(self):
        bot = self.建bot("codex", "可选模型", "codex")
        self.Codex日志(bot, "会话甲", "provider/model-a")
        self.Codex日志(bot, "会话乙", "provider/model-b")
        配置: dict[str, object] = {"主bot模型": {"可选模型": "仅报告", "*": "provider/model-a"}}
        正常, 说明 = self.检查(配置)
        self.assertTrue(正常, 说明)
        self.assertIn("可选模型", 说明)
        self.assertIn("provider/model-a", 说明)
        self.assertIn("provider/model-b", 说明)

    def test_仅报告保留实际型号且不掩盖其他项目的异常或缺证(self):
        自选 = self.建bot("free", "自选", "codex")
        限定 = self.建bot("fixed", "限定", "codex")
        _ = self.建bot("idle", "暂无记录", "codex")
        self.Codex日志(自选, "自选", "provider/model-c")
        self.Codex日志(限定, "限定", "provider/model-b")
        正常, 说明 = self.检查({"主bot模型": {"*": "仅报告", "限定": ["provider/model-a"]}})
        self.assertFalse(正常)
        self.assertIn("限定：期望 provider/model-a", 说明)
        self.assertIn("暂无记录：没查到", 说明)
        self.assertIn("自选（仅报告） provider/model-c", 说明)

    def test_主bot模型拒绝空数组及非字符串或空白元素(self):
        for 模型配置 in ([], ["provider/model-a", 123], [""], ["  "], "", "  "):
            with self.subTest(模型配置=模型配置):
                with self.assertRaisesRegex(ValueError, r"bot 名字到非空模型名（或模型名数组）的对象"):
                    self.检查({"主bot模型": {"*": 模型配置}})

    def test_没配期望模型要列分布且没有请求也报原因(self):
        bot = self.建bot("main", "有记录", "claude")
        self.建bot("idle", "没有请求", "codex")
        self.写日志(self.Claude日志目录("main") / "主会话.jsonl", [
            self.Claude请求(bot, "provider/model-a", "请求甲", "11:30"),
        ])
        正常, 说明 = self.检查({})
        self.assertFalse(正常)
        self.assertIn("有记录：未配置", 说明)
        self.assertIn("provider/model-a 1 次", 说明)
        self.assertIn("检查配置.json", 说明)
        self.assertIn("没有请求：没查到：", 说明)

    def test_读不到Claude日志须报告原因(self):
        self.建bot("main", "项目 bot", "claude")
        路径 = self.Claude日志目录("main") / "损坏.jsonl"
        self.写日志(路径, [])
        路径.write_bytes(bytes([0xff]))
        os.utime(路径, (self.现在.timestamp(), self.现在.timestamp()))
        正常, 说明 = self.检查({"主bot模型": {"*": "provider/model-a"}})
        self.assertFalse(正常)
        self.assertIn("项目 bot：没查到：", 说明)
        self.assertIn("无法读取", 说明)


if __name__ == "__main__":
    unittest.main()
