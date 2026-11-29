"""用假的 CSV 和临时状态验证落点与去重，不调用任何模型。"""

import base64
import csv
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from 落点检查 import analyze_usage, filter_notification_groups, main, parse_usage_csv, show_toast


class 落点补充统计测试(unittest.TestCase):
    def test_日志导入行在所有统计前排除(self):
        from 落点检查 import filter_request_rows
        行 = [{"source": "log", "status": "200", "requested_model": "group/a", "provider": "p", "served_model": "越界"},
              {"source": "", "status": "200", "requested_model": "group/a", "provider": "p", "served_model": "主"}]
        self.assertEqual(filter_request_rows(行), [行[1]])
        self.assertEqual(analyze_usage(行, {"a": ["p/主"]}), [])

    def test_直接模型按会话去重排除主会话和组请求(self):
        from 落点检查 import count_direct_model_sessions
        from 组合解析 import parse_magpie_claude_main_model
        主模型 = parse_magpie_claude_main_model("Claude Code p/main[1m] · effort — · opus group/impl · auto mode group/impl-lite")
        self.assertEqual(主模型, "p/main")
        行 = [
            {"requested_model": "p/直接", "session": "甲", "status": "200"},
            {"requested_model": "p/直接", "session": "甲", "status": "200"},
            {"requested_model": "p/直接", "session": "乙", "status": "500"},
            {"requested_model": "p/缺标识", "session": "", "status": "200"},
            {"requested_model": "p/main[1m]", "session": "主"},
            {"requested_model": "main", "session": "主"},
            {"requested_model": "group/a", "session": "组"},
            {"requested_model": "p/直接", "session": "丙", "source": "log"},
        ]
        self.assertEqual(count_direct_model_sessions(行, 主模型), {
            "p/直接": {"sessions": 2, "requests": 3, "missing_sessions": 0},
            "p/缺标识": {"sessions": 0, "requests": 1, "missing_sessions": 1},
        })

    def test_兜底告警保留每个落点的明细计数(self):
        行 = [{"requested_model": "group/a", "provider": "p", "served_model": 名, "status": "200"} for 名 in ["主"] * 6 + ["备"] * 4 + ["组外"]]
        问题 = analyze_usage(行, {"a": ["p/主", "p/备"]})
        消息 = next(项["message"] for 项 in 问题 if 项["type"] == "fallback_ratio")
        for 明细 in ("p/主（6 次）", "p/备（4 次）", "p/组外（1 次）"):
            self.assertIn(明细, 消息)

    def test_直接派法独立展示且不改变precheck退出行为(self):
        组合 = {"groups": {"a": ["p/主"]}}
        配置 = {"检查超时秒": 30, "落点检查": {"兜底最少请求数": 10, "兜底占比阈值": 0.3}}
        CSV = "requested_model,provider,served_model,status,session,source\np/直接,p,直接,200,甲,\n"
        for 参数, 预期退出码 in ((["--不通知"], 0), (["--precheck", "--不通知"], 1)):
            with patch("落点检查.load_config", return_value=配置), patch("落点检查.load_current_combination", return_value=组合), patch("落点检查.run_command", side_effect=[CSV, "Claude Code p/main · opus group/a"]), patch("sys.stdout", new_callable=io.StringIO) as 输出:
                self.assertEqual(main(参数), 预期退出码)
            self.assertIn("直接写模型名的派法", 输出.getvalue())
            self.assertIn("p/直接：1 个会话", 输出.getvalue())


class 落点判定测试(unittest.TestCase):
    def test_CSV识别越界和兜底且忽略失败与直接请求(self):
        表头 = "requested_model,provider,served_model,model,status\n"
        文本 = 表头 + (
            "group/research,codex,主模型,,200\n" * 6
            + "group/research,codex,,兜底,201\n" * 4
            + "group/research,来源乙,越界,,200\n"
            + "group/research,来源乙,失败,,500\n"
            + "codex/主模型,来源乙,直接请求,,200\n"
        )
        问题 = analyze_usage(parse_usage_csv(文本), {"research": ["codex/主模型:high:fast", "codex/兜底"]})
        self.assertEqual({项["type"] for 项 in 问题}, {"out_of_group", "fallback_ratio"})
        self.assertIn("共 11 次", 问题[1]["message"])
        self.assertNotIn("失败", str(问题))

    def test_后备池组的底层模型属于角色组(self):
        行 = [{"requested_model": "group/review", "provider": "p", "served_model": "池模型", "status": "200"}]
        组合 = {"review": ["p/主模型", "group/外层池"], "外层池": ["group/内层池"], "内层池": ["p/池模型:high"]}
        self.assertEqual(analyze_usage(行, 组合), [])

    def test_第一顺位池中的不同模型均算第一顺位且防环(self):
        行 = [{"requested_model": "group/review", "provider": "p", "served_model": 名, "status": "200"}
              for 名 in ["主甲"] * 4 + ["主乙"] * 3 + ["备"] * 4]
        组合 = {"review": ["group/主池", "p/备"], "主池": ["group/review", "p/主甲:high", "group/内层池"],
              "内层池": ["p/主乙:medium", "group/主池"]}
        问题 = analyze_usage(行, 组合)
        self.assertEqual([项["type"] for 项 in 问题], ["fallback_ratio"])
        self.assertIn("非第一顺位 4 次（36.4%", 问题[0]["message"])

    def test_有池组时仍报告真正的组外模型(self):
        行 = [{"requested_model": "group/review", "provider": "p", "served_model": 名, "status": "200"} for 名 in ("池模型", "组外")]
        组合 = {"review": ["group/主池"], "主池": ["p/池模型:high"]}
        self.assertEqual(analyze_usage(行, 组合), [
            {"type": "out_of_group", "group": "review", "message": "落点异常：组 review 落到组外成员 p/组外（1 次）"},
        ])

    def test_请求数和占比阈值均严格大于(self):
        行 = list(csv.DictReader(io.StringIO("requested_model,provider,model,status\n" + "group/a,p,备,200\n" * 3 + "group/a,p,主,200\n" * 7)))
        self.assertEqual(analyze_usage(行, {"a": ["p/主", "p/备"]}), [])
        self.assertEqual(analyze_usage(行, {"a": ["p/主", "p/备"]}, fallback_min_requests=9), [])

    def test_未知组不能静默放过(self):
        问题 = analyze_usage([{"requested_model": "group/旧组", "provider": "p", "model": "m", "status": "200"}], {"新组": ["p/m"]})
        self.assertEqual(问题[0]["group"], "旧组")

    def test_无效状态不算成功请求(self):
        行 = [{"requested_model": "group/a", "provider": "p", "model": "越界", "status": 值} for 值 in ("20", "2000", "2xx", "", "500")]
        self.assertEqual(analyze_usage(行, {"a": ["p/主"]}), [])

    def test_带1m后缀的组请求按归一化组名判断(self):
        行 = [{"requested_model": "group/research[1m]", "provider": "p", "model": "主", "status": "200"}]
        self.assertEqual(analyze_usage(行, {"research": ["p/主"]}), [])

    def test_参数缩写不能误启用precheck且help不返回0(self):
        with patch("落点检查.load_config") as 配置:
            self.assertNotEqual(main(["--pre"]), 0)
            配置.assert_not_called()
        with patch("落点检查.load_config") as 配置:
            self.assertNotEqual(main(["--precheck", "--help"]), 0)
            配置.assert_not_called()

    def test_成功请求缺少落点字段必须报错(self):
        with self.assertRaises(ValueError):
            analyze_usage([{"requested_model": "group/a", "provider": "p", "status": "200"}], {"a": ["p/主"]})

    def test_CSV表头缺失必须报错(self):
        with self.assertRaises(ValueError):
            parse_usage_csv("错误的输出\n")

    def test_precheck脚本错误也必须退出1(self):
        with patch("落点检查.load_config", side_effect=ValueError("配置损坏")), patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(main(["--precheck", "--不通知"]), 1)

    def test_GBK环境运行两个入口不崩溃且退出码符合约定(self):
        脚本目录 = Path(__file__).resolve().parents[1]
        根 = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (根 / "检查配置.json").write_text("{}", encoding="utf-8")
        组合目录 = 根 / "组合"
        组合目录.mkdir()
        (组合目录 / "当前组合.txt").write_text("示例\n", encoding="utf-8")
        (组合目录 / "示例.txt").write_text("magpie group add g models=p/m\n", encoding="utf-8")
        环境 = dict(
            os.environ,
            HOME=str(根),
            USERPROFILE=str(根),
            APPDATA=str(根 / "应用数据"),
            XDG_CONFIG_HOME=str(根 / "应用配置"),
            CODEX_HOME=str(根 / ".codex"),
            DISPATCH_CONFIG_DIR=str(根),
            DISPATCH_ORCA_STATE_DB="",
            ORCA_CLI_COMMAND="",
            ORCA_DEV_REPO_ROOT="",
            PATH=str(根),
            PYTHONIOENCODING="gbk",
        )
        注入代码 = r"""
import runpy
import sys
from pathlib import Path
from unittest.mock import patch

目录, 注入异常, 脚本, *参数 = sys.argv[1:]
assert Path.home().resolve() == Path.cwd().resolve()
sys.path.insert(0, 目录)
sys.argv = [脚本, *参数]
输出 = {
    ("magpie", "claude"): "Claude Code p/main\n",
    ("magpie", "groups"): "  示例组  group/g  order  p/m\n",
    ("magpie", "usage", "--csv", "--last", "1h"): "requested_model,provider,served_model,status\ngroup/g,p,m,200\n",
}
with patch("shutil.which", side_effect=lambda 名字: 名字 if 名字 == "magpie" else None), patch(
    "组合解析.run_command", side_effect=lambda 命令, *参数: 输出[tuple(命令)]
):
    if 注入异常 == "是":
        with patch("组合解析.load_config", side_effect=KeyError("不得输出的异常内容")):
            runpy.run_path(脚本, run_name="__main__")
    else:
        runpy.run_path(脚本, run_name="__main__")
"""

        def 运行入口(文件名, *参数, 注入异常="否"):
            return subprocess.run(
                [sys.executable, "-B", "-c", 注入代码, str(脚本目录), 注入异常, str(脚本目录 / 文件名), *参数],
                cwd=根, env=环境, capture_output=True, timeout=10, check=False,
            )

        for 文件名, 参数, 退出码, 提示 in (
            ("体检.py", [], 1, "✗ Orca：v4 需要 Orca，没装"),
            ("落点检查.py", ["--不通知"], 0, "落点正常"),
            ("落点检查.py", ["--precheck", "--不通知"], 1, "落点正常"),
        ):
            with self.subTest(脚本=文件名, 参数=参数):
                结果 = 运行入口(文件名, *参数)
                标准输出 = 结果.stdout.decode("utf-8")
                标准错误 = 结果.stderr.decode("utf-8")
                self.assertEqual(结果.returncode, 退出码, 标准输出 + 标准错误)
                self.assertNotIn("UnicodeEncodeError", 标准输出 + 标准错误)
                self.assertNotIn("Traceback", 标准输出 + 标准错误)
                self.assertIn(提示, 标准输出)
                if 文件名 == "体检.py":
                    self.assertIn("✗ bot 技能：还没有 bot 装过派活技能", 标准输出)
                    self.assertIn("✗ 主 bot 模型：没查到：没有 Claude 或 Codex bot", 标准输出)
                    self.assertIn("✓ 旧技能副本：没有全局派活技能旧副本", 标准输出)
                    self.assertIn("✓ Codex 速度档：没找到 Orca 的状态库，跳过", 标准输出)
        for 文件名 in ("体检.py", "落点检查.py"):
            with self.subTest(未捕获异常=文件名):
                结果 = 运行入口(文件名, 注入异常="是")
                self.assertEqual(结果.returncode, 2)
                错误 = 结果.stderr.decode("utf-8")
                self.assertIn("脚本错误", 错误)
                self.assertIn("KeyError", 错误)
                self.assertNotIn("Traceback", 错误)
                self.assertNotIn("不得输出的异常内容", 错误)


class 通知去重测试(unittest.TestCase):
    def test_precheck组合错误通知按固定键和配置间隔去重(self):
        根 = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (根 / "检查配置.json").write_text('{"落点检查":{"通知间隔秒":60}}', encoding="utf-8")
        组合目录 = 根 / "组合"
        组合目录.mkdir()
        (组合目录 / "当前组合.txt").write_text("示例\n", encoding="utf-8")
        组合文件 = 组合目录 / "示例.txt"
        组合文件.write_text("错误命令\n", encoding="utf-8")
        with (
            patch.dict(os.environ, {"DISPATCH_CONFIG_DIR": str(根)}),
            patch("落点检查.time.time", return_value=1000) as 时钟,
            patch("落点检查.show_toast", return_value=(True, "通知已提交")) as 通知,
            patch("sys.stdout", new_callable=io.StringIO) as 输出,
        ):
            self.assertEqual(main(["--precheck"]), 1)
            通知.assert_called_once_with(["检查本身出错：组合文件第 1 行：不支持的命令"])
            组合文件.write_text("\n错误命令\n", encoding="utf-8")
            时钟.return_value = 1059
            self.assertEqual(main(["--precheck"]), 1)
            self.assertEqual(通知.call_count, 1)
            时钟.return_value = 1060
            self.assertEqual(main(["--precheck"]), 1)
            self.assertEqual(通知.call_count, 2)
            self.assertEqual(通知.call_args.args, (["检查本身出错：组合文件第 2 行：不支持的命令"],))
        self.assertIn("落点检查错误：组合文件第 1 行", 输出.getvalue())
        self.assertIn("通知已去重", 输出.getvalue())

    def test_配置加载失败可通知且仅precheck默认通知(self):
        根 = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (
            patch.dict(os.environ, {"DISPATCH_CONFIG_DIR": str(根)}),
            patch("落点检查.load_config", side_effect=ValueError("配置损坏")),
            patch("落点检查.show_toast", return_value=(True, "通知已提交")) as 通知,
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            self.assertEqual(main(["--precheck", "--不通知"]), 1)
            self.assertEqual(main(["--不通知"]), 2)
            通知.assert_not_called()
            self.assertFalse((根 / "状态").exists())
            self.assertEqual(main(["--precheck"]), 1)
            self.assertEqual(main(["--precheck"]), 1)
            通知.assert_called_once_with(["检查本身出错：配置损坏"])

    def test_precheck未预期的检查错误也通知且不输出异常原文(self):
        根 = Path(self.enterContext(tempfile.TemporaryDirectory()))
        with (
            patch.dict(os.environ, {"DISPATCH_CONFIG_DIR": str(根)}),
            patch("落点检查.load_config", side_effect=KeyError("不得输出的异常内容")),
            patch("落点检查.show_toast", return_value=(True, "通知已提交")) as 通知,
            patch("sys.stdout", new_callable=io.StringIO) as 输出,
        ):
            self.assertEqual(main(["--precheck"]), 1)
            通知.assert_called_once_with(["检查本身出错：未预期异常（KeyError）"])
        self.assertNotIn("不得输出的异常内容", 输出.getvalue())

    def test_并发写入重新合并最新状态(self):
        with tempfile.TemporaryDirectory() as 临时目录:
            状态 = Path(临时目录) / "通知.json"
            状态.write_text('{"a": 1000}', encoding="utf-8")
            with patch("落点检查.Path.read_text", side_effect=['{"a": 1000}', '{"a": 1000, "c": 2000}']), patch("落点检查.write_state") as 写状态:
                self.assertEqual(filter_notification_groups(["b"], 状态, now=3000), ["b"])
            写状态.assert_called_once_with(状态, {"a": 1000, "c": 2000, "b": 3000})

    def test_通知身份使用已注册PowerShell并直接Show(self):
        with patch("落点检查.run_command", return_value="") as 运行:
            self.assertEqual(show_toast(["测试提醒"]), (True, "Windows 通知已提交（是否显示未确认）"))
        编码脚本 = base64.b64decode(运行.call_args.args[0][-1]).decode("utf-16le")
        self.assertIn("{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe", 编码脚本)
        self.assertIn("$n.Show", 编码脚本)
        self.assertNotIn("$n.Setting", 编码脚本)

    def test_一小时内同组只保留一次且不影响其他组(self):
        with tempfile.TemporaryDirectory() as 临时目录:
            状态 = Path(临时目录) / "通知.json"
            self.assertEqual(filter_notification_groups(["a", "a"], 状态, now=1000), ["a"])
            self.assertEqual(filter_notification_groups(["a", "b"], 状态, now=2000), ["b"])
            self.assertEqual(filter_notification_groups(["a"], 状态, now=4600), ["a"])

    def test_时钟回退和损坏状态均可重新通知(self):
        with tempfile.TemporaryDirectory() as 临时目录:
            状态 = Path(临时目录) / "通知.json"
            状态.write_text('{"a": 5000}', encoding="utf-8")
            self.assertEqual(filter_notification_groups(["a"], 状态, now=1000), ["a"])
            状态.write_text("损坏", encoding="utf-8")
            self.assertEqual(filter_notification_groups(["a"], 状态, now=1000), ["a"])


if __name__ == "__main__":
    unittest.main()
