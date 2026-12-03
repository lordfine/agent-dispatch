# 全局 CLAUDE.md 片段：多模型派活

把下面这段追加到你的 `~/.claude/CLAUDE.md`。初始化引导（`/dispatch-retro`）会给你看这段并问要不要加，也可以自己贴。v4 起主会话是 Orca bot，主 bot 的规矩在 `SOUL片段.md`，由安装器写进 bot 的 `SOUL.md`；这一段只管所有 Claude Code 会话（主 bot、worker、子代理）都该守的几条：用具名角色、不用跟着主模型跑的内置子代理、git 边界。用 Codex 的看 `AGENTS.md片段.md`。

```markdown
## 多模型派活

- 主脑负责拆解、决策、验收和沟通；探索、调研、审查、诊断、抽取、成文和实现按任务派出，优先使用具名角色：`explorer` 探索 / `researcher` 尽调 / `extractor` 转录抽取 / `reviewer` 审查 / `diagnoser` 诊断 / `writer` 文档 / `verifier` 复核（贵，我点名才派）。调用具名 agent 不传 `model`，除非 `dispatch` 手册里的生效配置给该角色指定了别名。
- 子代理和 worker 永远不继承主会话的模型：不用内置 Explore、Plan 子代理（会跟着主会话的模型跑）；子代理只用带明确模型的角色，`general-purpose` 确实要用时显式传 `model`，选在我的组合里不会落到最强那一档的档位（`"sonnet"` 或 `"fable"`），主会话跑在最强的模型上时也一样。
- 最强的那一档模型只在我点名时用：子代理、worker、定时任务、后台唤醒的轮次，我没点名就一律不用，点名了也只用于我点名的那件事；开工或派之前先看一眼落点，没被点名却落在它上面，先停下告诉我。主会话自己用什么模型由我定。
- 实现交给 Orca worker；按风险和难度选择流程与推理档位。
- 派活、验收和其他技能的角色映射见 `dispatch` skill（装在 bot 目录的 `skills/` 下）；本机条件、在用组合和预算见个人配置 `~/.dispatch/本机条件.md`。
- 批次结束用 `dispatch-feedback` 写反馈，复盘和调整个人配置用 `dispatch-retro`。
- 切组合、改 magpie 路由先跟我说清楚，等我同意。

## git

- `/implement`、`implement-spec` 这类流程可以在功能分支上本地 commit；不直接提交到 main/master；push、合并进主分支等我同意。Orca worker 停在“改完未提交”。
```
