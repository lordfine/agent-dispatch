"""切换组合脚本的定向测试：失败时的报错遮盖账号锁，成功时照常写当前组合。子进程全部模拟，不跑真的 magpie。"""

import contextlib
import io
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "组合"))
import 切换组合  # noqa: E402


class 切换组合测试(unittest.TestCase):
    def 切换(self, 文本: str, 结果们: list[tuple[int, str]], *, 原组合: bytes | None = None):
        """在临时个人配置的 组合/ 下放一份 示例.txt 并执行切换；magpie 的每次调用按 结果们 依次返回（退出码, 标准错误）。

        返回（sys.exit 带的消息，正常结束时是 None；模拟的子进程；打印的内容；最终 当前组合.txt 的内容，文件不存在是 None）。
        """
        with tempfile.TemporaryDirectory() as 临时目录:
            组合目录 = Path(临时目录) / "组合"
            组合目录.mkdir()
            文件 = 组合目录 / "当前组合.txt"
            if 原组合 is not None:
                _ = 文件.write_bytes(原组合)
            _ = (组合目录 / "示例.txt").write_bytes(文本.encode("utf-8"))
            运行 = Mock(side_effect=[Mock(returncode=退出码, stderr=标准错误) for 退出码, 标准错误 in 结果们])
            消息 = None
            with patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": 临时目录}), patch.object(切换组合, "找magpie", return_value="magpie"), patch("subprocess.run", 运行), patch.object(sys, "argv", ["切换组合.py", "示例"]), contextlib.redirect_stdout(io.StringIO()) as 输出:
                try:
                    切换组合.main()
                except SystemExit as 异常:
                    assert isinstance(异常.code, str)
                    消息 = 异常.code
            return 消息, 运行, 输出.getvalue(), 文件.read_bytes() if 文件.exists() else None

    def test_某行执行失败时报错里的长账号锁只留前四位(self):
        # 同一个参数在文件里有无引号，报错里都按实际执行的参数显示。
        for 写法 in (
            "models=来源/主力#demo-account,来源/兜底#test-account",
            'models="来源/主力#demo-account,来源/兜底#test-account"',
        ):
            with self.subTest(写法=写法):
                消息, 运行, _, 当前组合 = self.切换(
                    f"magpie group add explore models=来源/模型:high\nmagpie group add 示例池 {写法} levels=high\nmagpie claude opus group/示例池\n",
                    [(0, ""), (3, "示例来源：成员不可用"), (0, "")],
                )
                assert 消息 is not None
                for 字样 in ("第 2 行", "退出码 3", "magpie group add", "示例池", "models=来源/主力#demo…,来源/兜底#test…", "levels=high", "示例来源：成员不可用"):
                    self.assertIn(字样, 消息)
                self.assertNotIn("demo-account", 消息)
                self.assertNotIn("test-account", 消息)
                # 遮盖只用在报错上。失败前的行已执行，后面的行不执行，也不写当前组合。
                self.assertEqual([调用.args[0] for 调用 in 运行.call_args_list], [
                    ["magpie", "group", "add", "explore", "models=来源/模型:high"],
                    ["magpie", "group", "add", "示例池", "models=来源/主力#demo-account,来源/兜底#test-account", "levels=high"],
                ])
                self.assertIsNone(当前组合)

    def test_短账号锁在命令和标准错误里都完全遮住(self):
        for 锁 in ("xyz", "demo"):
            with self.subTest(锁=锁):
                消息, _, _, _ = self.切换(
                    f"magpie group add g models=p/m#{锁}\n", [(3, f"不可用 p/m#{锁}")],
                )
                self.assertEqual(消息, "第 1 行执行失败（退出码 3）：magpie group add g 'models=p/m#…'\n不可用 p/m#…")

    def test_按拆词后的实参遮住标准错误原样回显的锁(self):
        for 写法, 锁 in (
            ('demo""-sample', "demo-sample"),
            ("demo-sample" + chr(0xA0), "demo-sample"),
            (r'demo\"-sample', 'demo"-sample'),
        ):
            with self.subTest(写法=写法):
                消息, 运行, _, _ = self.切换(
                    f"magpie group add g models=p/m#{写法}\n", [(3, f"不可用 p/m#{锁}")],
                )
                self.assertEqual(运行.call_args.args[0][-1], f"models=p/m#{锁}")
                assert 消息 is not None
                self.assertNotIn(锁, 消息)
                self.assertEqual(消息, "第 1 行执行失败（退出码 3）：magpie group add g 'models=p/m#demo…'\n不可用 p/m#demo…")

    def test_直接遮盖紧跟英文句号的短锁和长锁(self):
        遮盖表 = 切换组合.账号锁遮盖表(["models=p/m#xyz,p/n#demo-sample"])
        for 后缀 in (". 后文", ".\n后文", "."):
            for 锁, 遮盖 in (("#xyz", "#…"), ("#demo-sample", "#demo…"), ("demo-sample", "demo…")):
                with self.subTest(锁=锁, 后缀=后缀):
                    self.assertEqual(切换组合.遮盖文本(锁 + 后缀, 遮盖表), 遮盖 + 后缀)
        for 锁 in ("#xyz", "#demo-sample", "demo-sample"):
            for 延续 in (".more", ".9", "._more", ".-more", ".字"):
                with self.subTest(其他锁=锁 + 延续):
                    self.assertEqual(切换组合.遮盖文本(锁 + 延续, 遮盖表), 锁 + 延续)

    def test_切换失败时遮盖标准错误中紧跟英文句号的锁(self):
        成员 = "models=p/m#xyz,p/n#demo-sample"
        消息, 运行, _, 当前组合 = self.切换(
            f"magpie group add g {成员}\n",
            [(3, "成员 p/m#xyz. 模型 p/n#demo-sample.\n账号 demo-sample. 其他锁 #xyz.more.\n再次尝试 #xyz.")],
        )
        运行.assert_called_once()
        self.assertEqual(运行.call_args.args[0], ["magpie", "group", "add", "g", 成员])
        self.assertIsNone(当前组合)
        assert 消息 is not None
        命令, 标准错误 = 消息.split("\n", 1)
        for 字样 in ("第 1 行", "退出码 3", "models=p/m#…,p/n#demo…"):
            self.assertIn(字样, 命令)
        self.assertNotIn("#xyz", 命令)
        self.assertNotIn("demo-sample", 消息)
        self.assertEqual(标准错误, "成员 p/m#…. 模型 p/n#demo….\n账号 demo…. 其他锁 #xyz.more.\n再次尝试 #….")

    def test_标准错误中的其他较长锁不按短锁前缀替换(self):
        其他锁 = "#demo-sample #demo_more #demo.more #demo9 #demo字"
        消息, _, _, _ = self.切换(
            "magpie group add g models=p/m#demo\n", [(3, f"成员 #demo 不可用，其他锁 {其他锁}")],
        )
        assert 消息 is not None
        self.assertEqual(消息.splitlines()[1], f"成员 #… 不可用，其他锁 {其他锁}")

    def test_短锁和同前缀长锁同时出现时各自遮盖一次(self):
        消息, _, _, _ = self.切换(
            "magpie group add g models=p/m#demo,p/n#demo-sample\n", [(3, "不可用 p/m#demo 和 p/n#demo-sample")],
        )
        self.assertEqual(消息, "第 1 行执行失败（退出码 3）：magpie group add g 'models=p/m#…,p/n#demo…'\n不可用 p/m#… 和 p/n#demo…")

    def test_报错里的实际规则参数带空格时引号保留为一个词(self):
        消息, 运行, _, _ = self.切换(
            'magpie group add g models=p/m\nmagpie group rule add g use=p/m when="effort <= medium"\n',
            [(0, ""), (3, "规则无效")],
        )
        self.assertEqual(运行.call_args.args[0][-1], "when=effort <= medium")
        self.assertEqual(消息, "第 2 行执行失败（退出码 3）：magpie group rule add g use=p/m 'when=effort <= medium'\n规则无效")

    def test_别名目标带账号锁的行失败时同样遮盖(self):
        消息, _, _, 当前组合 = self.切换(
            "magpie group add g models=p/m\nmagpie claude opus 来源/主力#demo-account\n", [(0, ""), (1, "")],
        )
        self.assertEqual(消息, "第 2 行执行失败（退出码 1）：magpie claude opus '来源/主力#demo…'\n")
        self.assertIsNone(当前组合)

    def test_magpie错误输出里原样出现的账号锁换成遮盖后的样子其余照旧(self):
        # 锁写在别的行、带 # 和不带 # 两种写法、一个锁是另一个的开头，都要换；和账号锁无关的 #12 不动。
        消息, _, _, _ = self.切换(
            "magpie group add 示例池 models=来源/主力#demo-account,来源/兜底#demo-account-2\nmagpie group rule add review use=来源/主力 tokens=1\n",
            [(0, ""), (1, "规则里的成员和组里写的不一样：组里是 来源/主力#demo-account、来源/兜底#demo-account-2\n账号 demo-account 额度已用完；详情见日志 log#12")],
        )
        self.assertEqual(
            消息,
            "第 2 行执行失败（退出码 1）：magpie group rule add review 'use=来源/主力' tokens=1\n"
            "规则里的成员和组里写的不一样：组里是 来源/主力#demo…、来源/兜底#demo…\n账号 demo… 额度已用完；详情见日志 log#12",
        )

    def test_账号锁里混进不换行空格也不漏出后半段(self):
        消息, _, _, _ = self.切换(f"magpie group set g note=p/m#demo{chr(0xA0)}account\n", [(1, "")])
        self.assertEqual(消息, "第 1 行执行失败（退出码 1）：magpie group set g 'note=p/m#demo…'\n")

    def test_注释行里井号后面的内容不算账号锁(self):
        # 注释不会交给 magpie：里面的 #2026-11-18 是日期，不是账号锁，magpie 报错里出现同样的日期时不动。
        消息, _, _, _ = self.切换(
            "#2026-11-18 作者定：探索用 Terra\nmagpie model disable 来源/旧/*\nmagpie group add g models=p/m\n",
            [(1, "这条规则在 #2026-11-18 之后失效")],
        )
        self.assertEqual(消息, "第 2 行执行失败（退出码 1）：magpie model disable '来源/旧/*'\n这条规则在 #2026-11-18 之后失效")

    def test_预检拒绝目标文件时一条命令也不执行(self):
        for 行, 原因 in (
            ("magpie claude opus", "不带值是写操作"),
            ("magpie group set g id=h", "group set 里的 id="),
            ("magpie group set g name=h", "group set 里的 name="),
            ("magpie group set g note=说明 # 行尾注释", "字段须写成 键=值"),
            ("magpie provider add 示例 key=测试值", "不支持的命令"),
            ("python 别的脚本.py p/m#demo-account", "不支持的命令"),
            ("magpie group set g models=错误成员#demo-account", "models 第 1 个成员格式错误"),
            ('magpie group set g note="没有结束', "字段 note的引号或转义不完整"),
        ):
            with self.subTest(行=行):
                原组合 = "原组合\n".encode("utf-8")
                消息, 运行, 输出, 当前组合 = self.切换(
                    f"magpie group add g models=p/m\n\n{行}\n", [(0, ""), (3, "模拟停止")], 原组合=原组合,
                )
                运行.assert_not_called()
                self.assertEqual(当前组合, 原组合)
                self.assertEqual(输出, "")
                assert 消息 is not None
                self.assertTrue(消息.startswith("组合文件 示例.txt 没有通过校验，一条命令都没有执行："))
                self.assertIn("组合文件第 3 行", 消息)
                self.assertIn(原因, 消息)
                self.assertNotIn("demo-account", 消息)

    def test_预检拒绝group_add里的非空id和name(self):
        for 字段, 原因 in (("id=别的标识", "id="), ("name=别的名字", "name="), ("name=别的名字 id=别的标识", "id=")):
            with self.subTest(字段=字段):
                消息, 运行, _, 当前组合 = self.切换(
                    f"magpie group add g models=p/m\nmagpie group add h models=p/n {字段}\n", [(0, ""), (3, "模拟停止")],
                )
                运行.assert_not_called()
                self.assertIsNone(当前组合)
                assert 消息 is not None
                self.assertIn("没有通过校验，一条命令都没有执行", 消息)
                self.assertIn(f"组合文件第 2 行（magpie group add）：group add 里的 {原因}", 消息)

    def test_不带账号锁的行报错保留行号退出码和标准错误(self):
        for 标准错误 in ("示例来源：没有这个模型", ""):
            with self.subTest(标准错误=标准错误):
                消息, 运行, _, 当前组合 = self.切换("magpie group set g note=无账号锁\n", [(2, 标准错误)])
                运行.assert_called_once()
                self.assertEqual(运行.call_args.args[0], ["magpie", "group", "set", "g", "note=无账号锁"])
                assert 消息 is not None
                命令, _, 错误详情 = 消息.partition("\n")
                for 字样 in ("第 1 行", "退出码 2", "magpie group set g", "note=无账号锁"):
                    self.assertIn(字样, 命令)
                self.assertEqual(错误详情.strip(), 标准错误)
                self.assertIsNone(当前组合)

    def test_成功时逐行执行并照常写当前组合(self):
        # 注释、空行、制表符分隔、行首行尾空白、CRLF 文件都照常处理。
        文本 = chr(0xFEFF) + "# 注释\r\nmagpie\tgroup\tadd\texplore\tmodels=来源/模型:high\r\n\r\n  magpie claude opus 来源/主力#demo-account  \r\n"
        消息, 运行, 输出, 当前组合 = self.切换(文本, [(0, ""), (0, ""), (0, "")])
        self.assertIsNone(消息)
        self.assertEqual([调用.args[0] for 调用 in 运行.call_args_list], [
            ["magpie", "group", "add", "explore", "models=来源/模型:high"],
            ["magpie", "claude", "opus", "来源/主力#demo-account"],
            ["magpie", "groups"],
        ])
        self.assertEqual(当前组合, "示例\n".encode("utf-8"))
        self.assertIn("已切换", 输出)
        self.assertIn("示例", 输出)

    def test_两份示例通过切换预检且命令条数不变(self):
        for 名称, 条数 in (("Codex", 16), ("国产", 15)):
            with self.subTest(名称=名称):
                示例 = Path(__file__).resolve().parents[2] / "组合" / f"{名称}.txt"
                消息, 运行, _, 当前组合 = self.切换(示例.read_text(encoding="utf-8-sig"), [(0, "")] * (条数 + 1))
                self.assertIsNone(消息)
                self.assertEqual(运行.call_count, 条数 + 1)
                self.assertEqual(运行.call_args.args[0], ["magpie", "groups"])
                self.assertEqual(当前组合, "示例\n".encode("utf-8"))

    def test_直接运行时无参数打印用法并退出一(self):
        脚本 = Path(__file__).resolve().parents[2] / "组合" / "切换组合.py"
        with tempfile.TemporaryDirectory() as 临时目录, patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": 临时目录}):
            结果 = subprocess.run([sys.executable, "-B", "-X", "utf8", str(脚本)], capture_output=True, encoding="utf-8")
        self.assertEqual(结果.returncode, 1)
        self.assertIn("用法：切换组合.py", 结果.stderr)
        self.assertNotIn("Traceback", 结果.stderr)


if __name__ == "__main__":
    unittest.main()
