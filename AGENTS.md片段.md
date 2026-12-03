# 全局 AGENTS.md 片段：多模型派活（Codex 版）

把下面这段追加到你的 `~/.codex/AGENTS.md`（设了 `CODEX_HOME` 的，是 `$CODEX_HOME/AGENTS.md`）。初始化引导（`$dispatch-retro`）会给你看这段并问要不要加，也可以自己贴。v4 起主会话是 Orca bot，主 bot 的规矩在 `SOUL片段.md`，由安装器写进 bot 的 `SOUL.md`；这一段只管所有 Codex 会话（主 bot、worker、子代理）都该守的几条。用 Claude Code 的看 `CLAUDE.md片段.md`。

```markdown
## 多模型派活

- 主脑负责拆解、决策、验收和沟通；探索、调研、审查、诊断、抽取、成文和实现按任务派出，优先派具名角色：`explorer` 探索 / `researcher` 尽调 / `extractor` 转录抽取 / `reviewer` 审查 / `diagnoser` 诊断 / `writer` 文档 / `verifier` 复核（贵，我点名才派）。
- 派子代理时 `agent_type` 写角色名，`model` 和 `reasoning_effort` 照 dispatch 技能里 `脚本/生效配置.py` 列出的值传；脚本没列出模型的，照 dispatch 技能 `参考/宿主差异.md` 的三条路补上再派，不能不传；不派不带角色的通用子代理。子代理和 worker 永远不继承主会话的模型，主会话跑在最强的模型上时也一样。
- 最强的那一档模型只在我点名时用：子代理、worker、定时任务、后台唤醒的轮次，我没点名就一律不用，点名了也只用于我点名的那件事；开工或派之前先看一眼落点，没被点名却落在它上面，先停下告诉我。主会话自己用什么模型由我定。
- 只读角色没有工具隔离：派之前和交回之后各看一次 `git status --short`，多出改动就停下告诉我。
- 实现交给 Orca worker；按风险和难度选择推理档位。
- 派活、验收和宿主差异见 `dispatch` 技能（装在 bot 目录的 `skills/` 下）；个人配置在 `~/.dispatch/`。
- 批次结束用 `$dispatch-feedback` 写反馈，复盘和调整个人配置用 `$dispatch-retro`。

## git

- 不直接提交到 main/master；push、合并进主分支等我同意。Orca worker 停在“改完未提交”。
```
