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
    def 切换(self, 文本: str, 结果们: list[tuple[int, str]]):
        """在临时个人配置的 组合/ 下放一份 示例.txt 并执行切换；magpie 的每次调用按 结果们 依次返回（退出码, 标准错误）。

        返回（sys.exit 带的消息，正常结束时是 None；模拟的子进程；打印的内容；写下的 当前组合.txt，没写是 None）。
        """
        with tempfile.TemporaryDirectory() as 临时目录:
            组合目录 = Path(临时目录) / "组合"
            组合目录.mkdir()
            (组合目录 / "示例.txt").write_bytes(文本.encode("utf-8"))
            运行 = Mock(side_effect=[Mock(returncode=退出码, stderr=标准错误) for 退出码, 标准错误 in 结果们])
            消息 = None
            with patch.dict("os.environ", {"DISPATCH_CONFIG_DIR": 临时目录}), patch.object(切换组合, "找magpie", return_value="magpie"), patch("subprocess.run", 运行), patch.object(sys, "argv", ["切换组合.py", "示例"]), contextlib.redirect_stdout(io.StringIO()) as 输出:
                try:
                    切换组合.main()
                except SystemExit as 异常:
                    消息 = 异常.code
            文件 = 组合目录 / "当前组合.txt"
            return 消息, 运行, 输出.getvalue(), 文件.read_bytes() if 文件.exists() else None

    def test_某行执行失败时报错里的账号锁只留前四位(self):
        # 成员没加引号、加引号、锁只有四位：报错里的写法和文件里一样，只是锁换成前四位加省略号。
        for 写法, 显示, 交给magpie in (
            ("models=来源/主力#demo-account,来源/兜底#test-account", "models=来源/主力#demo…,来源/兜底#test…", "models=来源/主力#demo-account,来源/兜底#test-account"),
            ('models="来源/主力#demo-account,来源/兜底#test-account"', 'models="来源/主力#demo…,来源/兜底#test…"', "models=来源/主力#demo-account,来源/兜底#test-account"),
            ("models=来源/主力#demo", "models=来源/主力#demo…", "models=来源/主力#demo"),
        ):
            with self.subTest(写法=写法):
                消息, 运行, _, 当前组合 = self.切换(
                    f"magpie group add explore models=来源/模型:high\nmagpie group add 示例池 {写法} levels=high\nmagpie claude opus group/示例池\n",
                    [(0, ""), (3, "示例来源：成员不可用"), (0, "")],
                )
                # 行号、退出码、命令和 magpie 的报错都在，只有账号锁换了样子。
                self.assertEqual(消息, f"第 2 行执行失败（退出码 3）：magpie group add 示例池 {显示} levels=high\n示例来源：成员不可用")
                self.assertNotIn("-account", 消息)
                # 遮盖只用在报错上：交给 magpie 的仍是原参数（引号照常去掉）。失败就停，后面的行不执行，也不写当前组合。
                self.assertEqual(运行.call_count, 2)
                self.assertEqual(运行.call_args_list[1].args[0], ["magpie", "group", "add", "示例池", 交给magpie, "levels=high"])
                self.assertIsNone(当前组合)

    def test_别名目标带账号锁的行失败时同样遮盖(self):
        消息, _, _, 当前组合 = self.切换("magpie claude opus 来源/主力#demo-account\n", [(1, "")])
        self.assertEqual(消息, "第 1 行执行失败（退出码 1）：magpie claude opus 来源/主力#demo…\n")
        self.assertIsNone(当前组合)

    def test_magpie错误输出里原样出现的账号锁换成遮盖后的样子其余照旧(self):
        # 锁写在别的行、带 # 和不带 # 两种写法、一个锁是另一个的开头，都要换；和账号锁无关的 #12 不动。
        消息, _, _, _ = self.切换(
            "magpie group add 示例池 models=来源/主力#demo-account,来源/兜底#demo-account-2\nmagpie group rule add review use=来源/主力 tokens=1\n",
            [(0, ""), (1, "规则里的成员和组里写的不一样：组里是 来源/主力#demo-account、来源/兜底#demo-account-2\n账号 demo-account 额度已用完；详情见日志 log#12")],
        )
        self.assertEqual(
            消息,
            "第 2 行执行失败（退出码 1）：magpie group rule add review use=来源/主力 tokens=1\n"
            "规则里的成员和组里写的不一样：组里是 来源/主力#demo…、来源/兜底#demo…\n账号 demo… 额度已用完；详情见日志 log#12",
        )

    def test_账号锁里混进不换行空格也不漏出后半段(self):
        # 切换脚本不校验文件，这种行会原样交给 magpie；报错里锁要遮到词尾，不能在空格处断开露出后面半截。
        消息, _, _, _ = self.切换(f"magpie claude opus 来源/主力#demo{chr(0xA0)}account\n", [(1, "")])
        self.assertEqual(消息, "第 1 行执行失败（退出码 1）：magpie claude opus 来源/主力#demo…\n")

    def test_注释行里井号后面的内容不算账号锁(self):
        # 注释不会交给 magpie：里面的 #2026-11-18 是日期，不是账号锁，magpie 报错里出现同样的日期时不动。
        消息, _, _, _ = self.切换(
            "#2026-11-18 作者定：探索用 Terra\nmagpie model disable 来源/旧/*\n",
            [(1, "这条规则在 2026-11-18 之后失效")],
        )
        self.assertEqual(消息, "第 2 行执行失败（退出码 1）：magpie model disable 来源/旧/*\n这条规则在 2026-11-18 之后失效")

    def test_首词不是magpie的行带账号锁时同样遮盖(self):
        消息, 运行, _, 当前组合 = self.切换(
            "magpie group add explore models=来源/模型:high\npython 别的脚本.py 来源/模型#demo-account\n",
            [(0, "")],
        )
        self.assertEqual(消息, "第 2 行不是 magpie 命令，已停止：python 别的脚本.py 来源/模型#demo…")
        # 这一行不交给 magpie；失败就停，不写当前组合。
        self.assertEqual(运行.call_count, 1)
        self.assertIsNone(当前组合)

    def test_不带账号锁的行报错格式不变(self):
        for 标准错误 in ("示例来源：没有这个模型", ""):
            with self.subTest(标准错误=标准错误):
                消息, _, _, 当前组合 = self.切换("magpie model disable 来源/旧/*\n", [(2, 标准错误)])
                self.assertEqual(消息, f"第 1 行执行失败（退出码 2）：magpie model disable 来源/旧/*\n{标准错误}")
                self.assertIsNone(当前组合)

    def test_成功时逐行执行并照常写当前组合(self):
        # 注释、空行、制表符分隔、行首行尾空白、CRLF 文件都照常处理。
        文本 = "# 注释\r\nmagpie\tgroup\tadd\texplore\tmodels=来源/模型:high\r\n\r\n  magpie claude opus 来源/主力#demo-account  \r\n"
        消息, 运行, 输出, 当前组合 = self.切换(文本, [(0, ""), (0, ""), (0, "")])
        self.assertIsNone(消息)
        self.assertEqual([调用.args[0] for 调用 in 运行.call_args_list], [
            ["magpie", "group", "add", "explore", "models=来源/模型:high"],
            ["magpie", "claude", "opus", "来源/主力#demo-account"],
            ["magpie", "groups"],
        ])
        for 调用 in 运行.call_args_list[:2]:
            self.assertEqual(调用.kwargs, {"stdout": subprocess.DEVNULL, "stderr": subprocess.PIPE, "text": True})
        self.assertEqual(当前组合, "示例\n".encode("utf-8"))
        self.assertEqual(输出, "已切换到：示例\n")


if __name__ == "__main__":
    unittest.main()
