"""用临时状态库、配置文件和会话记录验证 Codex 速度档查询。"""

import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def create_state_db(path: Path, payload: str, *, wal: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path)) as connection:
        if wal:
            connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("CREATE TABLE profile_state_documents (domain TEXT, payload TEXT)")
        connection.execute("INSERT INTO profile_state_documents VALUES (?, ?)", ("settings", payload))
        connection.commit()


def orca_settings(tier: str | None = "default", *, model: str = "示例来源/合成模型", launch_model: str | None = None, launch_options: dict[str, str] | None = None) -> str:
    settings: dict[str, object] = {"nativeChatSessionOptions": {"codex": {
        "model": model,
        "valuesByModel": {model: {} if tier is None else {"serviceTier": tier}},
    }}}
    if launch_model is not None or launch_options is not None:
        choice: dict[str, object] = {"options": launch_options or {}}
        if launch_model is not None:
            choice["model"] = launch_model
        settings["agentLaunchChoices"] = {"codex": choice}
    return json.dumps(settings)


class 速度档测试(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.database = self.root / "状态 副本#示例" / "profile-state.db"
        self.codex_home = self.root / "Codex"
        self.codex_home.mkdir()
        self.config = self.codex_home / "config.toml"
        environment = patch.dict("os.environ", {
            "DISPATCH_ORCA_STATE_DB": str(self.database),
            "CODEX_HOME": str(self.codex_home),
            "APPDATA": str(self.root / "应用数据"),
            "XDG_CONFIG_HOME": str(self.root / "应用配置"),
        }, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        home = patch.object(Path, "home", return_value=self.root)
        home.start()
        self.addCleanup(home.stop)

    def run_cli(self, *args: str) -> tuple[int, str]:
        from Codex速度档 import main

        with redirect_stdout(io.StringIO()) as output:
            result = main(list(args))
        return result, output.getvalue().strip()


class 默认速度档测试(速度档测试):
    def test_另选不同模型时新派标准而续接仍用记住的极速(self):
        from Codex速度档 import check_codex_speed_tier

        create_state_db(self.database, orca_settings("ultrafast", launch_model="合成模型", launch_options={"effort": "high"}))
        self.config.write_text('service_tier = "default"\n', encoding="utf-8")
        healthy, message = check_codex_speed_tier()
        self.assertFalse(healthy)
        self.assertIn("ultrafast（模型 示例来源/合成模型）", message)
        self.assertIn("选了新对话默认模型 合成模型", message)
        self.assertIn("新派的 worker 不受影响", message)
        self.assertIn("续接旧会话时会带上 ultrafast", message)
        self.assertIn("如果在 Orca 设置里把新对话默认模型改回 示例来源/合成模型，新派的 worker 也会带上 ultrafast", message)
        self.assertEqual(self.run_cli(), (1, message))

    def test_同个模型或没另写模型时保留记住的极速(self):
        for index, launch_model in enumerate(("示例来源/合成模型", None)):
            with self.subTest(launch_model=launch_model):
                path = self.root / str(index) / self.database.name
                create_state_db(path, orca_settings("ultrafast", launch_model=launch_model, launch_options={"effort": "high"}))
                with patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": str(path)}):
                    code, message = self.run_cli()
                self.assertEqual(code, 1)
                self.assertTrue(message.startswith("Orca 给 Codex 记住的默认速度档是 ultrafast（模型 示例来源/合成模型）：派 Codex 类型的 worker 会原样带上它，按加速价扣额度。先别派，请负责人在 Orca 里改回标准"))

    def test_新对话默认模型的速度档优先(self):
        create_state_db(self.database, orca_settings("ultrafast", launch_model="另选/模型", launch_options={"serviceTier": "priority"}))
        code, message = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("priority（模型 另选/模型）", message)
        self.assertNotIn("ultrafast", message)

    def test_同个模型时新选项也能覆盖速度档(self):
        create_state_db(self.database, orca_settings("ultrafast", launch_model="示例来源/合成模型", launch_options={"serviceTier": "default"}))
        code, message = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("新派的 worker 不受影响", message)
        self.assertIn("续接旧会话", message)

    def test_记住的模型和另选模型都用标准档(self):
        create_state_db(self.database, orca_settings(launch_model="另选/模型"))
        self.config.write_text('service_tier = "default"\n', encoding="utf-8")
        self.assertEqual(self.run_cli(), (0, "Orca 给 Codex 记住的默认速度档是标准（模型 示例来源/合成模型）；Codex 自己的配置也是标准；设置里另给 Codex 选了新对话默认模型 另选/模型"))

    def test_没记住速度档且没有新对话默认选项(self):
        create_state_db(self.database, orca_settings(None))
        self.assertEqual(self.run_cli(), (0, "Orca 给 Codex 记住的默认速度档是标准（模型 示例来源/合成模型）；Codex 自己的配置没找到，没查"))

    def test_缺少默认模型时按标准算(self):
        for index, payload in enumerate(({}, {"nativeChatSessionOptions": {}}, {"nativeChatSessionOptions": {"codex": {"valuesByModel": {}}}})):
            with self.subTest(payload=payload):
                path = self.root / str(index) / self.database.name
                create_state_db(path, json.dumps(payload))
                with patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": str(path)}):
                    code, message = self.run_cli()
                self.assertEqual(code, 0)
                self.assertIn("Orca 里没有给 Codex 记住默认模型，按标准算", message)

    def test_无效JSON和无效数据库均报异常并说明原因(self):
        for index, (is_db, reason) in enumerate(((True, "读不懂 Orca 设置：Expecting value"), (False, "file is not a database"))):
            with self.subTest(reason=reason):
                path = self.root / str(index) / self.database.name
                if is_db:
                    create_state_db(path, "无效 JSON")
                else:
                    path.parent.mkdir()
                    path.write_text("无效数据库", encoding="utf-8")
                with patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": str(path)}):
                    code, message = self.run_cli()
                self.assertEqual(code, 2)
                self.assertIn(f"读不了 Orca 的状态库，没查到（{reason}", message)
                self.assertIn("派 Codex 类型的 worker 之前请先确认速度档", message)

    def test_没有设置行和设置类型错误均报读不懂(self):
        for index, settings in enumerate((None, [], {"agentLaunchChoices": []}, {"nativeChatSessionOptions": {"codex": {"model": 42}}}, {"agentLaunchChoices": {"codex": {"options": {"serviceTier": False}}}})):
            with self.subTest(settings=settings):
                path = self.root / str(index) / self.database.name
                create_state_db(path, json.dumps(settings))
                if settings is None:
                    with closing(sqlite3.connect(path)) as connection:
                        connection.execute("DELETE FROM profile_state_documents")
                        connection.commit()
                code, message = self.run_cli("--state-db", str(path))
                self.assertEqual(code, 2)
                self.assertIn("读不懂 Orca 设置", message)

    def test_显式指定不存在的状态库报异常(self):
        code, message = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("指定的状态库不存在", message)
        self.assertIn(str(self.database), message)
        create_state_db(self.database, orca_settings())
        missing = self.root / "不存在.db"
        code, message = self.run_cli("--state-db", str(missing))
        self.assertEqual(code, 2)
        self.assertIn(str(missing), message)

    def test_复制失败报异常并保留系统原因(self):
        create_state_db(self.database, orca_settings())
        with patch("shutil.copyfile", side_effect=PermissionError("文件被占用")):
            code, message = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("读不了 Orca 的状态库，没查到（文件被占用）", message)

    def test_Codex配置存在却读不了时也报异常(self):
        create_state_db(self.database, orca_settings())
        self.config.write_bytes(bytes([255, 255]))
        code, message = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("读不了 Codex 自己的配置，没查到", message)

    def test_没有状态库时跳过(self):
        with patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": ""}):
            self.assertEqual(self.run_cli(), (0, "没找到 Orca 的状态库，跳过"))
            self.config.write_text('service_tier = "default"\n', encoding="utf-8")
            self.assertEqual(self.run_cli(), (0, "没找到 Orca 的状态库，跳过；Codex 自己的配置也是标准"))

    def test_顶层单引号速度档和前后注释(self):
        self.config.write_text('# service_tier = "default"\n\n  service_tier = \'priority\'  # 示例\n', encoding="utf-8")
        with patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": ""}):
            code, message = self.run_cli()
        self.assertEqual(code, 1)
        self.assertEqual(message, f"没找到 Orca 的状态库，跳过；Codex 自己的配置里速度档是 priority（{self.config} 的 service_tier）：Orca 没带速度档的会话会用它。请负责人改回 default")

    def test_TOML中带引号的速度档键也会触发异常(self):
        create_state_db(self.database, orca_settings())
        self.config.write_text('"service_tier" = "priority"\n', encoding="utf-8")
        code, message = self.run_cli()
        self.assertEqual(code, 1)
        self.assertIn("配置里速度档是 priority", message)

    def test_TOML格式或速度档类型无效时报告读不了(self):
        create_state_db(self.database, orca_settings())
        for text in ('service_tier = [', 'service_tier = 42'):
            with self.subTest(text=text):
                self.config.write_text(text, encoding="utf-8")
                code, message = self.run_cli()
                self.assertEqual(code, 2)
                self.assertIn("读不了 Codex 自己的配置", message)

    def test_配置速度档标准空缺和分段中的值(self):
        create_state_db(self.database, orca_settings())
        for text in ('service_tier = "default"', 'service_tier = ""', '# service_tier = "fast"', 'model = "示例"', ' [profiles."示例"]\nservice_tier = "fast"'):
            with self.subTest(text=text):
                self.config.write_text(text, encoding="utf-8")
                code, message = self.run_cli()
                self.assertEqual(code, 0)
                self.assertIn("Codex 自己的配置也是标准", message)

    def test_两处异常分两行(self):
        create_state_db(self.database, orca_settings("fast"))
        self.config.write_text('service_tier = "priority"', encoding="utf-8")
        code, message = self.run_cli()
        self.assertEqual(code, 1)
        orca_line, codex_line = message.splitlines()
        self.assertIn("速度档是 fast（模型 示例来源/合成模型）", orca_line)
        self.assertIn("配置里速度档是 priority", codex_line)

    def test_检查多个Orca配置和平台路径(self):
        paths = {
            "win32": self.root / "应用数据" / "orca",
            "darwin": self.root / "Library" / "Application Support" / "orca",
            "linux": self.root / "应用配置" / "orca",
        }
        for platform, root in paths.items():
            with self.subTest(platform=platform):
                create_state_db(root / "profiles" / "01-标准" / self.database.name, orca_settings())
                create_state_db(root / "profiles" / "02-加速" / self.database.name, orca_settings("ultrafast", model="另一个/模型"))
                with patch("sys.platform", platform), patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": ""}):
                    code, message = self.run_cli()
                self.assertEqual(code, 1)
                self.assertIn("ultrafast（模型 另一个/模型）", message)

    def test_部分状态库读不了仍报告另一个库的加速档(self):
        profiles = self.root / ".config" / "orca" / "profiles"
        unreadable = profiles / "01-坏库" / self.database.name
        unreadable.parent.mkdir(parents=True)
        unreadable.write_text("无效数据库", encoding="utf-8")
        create_state_db(profiles / "02-加速" / self.database.name, orca_settings("priority"))
        with patch("sys.platform", "linux"), patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": "", "XDG_CONFIG_HOME": ""}):
            code, message = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("读不了 Orca 的状态库，没查到（file is not a database）", message)
        self.assertIn("priority（模型 示例来源/合成模型）", message)

    def test_另一个状态库标准也会报告读不到的库(self):
        profiles = self.root / "应用数据" / "orca" / "profiles"
        create_state_db(profiles / "01-标准" / self.database.name, orca_settings())
        create_state_db(profiles / "02-设置损坏" / self.database.name, "无效 JSON")
        unreadable = profiles / "03-坏库" / self.database.name
        unreadable.parent.mkdir(parents=True)
        unreadable.write_text("无效数据库", encoding="utf-8")
        with patch("sys.platform", "win32"), patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": ""}):
            code, message = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("没查到（读不懂 Orca 设置：Expecting value", message)
        self.assertIn("没查到（file is not a database）", message)

    def test_状态库所在目录无法列出时报告原因(self):
        with patch("sys.platform", "win32"), patch.dict("os.environ", {"DISPATCH_ORCA_STATE_DB": ""}), patch.object(Path, "iterdir", side_effect=PermissionError("无法列出配置目录")):
            code, message = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("读不了 Orca 的状态库，没查到（无法列出配置目录）", message)

    def test_预写日志里的新速度档从只读副本读取(self):
        create_state_db(self.database, orca_settings(), wal=True)
        temporary_root = self.root / "复制位置"
        temporary_root.mkdir()
        with closing(sqlite3.connect(self.database)) as writer:
            writer.execute("UPDATE profile_state_documents SET payload = ?", (orca_settings("ultrafast"),))
            writer.commit()
            self.assertGreater(self.database.with_name("profile-state.db-wal").stat().st_size, 0)
            original_connect = sqlite3.connect

            def inspect_database(location: str, *, uri: bool) -> sqlite3.Connection:
                self.assertTrue(uri)
                copy, mode = location.rsplit("?", 1)
                self.assertEqual(mode, "mode=ro")
                self.assertTrue(copy.startswith(temporary_root.as_uri() + "/"))
                self.assertNotEqual(copy, self.database.as_uri())
                (copy_dir,) = temporary_root.iterdir()
                for name in ("profile-state.db", "profile-state.db-wal", "profile-state.db-shm"):
                    self.assertEqual((copy_dir / name).read_bytes(), (self.database.parent / name).read_bytes())
                return original_connect(location, uri=uri)

            with patch("tempfile.tempdir", str(temporary_root)), patch("sqlite3.connect", side_effect=inspect_database) as connect:
                code, message = self.run_cli()
            connect.assert_called_once()
            self.assertEqual(code, 1)
            self.assertIn("ultrafast（模型 示例来源/合成模型）", message)
        self.assertEqual(list(temporary_root.iterdir()), [])

    def test_复制主库后碰上检查点会重试并读到极速(self):
        create_state_db(self.database, orca_settings(), wal=True)
        copyfile = shutil.copyfile
        main_copies = 0
        with closing(sqlite3.connect(self.database)) as writer:
            writer.execute("UPDATE profile_state_documents SET payload = ?", (orca_settings("ultrafast"),))
            writer.commit()

            def copy_and_checkpoint(source: Path, destination: Path) -> Path:
                nonlocal main_copies
                copyfile(source, destination)
                if source == self.database:
                    main_copies += 1
                    if main_copies == 1:
                        self.assertEqual(writer.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone(), (0, 0, 0))
                return destination

            with patch("shutil.copyfile", side_effect=copy_and_checkpoint):
                code, message = self.run_cli()
        self.assertEqual(main_copies, 2)
        self.assertEqual(code, 1)
        self.assertIn("速度档是 ultrafast", message)

    def test_文件持续变化时退出二且不读临时副本(self):
        from Codex速度档 import SNAPSHOT_ATTEMPTS

        create_state_db(self.database, orca_settings())
        copyfile = shutil.copyfile

        def copy_and_touch(source: Path, destination: Path) -> Path:
            copyfile(source, destination)
            info = source.stat()
            os.utime(source, ns=(info.st_atime_ns, info.st_mtime_ns + 2_000_000_000))
            return destination

        with patch("shutil.copyfile", side_effect=copy_and_touch) as copy, patch("sqlite3.connect") as connect:
            code, message = self.run_cli()
        self.assertEqual(copy.call_count, SNAPSHOT_ATTEMPTS)
        connect.assert_not_called()
        self.assertEqual(code, 2)
        self.assertIn("仍取不到一致快照", message)


class 派活会话速度档测试(速度档测试):
    dispatch_id = "ctx_abcdef123456"
    model = "gpt-合成模型"

    def preamble(self, dispatch_id: str, body: str = "合成任务") -> str:
        return ("You are working inside Orca, a multi-agent IDE. You are a dispatched worker.\n"
                "Your task ID is: task_123\n\n=== CLI COMMANDS ===\n"
                f"orca orchestration send --type worker_done --task-id task_123 --dispatch-id {dispatch_id} --outcome succeeded\n"
                f"\n=== TASK ===\n{body}")

    def write_session(self, *, tiers: tuple[str | None, ...] = ("ultrafast",), dispatch_line: int = 10, age_days: int = 0, task_text: str | None = None, role: str = "user") -> None:
        sessions = self.codex_home / "sessions" / "2026" / "11" / "29"
        sessions.mkdir(parents=True, exist_ok=True)
        lines: list[dict[str, object]] = [{} for _ in range(max(10, dispatch_line))]
        text = task_text if task_text is not None else self.preamble(self.dispatch_id)
        lines[dispatch_line - 1] = {"type": "response_item", "payload": {
            "type": "message", "role": role, "content": [{"type": "input_text", "text": text}],
        }}
        for index, tier in enumerate(tiers):
            settings = {"model": self.model}
            if tier is not None:
                settings["service_tier"] = tier
            event: dict[str, object] = {"type": "event_msg", "payload": {"type": "thread_settings_applied", "thread_settings": settings}}
            if index == 0:
                lines[8] = event
            else:
                lines.append(event)
        path = sessions / f"rollout-2026-11-29T00-00-0{age_days}-示例.jsonl"
        path.write_text("\n".join(json.dumps(line, ensure_ascii=False) for line in lines) + "\n", encoding="utf-8")
        modified = path.stat().st_mtime - age_days * 86400
        os.utime(path, (modified, modified))

    def test_第九行的极速设置和第十行的派活编号(self):
        self.write_session()
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (1, f"派活 {self.dispatch_id} 的会话：模型 {self.model}，速度档 ultrafast"))

    def test_标准和缺少速度档键均为标准(self):
        for tier in ("default", None):
            with self.subTest(tier=tier):
                self.write_session(tiers=(tier,))
                self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (0, f"派活 {self.dispatch_id} 的会话：模型 {self.model}，速度档标准"))

    def test_编号仅在第四十行时不认(self):
        self.write_session(dispatch_line=40)
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (2, f"没找到派活 {self.dispatch_id} 的会话记录"))

    def test_中途换档按首次出现顺序列出(self):
        self.write_session(tiers=("ultrafast", "ultrafast", "default"))
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (1, f"派活 {self.dispatch_id} 的会话：模型 {self.model}，速度档 ultrafast → default"))

    def test_近期没命中时找更早的会话(self):
        self.write_session(dispatch_line=40)
        self.write_session(age_days=8)
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (1, f"派活 {self.dispatch_id} 的会话：模型 {self.model}，速度档 ultrafast"))

    def test_优先使用最近七天改过的会话(self):
        self.write_session(tiers=("default",), age_days=8)
        self.write_session()
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id)[0], 1)

    def test_自己的派活标记优先于较新的正文和前缀相同编号(self):
        self.write_session(tiers=("default",), age_days=8)
        self.write_session(task_text=self.preamble(f"{self.dispatch_id}_另一个", f"检查 {self.dispatch_id}"))
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (0, f"派活 {self.dispatch_id} 的会话：模型 {self.model}，速度档标准"))

    def test_任务正文和其他会话中的编号都不算归属(self):
        reference = f"检查其他派活 --task-id task_123 --dispatch-id {self.dispatch_id}"
        self.write_session(tiers=("default",), task_text=self.preamble("ctx_其他会话", reference))
        self.write_session(tiers=("default",), age_days=1, task_text=reference)
        self.write_session(tiers=("default",), age_days=2, task_text=self.preamble(self.dispatch_id), role="assistant")
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (2, f"没找到派活 {self.dispatch_id} 的会话记录"))

    def test_自己的派活标记仍只在前30行且按修改时间选取(self):
        text = self.preamble(self.dispatch_id)
        self.write_session(tiers=("priority",), dispatch_line=31, task_text=text)
        self.write_session(tiers=("priority",), age_days=1, task_text=f"引用 {self.dispatch_id}")
        self.write_session(tiers=("default",), dispatch_line=30, age_days=2, task_text=text)
        self.write_session(age_days=8, task_text=text)
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (0, f"派活 {self.dispatch_id} 的会话：模型 {self.model}，速度档标准"))

    def test_没有速度档设置事件时说明(self):
        self.write_session(tiers=())
        self.assertEqual(self.run_cli("--dispatch", self.dispatch_id), (2, f"派活 {self.dispatch_id} 的会话记录里没有速度档信息"))
