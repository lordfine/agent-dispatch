# 全局 AGENTS.md 片段（Codex）

初始化时按需将下段加入 `<CODEX_HOME>/AGENTS.md`，默认在 `~/.codex/`。主 bot 的项目约定写在 SOUL 管理段外。Claude Code 见 `CLAUDE.md片段.md`。

```markdown
## 多模型派活

- 主会话负责决策和验收。已知位置的核对可直接做，需要独立取证或并行时按 `dispatch` 派具名角色。实现遵循项目约定，默认用 Orca worker。复核员仅在我指定时使用。
- 各类会话按后台启用状态选模。新任务简述分工后直接做，不改变默认值。按 `dispatch` 核对本次请求，新会话首轮、换模型或调推理档位时各报一次模型和已知档位。子代理和 worker 明确选模，不继承主会话。
- `spawn_agent` 明确传 `agent_type`，显式指定 `model`，按 `脚本/生效配置.py` 和 `参考/宿主差异.md` 处理 `reasoning_effort`。配置缺模型先按该文补齐，不派无角色的通用子代理。只读角色缺少工具隔离时，派前和交回后核对 `git status --short`，出现意外改动先停相关步骤并报告。
- 个人配置见 `~/.dispatch/`。批次结束用 `$dispatch-feedback`，复盘和初始化用 `$dispatch-retro`。

## git

- 不直接提交到 main/master。推送、合并进主分支等我同意。Orca worker 默认停在改完未提交，明确授权的 PR 交付按约定执行。
```
