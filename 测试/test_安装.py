"""在临时家目录验证 Orca bot 技能和双宿主角色安装。"""
import contextlib
from datetime import datetime
from functools import cached_property
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

根 = Path(__file__).resolve().parents[1]
规格 = importlib.util.spec_from_file_location("安装", 根 / "安装.py")
assert 规格 is not None and 规格.loader is not None
安装 = importlib.util.module_from_spec(规格)
规格.loader.exec_module(安装)

片段匹配 = re.search(
    rb"(?m)^<!-- dispatch:begin [^\r\n]+\r?\n[\s\S]+?^<!-- dispatch:end -->",
    (根 / "SOUL片段.md").read_bytes(),
)
assert 片段匹配 is not None
SOUL片段 = 片段匹配[0].replace(b"\r\n", b"\n")

只读前言 = "本角色只读：不修改、新建或删除任何文件，不改任何配置，不 commit、不 push；结论直接写在回复里交回。主会话会在派你前后各看一次 git status，出现新改动会当作违规上报。"
可写前言 = "只写任务明确指定的输出路径，不改别的文件和配置，不 commit、不 push。"
外部前言 = "不调用会写入外部系统的工具（上传或更新文档、生成图片、往远程机器上传文件）。"


def 快照(根):
    return {str(p.relative_to(根)): ("目录" if p.is_dir() else p.read_bytes()) for p in 根.rglob("*")}


class 安装测试(unittest.TestCase):
    @cached_property
    def 家(self) -> Path:
        目录 = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(delattr, self, "家")
        return Path(目录) / "家"

    @property
    def bot(self) -> Path:
        return self.家 / ".orca/bots/测试bot"

    def setUp(self):
        self.家.mkdir()
        self.建bot(self.bot.name, "测试 bot")
        环境 = patch.dict(os.environ, {}, clear=False)
        环境.start()
        self.addCleanup(环境.stop)
        for 键 in ("CODEX_HOME", "DISPATCH_CONFIG_DIR"):
            os.environ.pop(键, None)
        命令 = patch.object(安装, "查找命令", return_value=None)
        命令.start()
        self.addCleanup(命令.stop)
        提交命令 = patch.object(安装, "执行命令", return_value=subprocess.CompletedProcess(
            ("git", "rev-parse", "HEAD"), 0, stdout="aabbccdd\n",
        ))
        提交命令.start()
        self.addCleanup(提交命令.stop)

    def 跑(self, *参数, 用家目录=True):
        return self.运行("--bot", "测试 bot", *参数, 用家目录=用家目录)

    def 运行(self, *参数, 用家目录=True):
        输出 = io.StringIO()
        with patch.object(Path, "home", return_value=self.家), contextlib.redirect_stdout(输出):
            码 = 安装.main([*(["--家目录", str(self.家)] if 用家目录 else []), *参数])
        return 码, 输出.getvalue()

    def 建bot(self, 目录名, 名字, agent="claude-code"):
        目录 = self.家 / ".orca/bots" / 目录名
        目录.mkdir(parents=True)
        (目录 / "bot.json").write_text(
            json.dumps({"name": 名字, "agent": agent}, ensure_ascii=False),
            encoding="utf-8", newline="\n",
        )
        return 目录

    def test_按名字优先并按目录名补找且可重复选择(self):
        self.建bot("目标名称", "未选中的 bot")
        名字目标 = self.建bot("按名字", "目标名称")
        目录目标 = self.建bot("按目录", "另一位 bot", "codex")
        码, 输出 = self.运行("--宿主", "claude-code", "--演练", "--bot", "目标名称", "--bot", "按目录", "--bot", "按名字")
        self.assertEqual(码, 0, 输出)
        self.assertEqual(输出.count(f"bot {名字目标.name}"), 1)
        self.assertEqual(输出.count(f"bot {目录目标.name}"), 1)
        self.assertNotIn("未选中的 bot", 输出)

    def test_未知bot列出已有bot并保持文件树(self):
        self.建bot("demo", "示例队长", "codex")
        前 = 快照(self.家)
        码, 输出 = self.运行("--宿主", "both", "--bot", "示例队长", "--bot", "不存在")
        self.assertEqual(码, 2)
        for 片段 in ("不存在", "示例队长", "codex", "demo"):
            self.assertIn(片段, 输出)
        self.assertEqual(快照(self.家), 前)

    def test_无目标列出用法并保持文件树(self):
        self.建bot("demo", "示例队长", "codex")
        前 = 快照(self.家)
        码, 输出 = self.运行("--宿主", "both")
        self.assertEqual(码, 2)
        for 片段 in ("示例队长", "--bot", "--全部bot"):
            self.assertIn(片段, 输出)
        self.assertEqual(快照(self.家), 前)

    def test_旧Python仍可查看帮助和普通安装(self):
        输出 = io.StringIO()
        with patch.object(安装.sys, "version_info", (3, 10, 20)):
            with contextlib.redirect_stdout(输出), self.assertRaises(SystemExit) as 帮助:
                安装.main(["--help"])
            self.assertEqual(帮助.exception.code, 0)
            self.assertIn("--bot", 输出.getvalue())
            码, 内容 = self.跑("--宿主", "claude-code", "--演练")
            self.assertEqual(码, 0, 内容)
            self.assertIn("安装 agents/explorer.md", 内容)

    def test_无Orca目录退出2并保持文件树(self):
        self.家 = self.家.parent / "无Orca"
        self.家.mkdir()
        码, 输出 = self.运行("--宿主", "both")
        self.assertEqual(码, 2)
        self.assertIn("v4 需要 Orca", 输出)
        self.assertEqual(快照(self.家), {})

    def test_全部bot没有装过的目标时提示用bot(self):
        self.建bot("demo", "示例队长")
        前 = 快照(self.家)
        码, 输出 = self.运行("--宿主", "both", "--全部bot")
        self.assertEqual(码, 2)
        self.assertIn("--bot", 输出)
        self.assertEqual(快照(self.家), 前)

    def test_技能装进bot并写含版本提交和时间的安装信息(self):
        目录 = self.建bot("demo", "示例队长")
        码, 输出 = self.运行("--bot", "示例队长", "--宿主", "both")
        self.assertEqual(码, 0, 输出)
        self.assertIn("从这个 bot 的下一个新聊天起生效", 输出)
        技能根 = 目录 / "skills"
        self.assertEqual({p.name for p in 技能根.iterdir()}, {"dispatch", "dispatch-feedback", "dispatch-retro"})
        for 名 in ("dispatch", "dispatch-feedback", "dispatch-retro"):
            self.assertEqual((技能根 / 名 / "SKILL.md").read_bytes(), (根 / "skills" / 名 / "SKILL.md").read_bytes())
        self.assertIn("allow_implicit_invocation: false", (技能根 / "dispatch-retro/agents/openai.yaml").read_text(encoding="utf-8"))
        信息 = json.loads((技能根 / "dispatch/安装信息.json").read_text(encoding="utf-8"))
        self.assertEqual(set(信息), {"版本", "提交", "时间", "来源"})
        self.assertEqual(信息["版本"], "4.2.1")
        self.assertEqual(信息["来源"], str(根))
        self.assertTrue(Path(信息["来源"]).is_absolute())
        self.assertEqual(信息["提交"], "aabbccdd")
        datetime.fromisoformat(信息["时间"])
        self.assertFalse((self.家 / ".claude/skills").exists())
        self.assertFalse((self.家 / ".agents/skills").exists())

    def test_安装技能保留脚本且不复制或删除源目录的pytest缓存(self):
        假 = self.家.parent / "假仓库"
        for 名 in 安装.技能列表:
            (假 / "skills" / 名).mkdir(parents=True)
        (假 / "SOUL片段.md").write_bytes(SOUL片段)
        (假 / "skills/dispatch/模板").mkdir()
        (假 / "skills/dispatch/模板/个人配置-Codex默认.toml").write_bytes(b"version = 1\n")
        脚本 = 假 / "skills/dispatch/脚本"
        缓存 = 脚本 / ".pytest_cache/v/cache/nodeids"
        缓存.parent.mkdir(parents=True)
        缓存.write_bytes(b"[]")
        (脚本 / "示例.py").write_bytes(b"pass\n")
        with patch.object(安装, "仓库", 假):
            码, 输出 = self.跑("--宿主", "both")
        self.assertEqual(码, 0, 输出)
        目标 = self.bot / "skills/dispatch/脚本"
        self.assertEqual((目标 / "示例.py").read_bytes(), b"pass\n")
        self.assertFalse((目标 / ".pytest_cache").exists())
        self.assertEqual(缓存.read_bytes(), b"[]")

    def test_独立检查随技能安装但默认关闭且保留项目分工(self):
        私有约定 = "仅本项目采用自己的实施分工。\n"
        职责 = self.bot / "SOUL.md"
        职责.write_text(私有约定, encoding="utf-8")
        码, 输出 = self.跑("--宿主", "both", "--写SOUL")
        self.assertEqual(码, 0, 输出)
        self.assertTrue(职责.read_text(encoding="utf-8").startswith(私有约定))
        技能 = self.bot / "skills" / "dispatch"
        for 文件 in ("自主收尾.md", "独立检查.md"):
            self.assertTrue((技能 / "参考" / 文件).is_file(), 文件)
        运行 = subprocess.run([sys.executable, "-B", "-X", "utf8", str(技能 / "脚本" / "独立检查.py")],
                            cwd=self.家, env={**os.environ, "ORCA_CLI_COMMAND": str(self.家 / "不可调用")},
                            capture_output=True, text=True, encoding="utf-8", timeout=10)
        self.assertEqual(运行.returncode, 1, 运行.stderr)
        self.assertEqual(json.loads(运行.stdout), {"模式": "关闭", "放行数": 0})

    def test_已有bot技能整目录备份后替换(self):
        目录 = self.建bot("demo", "示例队长")
        旧技能 = 目录 / "skills/dispatch"
        (旧技能 / "子目录").mkdir(parents=True)
        (旧技能 / "SKILL.md").write_bytes(b"old skill\n")
        (旧技能 / "子目录/旧.txt").write_bytes(b"keep me\n")
        原技能 = 快照(旧技能)
        码, 输出 = self.运行("--bot", "示例队长", "--宿主", "claude-code")
        self.assertEqual(码, 0, 输出)
        备份, = (self.家 / ".dispatch/备份").glob("*-安装前/bots/demo/skills/dispatch")
        self.assertEqual(快照(备份), 原技能)
        self.assertEqual((旧技能 / "SKILL.md").read_bytes(), (根 / "skills/dispatch/SKILL.md").read_bytes())
        self.assertFalse((旧技能 / "子目录").exists())

    def test_旧全局技能默认保留且可移入备份(self):
        目录 = self.建bot("demo", "示例队长")
        全局 = (".claude/skills", ".agents/skills")
        for 标签 in 全局:
            for 名 in ("dispatch", "dispatch-feedback", "dispatch-retro", "用户技能"):
                旧 = self.家 / 标签 / 名
                旧.mkdir(parents=True)
                (旧 / "SKILL.md").write_bytes(b"legacy\n")
        前 = {标签: 快照(self.家 / 标签) for 标签 in 全局}
        参数 = ("--bot", "示例队长", "--宿主", "claude-code")
        码, 输出 = self.运行(*参数)
        self.assertEqual(码, 0, 输出)
        self.assertEqual(输出.count("--清理旧技能"), 1)
        self.assertEqual(输出.count("发现旧全局技能"), 1)
        self.assertIn("继续读到", 输出)
        列出的行 = {行.strip() for 行 in 输出.split("--清理旧技能", 1)[0].splitlines()}
        for 标签 in 全局:
            for 名 in ("dispatch", "dispatch-feedback", "dispatch-retro"):
                self.assertIn(str(self.家 / 标签 / 名), 列出的行)
        self.assertEqual({标签: 快照(self.家 / 标签) for 标签 in 全局}, 前)
        码, 清理输出 = self.运行(*参数, "--清理旧技能")
        self.assertEqual(码, 0, 清理输出)
        for 内容 in (输出, 清理输出):
            self.assertEqual(内容.count("自动化或脚本"), 1)
            self.assertIn("python ~/.claude/skills/dispatch/脚本/落点检查.py --precheck", 内容)
            self.assertIn(str(目录 / "skills/dispatch"), 内容)
            self.assertIn("否则清理后会跑不起来", 内容)
        for 标签 in 全局:
            self.assertEqual({p.name for p in (self.家 / 标签).iterdir()}, {"用户技能"})
            备份, = (self.家 / ".dispatch/备份").glob(f"*-安装前/{标签}")
            for 名 in ("dispatch", "dispatch-feedback", "dispatch-retro"):
                self.assertEqual((备份 / 名 / "SKILL.md").read_bytes(), b"legacy\n")
                self.assertTrue((目录 / "skills" / 名 / "SKILL.md").is_file())

    def test_SOUL无片段先预览再追加及已是最新(self):
        SOUL = self.bot / "SOUL.md"
        原文 = "项目约定\r\n用自己的规则".encode("utf-8")
        SOUL.write_bytes(原文)
        参数 = ("--宿主", "claude-code")
        码, 输出 = self.跑(*参数)
        self.assertEqual(码, 0, 输出)
        self.assertIn(SOUL片段.decode("utf-8"), 输出)
        self.assertEqual(SOUL.read_bytes(), 原文)
        码, 输出 = self.跑(*参数, "--写SOUL")
        self.assertEqual(码, 0, 输出)
        self.assertIn(SOUL片段.decode("utf-8"), 输出)
        self.assertEqual(SOUL.read_bytes(), 原文 + b"\n\n" + SOUL片段 + b"\n")
        备份, = (self.家 / ".dispatch/备份").glob("*/bots/测试bot/SOUL.md")
        self.assertEqual(备份.read_bytes(), 原文)
        码, 输出 = self.跑(*参数, "--写SOUL")
        self.assertEqual(码, 0, 输出)
        self.assertIn("SOUL 片段已是最新", 输出)
        self.assertEqual(SOUL.read_bytes(), 原文 + b"\n\n" + SOUL片段 + b"\n")
        self.assertEqual(list((self.家 / ".dispatch/备份").glob("*/bots/测试bot/SOUL.md")), [备份])

    def test_同秒开始的两次安装各自保留SOUL原件(self):
        SOUL = self.bot / "SOUL.md"
        原文们 = ["第一次的原文\n", "第二次的原文\n"]
        with patch.object(安装.time, "strftime", return_value="20260101-000000"):
            安装批次 = [安装.安装器(self.家, False), 安装.安装器(self.家, False)]
            with contextlib.redirect_stdout(io.StringIO()):
                for 批次, 原文 in zip(安装批次, 原文们):
                    SOUL.write_text(原文, encoding="utf-8", newline="\n")
                    批次.处理SOUL(self.bot, SOUL片段.decode("utf-8"), True)
        备份们 = sorted(备份.read_text(encoding="utf-8") for 备份 in (self.家 / ".dispatch/备份").rglob("SOUL.md"))
        self.assertEqual(备份们, 原文们)

    def test_后续技能替换失败后整组恢复且旧安装信息不变(self):
        技能根 = self.bot / "skills"
        原重命名 = Path.rename
        旧安装信息 = '{"版本": "3.0.0", "提交": null}\n'
        for 失败技能 in ("dispatch-retro", "dispatch-feedback"):
            for 有旧版本 in (False, True):
                with self.subTest(失败技能=失败技能, 有旧版本=有旧版本):
                    技能根.mkdir(exist_ok=True)
                    if 有旧版本:
                        for 名 in 安装.技能列表:
                            旧技能 = 技能根 / 名
                            旧技能.mkdir(exist_ok=True)
                            (旧技能 / "SKILL.md").write_text(f"旧版 {名}\n", encoding="utf-8", newline="\n")
                        (技能根 / "dispatch/安装信息.json").write_text(旧安装信息, encoding="utf-8", newline="\n")
                    原技能 = 快照(技能根)
                    安装信息出现 = []

                    def 替换(路径, 目标):
                        if 路径.parent.parent == 技能根 and 目标 == 技能根 / 失败技能:
                            安装信息出现.append((技能根 / "dispatch/安装信息.json").exists())
                            raise PermissionError("模拟替换失败")
                        return 原重命名(路径, 目标)

                    with patch.object(Path, "rename", 替换), self.assertRaisesRegex(PermissionError, "模拟替换失败"):
                        self.跑("--宿主", "claude-code")
                    回滚完整 = 快照(技能根) == 原技能
                    安装.shutil.rmtree(技能根)
                    self.assertEqual((回滚完整, 安装信息出现), (True, [False]))

    def test_SOUL不存在时只在要求写入后新建(self):
        SOUL = self.bot / "SOUL.md"
        self.assertEqual(self.跑("--宿主", "claude-code")[0], 0)
        self.assertFalse(SOUL.exists())
        self.assertEqual(self.跑("--宿主", "claude-code", "--写SOUL")[0], 0)
        self.assertEqual(SOUL.read_bytes(), SOUL片段 + b"\n")

    def test_SOUL旧片段预览统一diff且替换保留标记外字节(self):
        SOUL = self.bot / "SOUL.md"
        前缀 = "自定义规则  \r\n\r\n".encode("utf-8")
        旧段 = b"<!-- dispatch:begin 3.0.0 -->\r\nold rule\r\n<!-- dispatch:end -->"
        后缀 = "\r\n末尾规则\n\t无末尾换行".encode("utf-8")
        SOUL.write_bytes(前缀 + 旧段 + 后缀)
        码, 输出 = self.跑("--宿主", "claude-code")
        self.assertEqual(码, 0, 输出)
        for 行 in ("--- ", "+++ ", "@@ ", "-old rule", "+<!-- dispatch:begin 4.2.1 -->"):
            self.assertIn(行, 输出)
        self.assertEqual(SOUL.read_bytes(), 前缀 + 旧段 + 后缀)
        码, 输出 = self.跑("--宿主", "claude-code", "--写SOUL")
        self.assertEqual(码, 0, 输出)
        self.assertEqual(SOUL.read_bytes(), 前缀 + SOUL片段 + 后缀)
        备份, = (self.家 / ".dispatch/备份").glob("*/bots/测试bot/SOUL.md")
        self.assertEqual(备份.read_bytes(), 前缀 + 旧段 + 后缀)

    def test_SOUL标记残缺跳过该片段并继续其他bot(self):
        残缺 = self.建bot("残缺", "半段")
        双开始 = self.建bot("重复", "两段")
        原文们 = (b"<!-- dispatch:begin 3.0.0 -->\n", b"<!-- dispatch:begin 3.0.0 -->\n" * 2 + b"<!-- dispatch:end -->\n")
        for 目录, 原文 in zip((残缺, 双开始), 原文们):
            (目录 / "SOUL.md").write_bytes(原文)
        码, 输出 = self.运行("--bot", "半段", "--bot", "两段", "--bot", "测试 bot", "--宿主", "claude-code", "--写SOUL")
        self.assertNotEqual(码, 0, 输出)
        self.assertIn("安装失败汇总", 输出)
        self.assertEqual(输出.count("标记残缺"), 2)
        self.assertEqual(输出.count("从这个 bot 的下一个新聊天起生效"), 1)
        for 目录, 原文 in zip((残缺, 双开始), 原文们):
            self.assertEqual((目录 / "SOUL.md").read_bytes(), 原文)
            self.assertTrue((目录 / "skills/dispatch/SKILL.md").is_file())
        self.assertEqual((self.bot / "SOUL.md").read_bytes(), SOUL片段 + b"\n")
        self.assertFalse((self.家 / ".dispatch/备份").exists())

    def test_全部bot只升级有技能或有片段的bot(self):
        技能bot = self.建bot("有技能", "技能 bot")
        片段bot = self.建bot("有片段", "片段 bot", "codex")
        (技能bot / "skills/dispatch").mkdir(parents=True)
        (片段bot / "SOUL.md").write_bytes(SOUL片段 + b"\n")
        未安装 = 快照(self.bot)
        码, 输出 = self.运行("--全部bot", "--宿主", "claude-code")
        self.assertEqual(码, 0, 输出)
        self.assertEqual(快照(self.bot), 未安装)
        for 目录 in (技能bot, 片段bot):
            self.assertTrue((目录 / "skills/dispatch/安装信息.json").is_file())

    def 核对codex(self):
        文件们 = list((self.家 / ".codex/agents").glob("*.toml"))
        self.assertEqual(len(文件们), 7)
        for 文件 in 文件们:
            数据 = tomllib.loads(文件.read_text(encoding="utf-8"))
            self.assertEqual(set(数据), {"name", "description", "developer_instructions"})
            self.assertEqual(数据["name"], 文件.stem)
            原文 = (根 / "agents" / f"{文件.stem}.md").read_text(encoding="utf-8")
            # 独立用正则移除整个 frontmatter 和正文首部空行，避免复制生成器的切分算法。
            正文 = re.sub(r"\A---\r?\n.*?^---(?:\r?\n|\Z)", "", 原文, count=1, flags=re.S | re.M)
            正文 = re.sub(r"\A(?:[ \t]*\r?\n)*", "", 正文)
            前言 = 可写前言 if 文件.stem in ("writer", "extractor") else 只读前言
            self.assertEqual(数据["developer_instructions"], 前言 + 外部前言 + "\n\n" + 正文)
            self.assertEqual(数据["developer_instructions"].split("\n\n", 1)[1], 正文)
        self.assertEqual((self.家 / ".dispatch/config.toml").read_bytes(), (根 / "skills/dispatch/模板/个人配置-Codex默认.toml").read_bytes())

    def test_codex完整安装及正文还原(self):
        self.assertEqual(self.跑("--宿主", "codex")[0], 0)
        self.核对codex()
        self.assertFalse((self.家 / ".claude").exists())

    def test_claude结果保持及干净家目录不建其他目录(self):
        self.assertEqual(self.跑("--宿主", "claude-code")[0], 0)
        for 文件 in (根 / "agents").glob("*.md"):
            self.assertEqual((self.家 / ".claude/agents" / 文件.name).read_bytes(), 文件.read_bytes())
        self.assertFalse((self.家 / ".claude/skills").exists())
        for 名 in (".codex", ".agents", ".dispatch"):
            self.assertFalse((self.家 / 名).exists())

    def test_旧配置提示与备份不挤掉旧配置定位(self):
        旧 = self.家 / ".claude/派活配置"
        旧.mkdir(parents=True)
        (旧 / "保留.txt").write_text("保留", encoding="utf-8")
        self.跑("--宿主", "claude-code")
        目标 = self.bot / "skills/dispatch/旧.txt"
        目标.write_text("旧技能", encoding="utf-8", newline="\n")
        原配置 = 快照(旧)
        码, 输出 = self.跑("--宿主", "claude-code")
        self.assertEqual(码, 0)
        self.assertIn("把整个目录挪过去", 输出)
        self.assertEqual(快照(旧), 原配置)
        self.assertTrue(list((self.家 / ".dispatch/备份").rglob("旧.txt")))
        import sys
        with patch.object(sys, "path", [str(根 / "skills/dispatch/脚本"), *sys.path]):
            from 组合解析 import config_root
            with patch.object(Path, "home", return_value=self.家):
                self.assertEqual(config_root(根 / "skills/dispatch"), 旧)

    def test_both和旧参数等价(self):
        for 参数 in (("--宿主", "both"), ("--codex",)):
            with self.subTest(参数=参数):
                码, 输出 = self.跑(*参数)
                self.assertEqual(码, 0)
                self.核对codex()
                self.assertEqual(len(list((self.家 / ".claude/agents").glob("*.md"))), 7)
                if 参数 == ("--codex",):
                    self.assertIn("--codex 已改为 --宿主 both", 输出)

    def test_自动判断四种情况(self):
        for 工具, 预期 in (({"codex"}, "codex"), ({"claude"}, "claude-code"), ({"claude", "codex"}, "both"), (set(), None)):
            with self.subTest(工具=工具), patch.object(安装, "查找命令", side_effect=lambda 名: 名 if 名 in 工具 else None):
                # 演练避免前一次安装目录影响后一次检测。
                码, 输出 = self.跑("--演练")
                self.assertEqual(码, 0 if 预期 else 2)
                self.assertIn(f"宿主：{预期}" if 预期 else "--宿主", 输出)
                if 预期 == "both":
                    self.assertIn("安装 agents/explorer.md", 输出)
                    self.assertIn("安装 Codex agents/explorer.toml", 输出)

    def test_缺Orca或magpie时只警告且角色照装(self):
        情况 = ((set(), "orca、magpie"), ({"orca"}, "magpie"), ({"magpie"}, "orca"), ({"orca", "magpie"}, None))
        for 序号, (工具, 缺少) in enumerate(情况):
            with self.subTest(工具=工具), patch.object(安装, "查找命令", side_effect=lambda 名: 名 if 名 in 工具 else None):
                self.家 = self.家.parent / f"工具检测-{序号}"
                self.建bot("测试bot", "测试 bot")
                码, 输出 = self.跑("--宿主", "claude-code")
                self.assertEqual(码, 0, 输出)
                self.assertNotIn("按现有工具能用到", 输出)
                self.assertNotIn("WSL 或远程执行机", 输出)
                警告 = [行 for 行 in 输出.splitlines() if "v4 需要 Orca 和 magpie" in 行]
                self.assertEqual(警告, [f"警告：v4 需要 Orca 和 magpie，没装 {缺少}"] if 缺少 else [])
                self.assertEqual(len(list((self.家 / ".claude/agents").glob("*.md"))), 7)

    def test_桌面版目录也可自动判断(self):
        (self.家 / ".codex").mkdir()
        self.assertIn("宿主：codex", self.跑("--演练")[1])
        (self.家 / ".claude").mkdir()
        self.assertIn("宿主：both", self.跑("--演练")[1])

    def test_演练文件树完全不变(self):
        for 宿主 in ("codex", "claude-code", "both"):
            with self.subTest(宿主=宿主):
                前 = 快照(self.家)
                self.assertEqual(self.跑("--宿主", 宿主, "--演练", "--覆盖agent")[0], 0)
                self.assertEqual(快照(self.家), 前)
        self.跑("--宿主", "both")
        (self.家 / ".codex/agents/reviewer.toml").write_text("旧角色", encoding="utf-8", newline="\n")
        (self.bot / "SOUL.md").write_bytes(b"<!-- dispatch:begin 3.0.0 -->\nold\n<!-- dispatch:end -->\n")
        旧技能 = self.家 / ".agents/skills/dispatch"
        旧技能.mkdir(parents=True)
        (旧技能 / "SKILL.md").write_bytes(b"legacy\n")
        前 = 快照(self.家)
        码, 输出 = self.跑("--宿主", "both", "--演练", "--覆盖agent", "--清理旧技能", "--写SOUL")
        self.assertEqual(码, 0, 输出)
        for 操作 in ("安装 bots/测试bot/skills/dispatch", "写入 bots/测试bot/SOUL.md", str(旧技能), "Codex agents/reviewer.toml"):
            self.assertIn(操作, 输出)
        self.assertIn(f"[演练] 备份 {self.bot / 'SOUL.md'} →", 输出)
        self.assertEqual(快照(self.家), 前)

    def test_重复安装不改角色和个人配置也不备份角色(self):
        self.跑("--宿主", "both")
        目录们 = [self.家 / ".claude/agents", self.家 / ".codex/agents"]
        前 = [快照(目录) for 目录 in 目录们]
        配置 = self.家 / ".dispatch/config.toml"
        原配置 = 配置.read_bytes()
        码, 输出 = self.跑("--宿主", "both")
        self.assertEqual(码, 0)
        self.assertEqual([快照(目录) for 目录 in 目录们], 前)
        self.assertEqual(配置.read_bytes(), 原配置)
        self.assertFalse(list((self.家 / ".dispatch/备份").glob("*/.*/agents")))
        self.assertEqual(输出.count("已是最新，跳过"), 14)

    def test_角色保留覆盖备份和无关角色(self):
        目录 = self.家 / ".codex/agents"
        目录.mkdir(parents=True)
        for 名 in ("reviewer", "其他"):
            (目录 / f"{名}.toml").write_text("用户版本", encoding="utf-8")
        self.跑("--宿主", "codex")
        self.assertEqual((目录 / "reviewer.toml").read_text(encoding="utf-8"), "用户版本")
        self.跑("--宿主", "codex", "--覆盖agent")
        self.assertEqual((目录 / "其他.toml").read_text(encoding="utf-8"), "用户版本")
        self.assertEqual(tomllib.loads((目录 / "reviewer.toml").read_text(encoding="utf-8"))["name"], "reviewer")
        备份 = list((self.家 / ".dispatch/备份").rglob("reviewer.toml"))
        self.assertEqual(len(备份), 1)
        self.assertEqual(备份[0].read_text(encoding="utf-8"), "用户版本")

    def test_已有个人配置不生成默认值(self):
        for 条件 in ("旧目录", "环境", "新文件"):
            with self.subTest(条件=条件), tempfile.TemporaryDirectory() as 临时:
                self.家 = Path(临时)
                self.建bot("测试bot", "测试 bot")
                if 条件 == "旧目录":
                    (self.家 / ".claude/派活配置").mkdir(parents=True)
                elif 条件 == "环境":
                    os.environ["DISPATCH_CONFIG_DIR"] = str(self.家 / "自定义")
                else:
                    (self.家 / ".dispatch").mkdir()
                    (self.家 / ".dispatch/config.toml").write_text("用户", encoding="utf-8")
                self.跑("--宿主", "codex")
                if 条件 == "新文件":
                    self.assertEqual((self.家 / ".dispatch/config.toml").read_text(encoding="utf-8"), "用户")
                else:
                    self.assertFalse((self.家 / ".dispatch/config.toml").exists())
                os.environ.pop("DISPATCH_CONFIG_DIR", None)

    def test_已有新个人配置时双宿主提示实际位置并复盘(self):
        新目录 = self.家 / '.dispatch'
        新目录.mkdir()
        (新目录 / 'config.toml').write_text('用户配置', encoding='utf-8')
        (self.家 / '.claude').mkdir()
        (self.家 / '.claude/派活配置').symlink_to(新目录, target_is_directory=True)
        for 宿主 in ('claude-code', 'codex', 'both'):
            with self.subTest(宿主=宿主):
                码, 输出 = self.跑('--宿主', 宿主, '--演练')
                self.assertEqual(码, 0)
                self.assertIn(f'个人配置 {新目录} 已存在，没动它', 输出)
                self.assertNotIn(f'个人配置 {self.家 / ".claude/派活配置"} 已存在', 输出)
                self.assertIn('升级后可以', 输出)
                self.assertIn('dispatch-retro 复盘', 输出)
                self.assertNotIn('初始化引导', 输出)
                self.assertNotIn('按引导生成个人配置', 输出)

    def test_收尾个人配置位置优先环境其次新目录最后旧目录(self):
        新目录 = self.家 / '.dispatch'
        新目录.mkdir()
        (新目录 / 'config.toml').write_text('用户配置', encoding='utf-8')
        旧目录 = self.家 / '.claude/派活配置'
        旧目录.mkdir(parents=True)
        自定义 = self.家 / '自定义配置'
        os.environ['DISPATCH_CONFIG_DIR'] = str(自定义)
        self.assertIn(f'个人配置 {自定义} 已存在', self.跑('--宿主', 'both', '--演练')[1])
        os.environ.pop('DISPATCH_CONFIG_DIR')
        self.assertIn(f'个人配置 {新目录} 已存在', self.跑('--宿主', 'both', '--演练')[1])
        (新目录 / 'config.toml').unlink()
        输出 = self.跑('--宿主', 'both', '--演练')[1]
        self.assertIn(f'个人配置 {旧目录} 已存在', 输出)
        self.assertNotIn('初始化引导', 输出)

    def test_没有个人配置时保留初始化提示(self):
        for 宿主, 提示 in (('claude-code', '按引导生成个人配置'), ('codex', '走初始化引导')):
            with self.subTest(宿主=宿主):
                self.assertIn(提示, self.跑('--宿主', 宿主, '--演练')[1])

    def test_断链个人配置不创建链接目标(self):
        链接 = self.家 / ".dispatch/config.toml"
        链接.parent.mkdir()
        目标 = self.家 / ".codex/config.toml"
        目标.parent.mkdir()
        链接.symlink_to(目标)
        原链接 = 链接.readlink()
        码, 输出 = self.跑("--宿主", "codex")
        self.assertEqual(码, 0)
        self.assertFalse(目标.exists(), "不得顺着断链创建 Codex 全局配置")
        self.assertTrue(链接.is_symlink())
        self.assertEqual(链接.readlink(), 原链接)
        self.assertIn("config.toml 是链接，未改动", 输出)

    def test_个人配置链接保留已有目标(self):
        链接 = self.家 / ".dispatch/config.toml"
        链接.parent.mkdir()
        目标 = self.家 / ".codex/config.toml"
        目标.parent.mkdir()
        目标.write_bytes(b"host_config = 'keep'\n")
        链接.symlink_to(目标)
        原链接 = 链接.readlink()
        码, 输出 = self.跑("--宿主", "codex")
        self.assertEqual(码, 0)
        self.assertEqual(目标.read_bytes(), b"host_config = 'keep'\n")
        self.assertTrue(链接.is_symlink())
        self.assertEqual(链接.readlink(), 原链接)
        self.assertIn("config.toml 是链接，未改动", 输出)

    def test_默认配置排他创建保留并发出现的文件(self):
        新文件 = self.家 / ".dispatch/config.toml"
        原建目录 = Path.mkdir

        def 建目录并写入(路径, *参数, **关键字):
            原建目录(路径, *参数, **关键字)
            if 路径 == 新文件.parent:
                新文件.write_bytes(b"created_by_other_process = true\n")

        with patch.object(Path, "mkdir", 建目录并写入):
            码, 输出 = self.跑("--宿主", "codex")
        self.assertEqual(码, 0)
        self.assertEqual(新文件.read_bytes(), b"created_by_other_process = true\n")
        self.assertIn("保留现有配置", 输出)
        self.assertNotIn("默认个人配置写在", 输出)

    def test_CODEX_HOME安装和检测与家目录覆盖(self):
        自定义 = self.家.parent / "Codex家"
        自定义.mkdir()
        os.environ["CODEX_HOME"] = str(自定义)
        self.assertIn("宿主：codex", self.跑("--演练", 用家目录=False)[1])
        self.跑("--宿主", "codex", 用家目录=False)
        self.assertEqual(len(list((自定义 / "agents").glob("*.toml"))), 7)
        self.assertFalse((self.家 / ".codex").exists())
        self.跑("--宿主", "codex")
        self.assertEqual(len(list((self.家 / ".codex/agents").glob("*.toml"))), 7)

    def test_假仓库没有Git提交且保留特殊正文转义(self):
        假 = self.家.parent / "假仓库"
        (假 / "agents").mkdir(parents=True)
        正文 = '  正文 """ 和 ' + "'''" + ' 路径 C:\\目录\\文件\n末尾\n'
        (假 / "agents/假角色.md").write_text("---\nname: 假角色\ndescription: 说明: 值（含：冒号）\ndisallowedTools: Edit, Write\n---\n\n \t\n" + 正文, encoding="utf-8")
        for 名 in 安装.技能列表:
            (假 / "skills" / 名).mkdir(parents=True)
        (假 / "skills/dispatch/模板").mkdir()
        (假 / "skills/dispatch/模板/个人配置-Codex默认.toml").write_text("version = 1\n", encoding="utf-8")
        (假 / "SOUL片段.md").write_text(
            "<!-- dispatch:begin 9.8.7 -->\n假仓库的片段\n<!-- dispatch:end -->\n",
            encoding="utf-8", newline="\n",
        )
        with (
            patch.object(安装, "仓库", 假),
            patch.object(安装, "执行命令", return_value=subprocess.CompletedProcess(("git",), 128)) as 查提交,
        ):
            self.assertEqual(self.跑("--宿主", "codex")[0], 0)
        查提交.assert_called_once()
        self.assertEqual(查提交.call_args.kwargs["cwd"], 假)
        信息 = json.loads((self.bot / "skills/dispatch/安装信息.json").read_text(encoding="utf-8"))
        self.assertEqual(信息["版本"], "9.8.7")
        self.assertIsNone(信息["提交"])
        数据 = tomllib.loads((self.家 / ".codex/agents/假角色.toml").read_text(encoding="utf-8"))
        self.assertEqual(数据["developer_instructions"], 只读前言 + "\n\n" + 正文)
        self.assertEqual(数据["description"], "说明: 值（含：冒号）")


必需命令 = {"orca", "magpie", "git", "gh", "claude", "codex"}


class 初始化测试(unittest.TestCase):
    @cached_property
    def 家(self) -> Path:
        目录 = self.enterContext(tempfile.TemporaryDirectory())
        self.addCleanup(delattr, self, "家")
        return Path(目录)

    def setUp(self):
        环境 = patch.dict(os.environ, {}, clear=False)
        环境.start()
        self.addCleanup(环境.stop)
        for 键 in ("CODEX_HOME", "DISPATCH_CONFIG_DIR"):
            os.environ.pop(键, None)

    def 运行(self, 系统, 命令们, *参数, 回答=(), 终端=False, 失败=(), 体检码=0):
        已装 = set(命令们)
        历史 = []
        输出 = io.StringIO()

        def 执行(命令, **选项):
            命令 = tuple(命令)
            历史.append(命令)
            程序 = Path(命令[0]).stem
            if 命令[1:] == ("--version",):
                return subprocess.CompletedProcess(命令, int(程序 not in 已装))
            if 命令[1:3] == ("rev-parse", "HEAD"):
                return subprocess.CompletedProcess(命令, 0, stdout="aabbccdd\n")
            if any(str(项).endswith("体检.py") for 项 in 命令):
                print("✗ 模拟体检原始输出\n汇总：模拟体检")
                self.assertEqual(选项["env"]["HOME"], str(self.家))
                self.assertEqual(选项["env"]["USERPROFILE"], str(self.家))
                return subprocess.CompletedProcess(命令, 体检码)
            if 程序 == "winget":
                工具 = {"GitHub.cli": "gh", "Git.Git": "git"}[命令[3]]
            elif 程序 in ("powershell", "bash"):
                工具 = "codex" if "chatgpt.com" in 命令[-1] else "brew" if "Homebrew/install" in 命令[-1] else "claude"
            elif 程序 == "brew" and 命令[1] == "install":
                工具 = 命令[-1].split("/")[-1]
            elif 程序 == "scoop" and 命令[1] == "install":
                工具 = 命令[-1].split("/")[-1]
            elif 命令[1] in ("tap", "bucket"):
                工具 = "magpie"
                if 工具 not in 失败:
                    return subprocess.CompletedProcess(命令, 0)
            else:
                self.fail(f"意外的命令：{命令}")
            if 工具 in 失败:
                print(f"{工具} 安装器的原始报错")
                return subprocess.CompletedProcess(命令, 42)
            已装.add(工具)
            return subprocess.CompletedProcess(命令, 0)

        def 输入(提示):
            print(提示)
            return next(回覆)

        回覆 = iter(回答)
        with (
            patch.object(安装, "当前平台", return_value=系统),
            patch.object(安装, "查找命令", side_effect=lambda 名, 环境=None: 名 if Path(名).stem in 已装 else None),
            patch.object(安装, "执行命令", side_effect=执行, create=True),
            patch.object(安装.sys.stdin, "isatty", return_value=终端),
            patch("builtins.input", side_effect=输入),
            patch.object(安装.subprocess, "run", side_effect=AssertionError("禁止执行真实命令")),
            contextlib.redirect_stdout(输出),
        ):
            码 = 安装.main(["初始化", "--家目录", str(self.家), *参数])
        return 码, 输出.getvalue(), 历史

    def test_Windows只用PATH中的绝对程序路径(self):
        目录 = self.家 / "命令目录"
        目录.mkdir()
        路径内 = 目录 / "winget.exe"
        路径内.write_bytes(b"fake")
        (self.家 / "winget.exe").write_bytes(b"cwd")
        (self.家 / "scoop.cmd").write_bytes(b"cwd")
        scoop路径 = 目录 / "scoop.cmd"
        scoop路径.write_bytes(b"fake")
        环境 = {**os.environ, "PATH": os.pathsep.join((".", str(目录))), "PATHEXT": ".EXE;.CMD"}
        with (
            patch.object(安装, "当前平台", return_value="Windows"),
            contextlib.chdir(self.家),
            patch.object(安装.shutil, "which", side_effect=lambda 名, **_: str(self.家 / (名 + ".exe"))),
            patch.object(安装.subprocess, "run") as 启动,
        ):
            安装.执行命令(("winget", "--version"), env=环境)
            self.assertEqual(启动.call_args.args[0], (str(路径内), "--version"))
            安装.执行命令(("scoop", "--version"), env=环境)
            self.assertEqual(启动.call_args.args[0], (str(scoop路径), "--version"))
            scoop路径.unlink()
            with self.assertRaises(FileNotFoundError):
                安装.执行命令(("scoop", "--version"), env=环境)
        self.assertEqual(启动.call_count, 2)

    def test_初始化Windows有winget和Scoop时执行官方命令并复查(self):
        码, 输出, 历史 = self.运行("Windows", {"winget", "scoop"}, "--yes")
        self.assertEqual(码, 0, 输出)
        self.assertIn(("winget", "--version"), 历史)
        self.assertIn(("winget", "install", "--id", "Git.Git", "-e", "--source", "winget"), 历史)
        self.assertIn(("winget", "install", "--id", "GitHub.cli", "-e", "--source", "winget"), 历史)
        self.assertIn(("scoop", "bucket", "add", "magpie", "https://github.com/yetone/magpie-releases"), 历史)
        self.assertIn(("scoop", "install", "magpie/magpie"), 历史)
        self.assertIn(("powershell", "-ExecutionPolicy", "ByPass", "-c", "irm https://claude.ai/install.ps1 | iex"), 历史)
        self.assertEqual(历史.count(("winget", "--version")), 1)
        self.assertIn(("git", "--version"), 历史[历史.index(("winget", "install", "--id", "Git.Git", "-e", "--source", "winget")) + 1:])
        self.assertIn("https://github.com/stablyai/orca/releases/latest", 输出)
        self.assertIn("Settings → General → Orca CLI", 输出)

    def test_初始化Windows无winget仍可选择原生Codex并给下载链接(self):
        码, 输出, 历史 = self.运行("Windows", set(), 终端=True, 回答=("2", "y", "n"))
        self.assertEqual(码, 0, 输出)
        self.assertIn(("powershell", "-ExecutionPolicy", "ByPass", "-c", "irm https://chatgpt.com/codex/install.ps1 | iex"), 历史)
        self.assertFalse(any(命令[0] in ("winget", "scoop") for 命令 in 历史))
        self.assertIn("https://git-scm.com/downloads", 输出)
        self.assertIn("https://github.com/cli/cli/releases/latest", 输出)
        self.assertIn("https://github.com/yetone/magpie-releases/releases/latest", 输出)
        self.assertEqual(输出.count("开始安装？[y/N]"), 1)

    def test_初始化macOS有brew时使用指定的Orca套件及magpie仓库(self):
        码, 输出, 历史 = self.运行("Darwin", {"brew", "codex"}, "--yes")
        self.assertEqual(码, 0, 输出)
        for 命令 in (
            ("brew", "--version"), ("brew", "install", "--cask", "stablyai/orca/orca"),
            ("brew", "tap", "yetone/magpie-releases", "https://github.com/yetone/magpie-releases"),
            ("brew", "install", "magpie"), ("brew", "install", "git"), ("brew", "install", "gh"),
        ):
            self.assertIn(命令, 历史)
        self.assertFalse(any("claude.ai/install.sh" in " ".join(命令) for 命令 in 历史))

    def test_初始化macOS没有brew可以拒绝并继续原生安装(self):
        码, 输出, 历史 = self.运行("Darwin", set(), 终端=True, 回答=("", "n", "y", "n"))
        self.assertEqual(码, 0, 输出)
        self.assertIn('/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"', 输出)
        Claude命令 = ("/bin/bash", "-o", "pipefail", "-c", "curl -fsSL https://claude.ai/install.sh | bash")
        self.assertIn(Claude命令, 历史)
        计划 = 输出.split("将运行的官方安装命令：\n", 1)[1].splitlines()[0]
        self.assertEqual(tuple(shlex.split(计划)), Claude命令)
        self.assertFalse(any(命令[0] == "brew" for 命令 in 历史))
        self.assertFalse(any("Homebrew/install" in " ".join(命令) for 命令 in 历史))
        self.assertLess(输出.index("Homebrew/install"), 输出.index("安装 Homebrew？"))
        self.assertLess(输出.index("claude.ai/install.sh"), 输出.index("开始安装？"))

    def test_初始化macOS识别默认目录中未加入PATH的brew(self):
        brew目录 = self.家 / "Homebrew" / "bin"
        brew目录.mkdir(parents=True)
        (brew目录 / "brew").write_bytes(b"fake")
        (brew目录 / "brew").chmod(0o755)
        输出 = io.StringIO()
        with (
            patch.object(安装, "当前平台", return_value="Darwin"),
            patch.dict(os.environ, {"PATH": ""}),
            patch.object(安装, "Homebrew目录", (brew目录,), create=True),
            patch.object(安装.subprocess, "run", side_effect=AssertionError("演练不能执行命令")),
            contextlib.redirect_stdout(输出),
        ):
            self.assertEqual(安装.main(["初始化", "--演练", "--家目录", str(self.家)]), 0)
        self.assertNotIn("Homebrew/install", 输出.getvalue())
        self.assertIn("brew install git", 输出.getvalue())

    def test_初始化macOS没有brew按yes装brew再装Codex(self):
        码, 输出, 历史 = self.运行("Darwin", set(), "--宿主", "codex", "--yes")
        self.assertEqual(码, 0, 输出)
        安装brew = 历史.index(("/bin/bash", "-c", '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'))
        self.assertGreater(历史.index(("brew", "install", "--cask", "codex")), 安装brew)

    def test_初始化Linux只列官方链接和可选项(self):
        码, 输出, 历史 = self.运行("Linux", {"claude"}, "--yes")
        self.assertEqual(码, 0, 输出)
        self.assertTrue(all(命令[1:] == ("--version",) or any(str(项).endswith("体检.py") for 项 in 命令) for 命令 in 历史))
        for 字样 in ("https://github.com/stablyai/orca/releases/latest", "https://github.com/yetone/magpie-releases/releases/latest", "WSL 开发机", "远程执行机", "MCP 服务", "mattpocock/skills"):
            self.assertIn(字样, 输出)

    def test_初始化工具齐全不问是否安装工具(self):
        码, 输出, 历史 = self.运行("Windows", 必需命令, 终端=True, 回答=("y", "n"))
        self.assertEqual(码, 0, 输出)
        self.assertEqual(输出.count("开始安装？[y/N]"), 1)
        self.assertNotIn("安装第三方工具", 输出)
        self.assertNotIn("winget", 输出)
        self.assertTrue(all(命令[1:] == ("--version",) or any(str(项).endswith("体检.py") for 项 in 命令) for 命令 in 历史))
        self.assertEqual(len(list((self.家 / ".claude/agents").glob("*.md"))), 7)
        self.assertEqual(len(list((self.家 / ".codex/agents").glob("*.toml"))), 7)
        self.assertIn("先在 Orca 里建一个 bot，再跑 安装.py --bot <名字> --写SOUL", 输出)

    def test_初始化只有手动安装项也确认且拒绝时不执行命令(self):
        码, 输出, 历史 = self.运行("Linux", {"claude"}, 终端=True, 回答=("n",))
        self.assertEqual(码, 0, 输出)
        self.assertIn("开始安装？[y/N]", 输出)
        self.assertNotIn("安装第三方工具", 输出)
        self.assertIn("https://git-scm.com/downloads", 输出)
        self.assertEqual(历史, [])
        self.assertEqual(快照(self.家), {})

    def test_初始化骨架失败仍报告工具失败并运行体检(self):
        配置根 = self.家 / ".dispatch"
        配置根.write_bytes(b"keep")
        码, 输出, _ = self.运行("Darwin", {"brew", "claude"}, "--yes", 失败={"magpie"})
        self.assertNotEqual(码, 0, 输出)
        self.assertEqual(配置根.read_bytes(), b"keep")
        self.assertIn("✗ 模拟体检原始输出", 输出)
        汇总 = 输出.split("安装失败", 1)[1]
        self.assertIn("配置骨架", 汇总)
        self.assertIn("https://github.com/yetone/magpie-releases/releases/latest", 汇总)
        self.assertIn("下一步", 汇总)

    def test_初始化个别工具失败继续并带手动链接退出非零(self):
        码, 输出, 历史 = self.运行("Darwin", {"brew", "claude"}, "--yes", 失败={"magpie"})
        self.assertNotEqual(码, 0, 输出)
        self.assertIn("magpie 安装器的原始报错", 输出)
        self.assertNotIn(("brew", "install", "magpie"), 历史)
        self.assertGreater(历史.index(("brew", "install", "gh")), 历史.index(("brew", "tap", "yetone/magpie-releases", "https://github.com/yetone/magpie-releases")))
        汇总 = 输出.split("安装失败", 1)[-1]
        self.assertIn("https://github.com/yetone/magpie-releases/releases/latest", 汇总)
        self.assertIn("下一步", 汇总)

    def test_初始化演练不执行命令也不写文件(self):
        前 = 快照(self.家)
        码, 输出, 历史 = self.运行("Windows", {"winget"}, "--演练", "--yes")
        self.assertEqual(码, 0, 输出)
        self.assertEqual(历史, [])
        self.assertEqual(快照(self.家), 前)
        self.assertIn("winget install --id Git.Git", 输出)
        self.assertIn("检查配置.json", 输出)
        self.assertIn("体检.py", 输出)
        self.assertNotIn("开始安装？", 输出)

    def test_初始化非终端没有yes时只列计划并退出非零(self):
        前 = 快照(self.家)
        码, 输出, 历史 = self.运行("Windows", {"winget"})
        self.assertNotEqual(码, 0, 输出)
        self.assertIn("winget install --id Git.Git", 输出)
        self.assertIn("--yes", 输出)
        self.assertEqual(快照(self.家), 前)
        self.assertEqual(历史, [])

    def test_初始化拒绝开始后也只列计划(self):
        前 = 快照(self.家)
        码, 输出, 历史 = self.运行("Windows", {"claude", "winget"}, 终端=True, 回答=("",))
        self.assertEqual(码, 0, 输出)
        self.assertIn("开始安装？", 输出)
        self.assertEqual(快照(self.家), 前)
        self.assertEqual(历史, [])

    def 建bot(self, 目录名, 名字, agent="claude-code"):
        目录 = self.家 / ".orca/bots" / 目录名
        目录.mkdir(parents=True)
        (目录 / "bot.json").write_text(
            json.dumps({"name": 名字, "agent": agent}, ensure_ascii=False), encoding="utf-8", newline="\n",
        )
        return 目录

    def test_初始化补齐配置骨架且保留已有文件(self):
        配置根 = self.家 / ".dispatch"
        配置根.mkdir()
        已有 = {"config.toml": b"# keep\r\n", "本机条件.md": b"notes\n", "其他.txt": b"keep"}
        for 名, 内容 in 已有.items():
            (配置根 / 名).write_bytes(内容)
        码, 输出, _ = self.运行("Linux", 必需命令, "--yes")
        self.assertEqual(码, 0, 输出)
        for 名, 内容 in 已有.items():
            self.assertEqual((配置根 / 名).read_bytes(), 内容)
        self.assertEqual((配置根 / "复盘记录.md").read_text(encoding="utf-8"), "# 复盘记录\n")
        self.assertTrue((配置根 / "组合").is_dir())
        检查 = (配置根 / "检查配置.json").read_bytes()
        self.assertNotIn(b"\r", 检查)
        self.assertEqual(json.loads(检查.decode("utf-8")), {
            "检查超时秒": 30, "远程环境": [], "扩展检查": [],
            "落点检查": {"兜底最少请求数": 10, "兜底占比阈值": 0.3},
        })
        self.assertFalse((配置根 / "组合/当前组合.txt").exists())
        (配置根 / "本机条件.md").unlink()
        (配置根 / "检查配置.json").write_bytes(b'{"test":true}\n')
        self.assertEqual(self.运行("Linux", 必需命令, "--yes")[0], 0)
        self.assertEqual((配置根 / "检查配置.json").read_bytes(), b'{"test":true}\n')
        # 本机条件.md 是 dispatch-retro 判断是否首次引导的依据。
        self.assertFalse((配置根 / "本机条件.md").exists())

    def test_初始化全局片段只问一次并可拒绝(self):
        规则 = self.家 / ".claude/CLAUDE.md"
        规则.parent.mkdir()
        规则.write_bytes(b"my rules\r\n")
        码, 输出, _ = self.运行("Linux", 必需命令, 终端=True, 回答=("y", "n"))
        self.assertEqual(码, 0, 输出)
        self.assertEqual(输出.count("写入全局规则片段（先备份）？"), 1)
        self.assertEqual(规则.read_bytes(), b"my rules\r\n")
        self.assertFalse((self.家 / ".codex/AGENTS.md").exists())
        self.assertFalse((self.家 / ".dispatch/备份").exists())

    def test_初始化全局片段备份优先且不重复追加(self):
        目标们 = [self.家 / ".claude/CLAUDE.md", self.家 / ".codex/AGENTS.md"]
        原文 = b"my rules\r\n"
        for 目标 in 目标们:
            目标.parent.mkdir()
            目标.write_bytes(原文)
        码, 输出, _ = self.运行("Linux", 必需命令, 终端=True, 回答=("y", "y"))
        self.assertEqual(码, 0, 输出)
        新内容 = []
        for 目标 in 目标们:
            相对路径 = 目标.relative_to(self.家)
            self.assertLess(输出.index(f"备份 {目标}"), 输出.index(f"写入 {目标}"))
            备份, = (self.家 / ".dispatch/备份").glob(f"*/{相对路径.as_posix()}")
            self.assertEqual(备份.read_bytes(), 原文)
            实际 = 目标.read_bytes()
            self.assertTrue(实际.startswith(原文 + b"\n"))
            self.assertIn("## 多模型派活".encode(), 实际)
            self.assertNotIn(b"```markdown", 实际)
            新内容.append(实际)
        码, 输出, _ = self.运行("Linux", 必需命令, "--yes")
        self.assertEqual(码, 0, 输出)
        self.assertEqual([目标.read_bytes() for 目标 in 目标们], 新内容)
        self.assertEqual(len(list((self.家 / ".dispatch/备份").iterdir())), 1)

    def test_初始化列出多个bot并只安装选择项且原样显示体检(self):
        第一个 = self.建bot("a", "第一个 bot")
        第二个 = self.建bot("b", "第二个 bot", "codex")
        第三个 = self.建bot("c", "第三个 bot")
        (第三个 / "SOUL.md").write_bytes(b"keep\r\n")
        码, 输出, 历史 = self.运行("Linux", 必需命令, 终端=True, 回答=("y", "n", "1，3"), 体检码=1)
        self.assertEqual(码, 0, 输出)
        for 名 in ("第一个 bot", "第二个 bot", "第三个 bot"):
            self.assertIn(名, 输出)
        for 目录 in (第一个, 第三个):
            for 名 in ("dispatch", "dispatch-feedback", "dispatch-retro"):
                self.assertTrue((目录 / "skills" / 名 / "SKILL.md").is_file())
            self.assertIn(SOUL片段, (目录 / "SOUL.md").read_bytes())
            信息 = json.loads((目录 / "skills/dispatch/安装信息.json").read_text(encoding="utf-8"))
            self.assertEqual(信息["来源"], str(根))
        self.assertEqual((第三个 / "SOUL.md").read_bytes(), b"keep\r\n\n" + SOUL片段 + b"\n")
        self.assertEqual((self.家 / ".dispatch/备份").glob("*/bots/c/SOUL.md").__next__().read_bytes(), b"keep\r\n")
        self.assertFalse((第二个 / "skills").exists())
        self.assertFalse((第二个 / "SOUL.md").exists())
        self.assertEqual(sum(命令[1:3] == ("rev-parse", "HEAD") for 命令 in 历史), 1)
        self.assertIn("✗ 模拟体检原始输出\n汇总：模拟体检\n\n下一步", 输出)
        self.assertIn("/dispatch-retro", 输出)

    def test_初始化yes和回车都默认跳过bot但支持显式bot(self):
        目录 = self.建bot("a", "已有 bot")
        for 参数, 终端, 回答 in ((("--yes",), False, ()), ((), True, ("y", "n", ""))):
            with self.subTest(参数=参数):
                码, 输出, _ = self.运行("Linux", 必需命令, *参数, 终端=终端, 回答=回答)
                self.assertEqual(码, 0, 输出)
                self.assertIn("已有 bot", 输出)
                self.assertFalse((目录 / "skills").exists())
                self.assertFalse((目录 / "SOUL.md").exists())
        码, 输出, _ = self.运行("Linux", 必需命令, "--bot", "已有 bot", "--yes")
        self.assertEqual(码, 0, 输出)
        self.assertTrue((目录 / "skills/dispatch/SKILL.md").is_file())
        self.assertEqual((目录 / "SOUL.md").read_bytes(), SOUL片段 + b"\n")

    def test_初始化SOUL解码或标记失败进汇总并继续其余bot(self):
        解码 = self.建bot("a", "解码失败") / "SOUL.md"
        残缺 = self.建bot("b", "标记残缺") / "SOUL.md"
        正常 = self.建bot("c", "正常") / "SOUL.md"
        解码.write_bytes(b"\xff")
        残缺.write_bytes(b"<!-- dispatch:begin 3.0.0 -->\n")
        码, 输出, _ = self.运行("Linux", 必需命令, "--yes", "--bot", "a", "--bot", "b", "--bot", "c")
        self.assertNotEqual(码, 0, 输出)
        汇总 = 输出.split("安装失败", 1)[1]
        self.assertIn("bots/a/SOUL.md", 汇总)
        self.assertIn("bots/b/SOUL.md", 汇总)
        self.assertIn("标记残缺", 汇总)
        self.assertEqual(输出.count("从这个 bot 的下一个新聊天起生效"), 1)
        self.assertEqual(正常.read_bytes(), SOUL片段 + b"\n")
        self.assertEqual(解码.read_bytes(), b"\xff")
        self.assertEqual(残缺.read_bytes(), b"<!-- dispatch:begin 3.0.0 -->\n")

    def test_初始化跳过全局和SOUL符号链接并汇总(self):
        全局 = self.家 / ".claude/CLAUDE.md"
        全局.parent.mkdir()
        SOUL = self.建bot("a", "链接") / "SOUL.md"
        链接目标 = self.家 / "自己的规则.md"
        链接目标.write_bytes(b"keep")
        全局.symlink_to(链接目标)
        SOUL.symlink_to(self.家 / "断链目标.md")
        码, 输出, _ = self.运行("Linux", 必需命令, "--yes", "--bot", "a")
        self.assertNotEqual(码, 0, 输出)
        汇总 = 输出.split("安装失败", 1)[1]
        self.assertIn(str(全局), 汇总)
        self.assertIn("bots/a/SOUL.md", 汇总)
        self.assertEqual(汇总.count("符号链接"), 2)
        self.assertNotIn("从这个 bot 的下一个新聊天起生效", 输出)
        self.assertTrue(全局.is_symlink())
        self.assertTrue(SOUL.is_symlink())
        self.assertEqual(链接目标.read_bytes(), b"keep")
        self.assertFalse(SOUL.exists())

    def test_全局片段有稳定标记时按标记去重(self):
        来源 = self.家 / "片段.md"
        目标 = self.家 / "规则.md"
        来源.write_bytes(b"```markdown\n<!-- dispatch:begin 4.1.0 -->\nnew\n<!-- dispatch:end -->\n```\n")
        原文 = b"my rules\r\n\r\n<!-- dispatch:begin 4.0.0 -->\r\nold\r\n<!-- dispatch:end -->\r\n"
        目标.write_bytes(原文)
        装 = 安装.安装器(self.家, False)
        with contextlib.redirect_stdout(io.StringIO()):
            装.写全局片段(来源, 目标, "规则.md")
        self.assertEqual(目标.read_bytes(), 原文)
        self.assertFalse((self.家 / ".dispatch/备份").exists())

    def test_初始化旧Python直接退出(self):
        with patch.object(安装.sys, "version_info", (3, 10, 20)):
            码, 输出, 历史 = self.运行("Windows", {"winget"}, "--yes")
        self.assertNotEqual(码, 0, 输出)
        self.assertIn("Python 3.11", 输出)
        self.assertEqual(历史, [])
        self.assertEqual(快照(self.家), {})


if __name__ == "__main__":
    unittest.main()
