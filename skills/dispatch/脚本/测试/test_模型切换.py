import json
import tempfile
import unittest
from pathlib import Path

from 模型切换 import 检查


class 模型切换测试(unittest.TestCase):
    def test_只比较同线程相邻用户请求(self):
        线程 = '00000000-0000-4000-8000-000000000001'
        根 = self.enterContext(tempfile.TemporaryDirectory())
        目录 = Path(根) / 'sessions/2026/01/01'
        目录.mkdir(parents=True)
        文件 = 目录 / f'rollout-2026-01-01T00-00-00-{线程}.jsonl'

        def 事件(类型: str, **字段: object) -> None:
            with 文件.open('a', encoding='utf-8') as 流:
                _ = 流.write(json.dumps({'type': 类型, 'payload': 字段}) + '\n')

        def 请求(编号: str, 型号: str, 提示: str = '继续', 档位: str = 'high') -> None:
            事件('event_msg', type='task_started', turn_id=编号)
            事件('turn_context', turn_id=编号, model=型号, effort=档位)
            事件('event_msg', type='item_completed', turn_id=编号, thread_id=线程,
               item={'type': 'UserMessage', 'content': [{'type': 'text', 'text': 提示}]})

        家 = Path(根)
        请求('1', 'model-a')
        self.assertEqual(检查(家, 线程), 'model-a high')
        请求('1b', 'model-a')
        self.assertEqual(检查(家, 线程), '')
        请求('2', 'model-b', '──── From: ORCA:ITEMS')
        self.assertEqual(检查(家, 线程), '')
        事件('compacted', model='旧型号')
        请求('3', 'model-b', '[Your SOUL.md was updated]\n[Orca: your live work]\n继续')
        self.assertEqual(检查(家, 线程), 'model-b high')
        self.assertEqual(检查(家, '*'), '')
        请求('4', 'model-b', 档位='xhigh')
        self.assertEqual(检查(家, 线程), 'model-b xhigh')
        请求('4b', 'model-b', 档位='xhigh')
        self.assertEqual(检查(家, 线程), '')
        请求('5', 'model-a')
        self.assertEqual(检查(家, 线程), 'model-a high')
        事件('event_msg', type='task_complete', turn_id='5')
        self.assertEqual(检查(家, 线程), '')
        请求('6', '')
        请求('7', 'model-b')
        self.assertEqual(检查(家, 线程), '')
        请求('8', 'model-b', 档位='')
        self.assertEqual(检查(家, 线程), '')
        请求('9', 'model-a', 档位='')
        self.assertEqual(检查(家, 线程), 'model-a')
        事件('compacted', summary='x' * (8 * 1024 * 1024))
        请求('10', 'model-a')
        self.assertEqual(检查(家, 线程), '')
