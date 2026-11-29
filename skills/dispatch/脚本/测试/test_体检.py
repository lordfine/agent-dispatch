"""体检的组合比对、额度规则和子项隔离测试。"""

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from 组合解析 import CommandFailure, parse_magpie_groups_output, parse_magpie_claude_output
from 体检 import check_extension, check_mcp, compare_combination, main, parse_orca_status
from test_Codex速度档 import create_state_db, orca_settings


class 体检入口测试(unittest.TestCase):
    def setUp(self):
        临时目录 = tempfile.TemporaryDirectory()
        self.addCleanup(临时目录.cleanup)
        self.orca_database = Path(临时目录.name) / "profile-state.db"
        环境 = patch.dict("os.environ", {
            "DISPATCH_ORCA_STATE_DB": "",
            "CODEX_HOME": 临时目录.name,
            "DISPATCH_CONFIG_DIR": 临时目录.name,
        })
        环境.start()
        self.addCleanup(环境.stop)
        状态库发现 = patch("Codex速度档._orca_databases", return_value=[self.orca_database])
        状态库发现.start()
        self.addCleanup(状态库发现.stop)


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
              "claude": "  Claude Code  来源乙/deepseek-flash  ·  effort medium  ·  permission mode bypassPermissions  ~\\.claude\\settings.json\n"}
        组合 = {"member_specs": {"review": ["p/主:xhigh", "p/备:xhigh"]}, "claude": {"opus": "来源乙/glm-5.4"}, "claude_effort": {}, "commands": []}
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
        规则 = {"名称": "Codex 周额度", "命令": ["magpie", "accounts", "codex"], "正则": r"\b7d\s+(\d+(?:\.\d+)?)%", "比较": ">=", "阈值": 70}
        with patch("体检.run_command", return_value="甲@example.com 7d 19%\n乙@example.com 7d 70%"):
            正常, 消息 = check_extension(规则, 30)
        self.assertFalse(正常)
        self.assertIn("70", 消息)
        self.assertNotIn("example.com", 消息)

    def test_没有匹配到额度必须报错(self):
        规则 = {"名称": "额度", "命令": ["magpie", "accounts", "codex"], "正则": r"7d (\d+)%", "比较": ">=", "阈值": 70}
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
            parse_orca_status('{"ok": true, "result": {"runtime": {}, "app": null}}')

    def test_一项超时仍然执行其他项(self):
        with tempfile.TemporaryDirectory() as 临时目录:
            配置 = {"检查超时秒": 30, "远程环境": [], "扩展检查": []}
            with patch("体检.CONFIG_ROOT", Path(临时目录)), patch("体检.shutil.which", side_effect=lambda 命令: 命令), patch("体检.load_config", return_value=配置), patch("体检.load_current_combination", return_value={"groups": {}, "member_specs": {}, "claude": {}}), patch("体检.check_magpie", side_effect=TimeoutError("超时")), patch("体检.check_combination", return_value=(True, "一致")), patch("体检.check_orca", return_value=(True, "运行中")), patch("体检.check_workers", return_value=(True, "空闲")), patch("体检.check_mcp", return_value=(True, "正常")) as 后项, patch("体检.STATE_ROOT", Path(临时目录)), patch("sys.stdout", new_callable=io.StringIO):
                self.assertEqual(main([]), 1)
                后项.assert_called_once()


class 基础档体检测试(体检入口测试):
    def test_Codex速度档紧接Orca且极速时只增加一项异常(self):
        root = self.orca_database.parent
        for tier in (None, "ultrafast"):
            with self.subTest(tier=tier):
                if tier:
                    create_state_db(self.orca_database, orca_settings(tier))
                with patch("体检.CONFIG_ROOT", root), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=root), patch("sys.stdout", new_callable=io.StringIO) as output:
                    self.assertEqual(main([]), 1 if tier else 0)
                lines = output.getvalue().splitlines()
                speed_line = lines[lines.index("✓ Orca：跳过（没装 orca）") + 1]
                if tier:
                    self.assertTrue(speed_line.startswith("✗ Codex 速度档："))
                    self.assertIn("ultrafast（模型 示例来源/合成模型）", speed_line)
                    self.assertEqual(lines[-1], "汇总：8/9 项正常，1 项异常")
                else:
                    self.assertEqual(speed_line, "✓ Codex 速度档：没找到 Orca 的状态库，跳过")
                    self.assertEqual(lines[-1], "汇总：9/9 项正常，0 项异常")

    def test_Codex速度档读不了状态库时报异常(self):
        root = self.orca_database.parent
        self.orca_database.write_text("无效数据库", encoding="utf-8")
        with patch("体检.CONFIG_ROOT", root), patch("体检.shutil.which", return_value=None), patch("体检.Path.cwd", return_value=root), patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(main([]), 1)
        lines = output.getvalue().splitlines()
        speed_line = lines[lines.index("✓ Orca：跳过（没装 orca）") + 1]
        self.assertTrue(speed_line.startswith("✗ Codex 速度档：读不了 Orca 的状态库，没查到"))
        self.assertIn("file is not a database", speed_line)
        self.assertEqual(lines[-1], "汇总：8/9 项正常，1 项异常")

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
                self.assertEqual(main([]), 0)
                命令.assert_not_called()
                self.assertIn("远程 测试机：跳过（没装 orca）", 输出.getvalue())
                self.assertIn("额度：跳过（没装 magpie）", 输出.getvalue())

    def test_缺检查配置和工具仍正常且全跳过(self):
        with tempfile.TemporaryDirectory() as 临时:
            根 = Path(临时)
            with patch("体检.CONFIG_ROOT", 根), patch("体检.shutil.which", return_value=None), patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": str(根)}), patch("体检.Path.cwd", return_value=根), patch("体检.run_command") as 命令, patch("sys.stdout", new_callable=io.StringIO) as 输出:
                self.assertEqual(main([]), 0)
                命令.assert_not_called()
                self.assertIn("没有 检查配置.json，用默认值", 输出.getvalue())
                for 名 in ("magpie", "orca", "claude"):
                    self.assertIn(f"跳过（没装 {名}）", 输出.getvalue())
                self.assertIn("派活配置", 输出.getvalue())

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


if __name__ == "__main__":
    unittest.main()
