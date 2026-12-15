"""只读当前 Codex 线程，首轮或请求模型、推理档位改变时输出本轮选择。"""
import json
import os
import re
from pathlib import Path
from typing import cast


def 对象(值: object) -> dict[str, object]:
    return cast(dict[str, object], 值) if isinstance(值, dict) else {}


def 用户发言(项: dict[str, object]) -> bool:
    内容 = 项.get('content')
    if not isinstance(内容, list) or not 内容:
        return False
    文本 = 对象(cast(list[object], 内容)[0]).get('text')
    if not isinstance(文本, str):
        return False
    # Orca 有时把后台邮件也记成 UserMessage。保留用户消息前的常规状态提示。
    文本 = 文本.strip()
    while 文本.startswith(('[Your SOUL.md', '[Your MEMORY.md', '[Orca: your ', '[Orca: if you asked')):
        文本 = 文本.partition(']\n')[2].lstrip()
    return bool(文本) and not 文本.startswith(('──── From:', '[Orca:', '<subagent_notification>'))


def 检查(家: Path, 线程: str) -> str:
    if not re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}', 线程):
        return ''
    try:
        文件, = (家 / 'sessions').glob(f'????/??/??/rollout-*-{线程}.jsonl')
        with 文件.open('rb') as 流:
            起点 = max(0, 流.seek(0, 2) - 8 * 1024 * 1024)
            _ = 流.seek(起点)
            if 起点:
                _ = 流.readline()
            # 截断后的第一条可见请求不能当成新会话首轮。
            首轮 = 起点 == 0
            轮次 = 当前 = 档位 = 上次 = 上档 = 提醒 = ''
            已处理 = False
            for 行 in 流:
                记录 = 对象(cast(object, json.loads(行)))
                数据 = 对象(记录.get('payload'))
                编号 = 数据.get('turn_id')
                if 记录.get('type') == 'turn_context':
                    if 编号 == 轮次:
                        型号 = 数据.get('model')
                        当前 = 型号 if isinstance(型号, str) and re.fullmatch(r'[\w./:+-]{1,120}', 型号) else ''
                        推理 = 数据.get('effort')
                        档位 = 推理.lower() if isinstance(推理, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,24}', 推理) else ''
                    continue
                if 记录.get('type') != 'event_msg':
                    continue
                事件 = 数据.get('type')
                if 事件 == 'task_started':
                    轮次 = 编号 if isinstance(编号, str) else ''
                    当前 = 档位 = 提醒 = ''
                    已处理 = False
                elif 事件 in ('task_complete', 'turn_aborted') and 编号 == 轮次:
                    提醒 = 轮次 = ''
                elif 事件 == 'item_completed' and 编号 == 轮次 and 轮次 and not 已处理:
                    项 = 对象(数据.get('item'))
                    if 项.get('type') != 'UserMessage' or 数据.get('thread_id') != 线程:
                        continue
                    已处理 = True
                    if 用户发言(项):
                        调档 = bool(上档 and 档位 and 档位 != 上档)
                        if 当前 and (首轮 or (上次 and (当前 != 上次 or 调档))):
                            提醒 = f'{当前} {档位}'.rstrip()
                        首轮 = False
                        上次, 上档 = 当前, 档位
            return 提醒
    except (OSError, ValueError, RecursionError):
        return ''


if __name__ == '__main__':
    根 = Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex')
    if 新型号 := 检查(根, os.environ.get('CODEX_THREAD_ID', '')):
        print(新型号)
