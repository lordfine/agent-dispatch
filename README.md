<div align="center">

<img src="docs/assets/封面.svg" alt="agent-dispatch：按任务分工，按结果验收" width="100%">

# agent-dispatch

给 AI 编程 agent 的多模型派活框架：按任务分工，按结果验收。每个项目由 Orca 主 bot 当主会话，Claude Code 和 Codex 是 bot 底下的 agent，个人配置跟着你的用法复盘迭代。

[![Release](https://img.shields.io/github/v/release/lordfine/agent-dispatch)](https://github.com/lordfine/agent-dispatch/releases)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Claude Code](https://img.shields.io/badge/Claude%20Code-agent-blue)
![Codex](https://img.shields.io/badge/Codex-agent-black)
![Agent Skills](https://img.shields.io/badge/Agent%20Skills-渐进加载-green)

[快速开始](#快速开始) · [使用指南](docs/使用指南.md) · [安装与自定义](docs/安装与自定义.md) · [设计决策](docs/设计决策.md) · [实测记录](docs/实测记录.md) · [更新记录](CHANGELOG.md)

</div>

## 这是什么

主会话负责理解目标、拆解、决策和验收。短查询可以直接处理。跨模块摸底、独立审查和可并行任务交给合适的角色，代码实现默认使用 Orca worker，项目可另约分工。各类会话按后台启用状态选择模型，子代理和 worker 明确选模，避免意外继承。

它跑在 [Orca](https://github.com/stablyai/orca) 里：每个项目一个 Orca 主 bot 当主会话，Claude Code 或 Codex 是 bot 底下的 agent，[magpie](https://github.com/yetone/magpie) 负责把请求路由到各家模型。框架本身是一组技能、角色定义和几个小脚本，跑起来不额外花 token；你自己的额度、并发和模型选择放在个人配置里，用一段时间复盘一次，跟着你的用法调。

## 快速开始

准备：装好 Python 3.11 或更新版本，把本仓库下载到本机（`git clone https://github.com/lordfine/agent-dispatch.git`，没有 git 就在 GitHub 页面下载 zip）。

**1. 用户级初始化（一次）**。在仓库根目录：

```text
python 安装.py 初始化 --演练     # 先看要装什么、改什么，什么都不动
python 安装.py 初始化            # 确认一次后照做
```

macOS、Linux 用 `python3`。它会：

- 检查 Orca、magpie、Claude Code 或 Codex（至少一个）、git、gh 装没装。缺的列出官方安装命令，你确认一次就替你装（Windows 用 winget、Scoop 和官方脚本，macOS 用 Homebrew 和官方脚本）；Windows 上的 Orca 是桌面应用，给你下载地址自己装。Linux 只列清单和链接。
- 装 7 个角色（Claude Code 和 Codex 都在就两边都装），在 `~/.dispatch/` 建个人配置的骨架，问你要不要把全局规则片段写进 `~/.claude/CLAUDE.md` 和 Codex 的 `AGENTS.md`。
- 列出 Orca 里已有的 bot，问你要给哪些装派活技能；最后跑一遍体检，告诉你下一步。

改动之前都先备份到 `~/.dispatch/备份/`，已有的配置不覆盖。

**2. 登录和路由**。照初始化最后打印的“下一步”做：登录 Claude Code、Codex、gh；Orca 的命令行没进 PATH 的，在 Orca 设置 → General → Orca CLI 里注册；magpie 的模型来源和路由照 magpie 的文档配。账号和路由安装器不碰。

**3. 在 bot 里走一遍引导**。在 Orca 里打开装了派活技能的 bot（还没有 bot 就先在 Orca 里建一个，再跑 `python 安装.py --bot <名字> --写SOUL`），开一个新聊天，输入 `/dispatch-retro`（Codex 里是 `$dispatch-retro`）。它探测机器和额度，问几个偏好问题，把本机条件、检查配置补全。

**4. 项目级初始化（每个项目一次）**。在这个 bot 的聊天里说“给 <项目> 初始化派活”。它会弹卡片给项目建一个主 bot（你点创建才建）、装技能、看看项目要不要加项目配置（往你仓库写文件前每次先问），再跑一遍体检。

之后在项目主 bot 的聊天里直接描述任务就行。

## 日常怎么用

- 在项目主 bot 的聊天里说明想拿到什么结果。主会话先核实关键前提，优先交付能独立使用和回退的部分。缺少会影响选择的业务信息时向你了解，在已有授权内自己决定继续、换路或暂停投入。进度和结论记在 Orca 事项上。
- 代码实现默认交给 Orca worker，停在改完未提交。主会话按项目约定验收。推送、合并主分支、发版和对外发送需要明确授权。
- 限时交付、跨会话交接和意外停工见[自主收尾](skills/dispatch/参考/自主收尾.md)。可选的[独立检查](skills/dispatch/参考/独立检查.md)默认关闭，安装不会创建自动化。
- 批次结束或交付暂停时，主 bot 用 `dispatch-feedback` 留下证据。输入 `/dispatch-retro` 可按完整目标比较交付时间、未交付原因、用量和返工。配置调整由你确认。
- 每天第一次派活前，主 bot 会跑一遍体检（`~/.orca/bots/<bot 目录>/skills/dispatch/脚本/体检.py`），查工具、技能版本、模型落点和额度。

**两周没碰的项目，想知道现状。** 你说"这个项目我两周没碰了，看看做到哪了"。主会话派 explorer 去读，回来是一份带路径和行号的结论清单，主会话只负责判断哪些是重点。

**从想法做到合并。** `/grill-with-docs` 把需求拷问清楚，`/to-spec` 出规格，`/to-tickets` 拆票。主会话给每张票定风险档和推理档，照规格模板写说明，派 Orca worker 并行做；worker 交付带改动统计和测试证据，停在"改完未提交"。大档票交付前排队跑一次全量，集成前再跑一次；合并和 push 前先问你。

**使用 Codex agent 的同事。** 装好后在项目主 bot 的聊天里说"派 reviewer 审一下这次改动"。主会话先跑 `生效配置.py` 看 reviewer 该用什么模型和档位，按配置派子代理（配置里没写模型的，照手册 `参考/宿主差异.md` 的三条路补上，不让子代理跟着主会话的模型跑）；因为 Codex 没法从工具上限制只读，派之前和交回之后各看一次 `git status --short`，多出改动就停下告诉你。

**复盘一次。** 一批活做完，项目会话说"写反馈"，记下返工了几轮、哪条规则不好用、哪个模型落点不对。过几天你运行 `dispatch-retro`，它读这些反馈和用量，告诉你比如"探索组九成落到了兜底模型，原因是每分钟名额满了，建议把前台并行的子代理从 3 个降到 2 个"，你点头才改。

## 它怎么分工

```mermaid
flowchart TD
    U[你] --> B[Orca 项目主 bot：Claude Code 或 Codex agent<br/>拆解 / 决策 / 验收 / 沟通]

    B -->|只读或短活| A[原生子代理<br/>explorer / researcher / extractor<br/>reviewer / diagnoser / writer / verifier]
    B -->|要改代码、要并行| W[Orca worker<br/>Claude Code 或 Codex]
    W -.->|可选| X[WSL 或远程 Linux 执行机]

    A --> M[各家模型]
    W --> M

    CFG[(个人配置 ~/.dispatch<br/>config.toml / 组合 / 本机条件)] -.->|模型、档位、走哪条路| B
    G[magpie 路由组] -.->|Claude Code 的角色和 worker| M
    F[dispatch-feedback<br/>项目主 bot 写反馈] --> CFG
    CFG --> RT[dispatch-retro<br/>复盘给推荐，你来定]
    RT -->|调个人配置| CFG
    RT -.->|脱敏 issue 草稿，用户同意后发送| GH[本仓库]
```

| 技能 | 做什么 |
|---|---|
| `dispatch` | 日常派活：派给谁、定风险档和推理档、规格怎么写、怎么验收、报错怎么改派。入口只放决策规则，Orca、宿主差异、验收与测试、组合与路由、项目初始化等各一篇参考，用到才读。 |
| `dispatch-retro` | 初始化引导和定期复盘，只能手动运行。框架本身的问题帮你起草成 issue。 |
| `dispatch-feedback` | 一个批次做完时写反馈，按问题、代价、证据、建议、归属五栏，放进个人配置的收件箱。 |

技能装在每个 bot 目录的 `skills/` 下，Claude Code 和 Codex 共用一份；主 bot 的派活规则写在它 `SOUL.md` 的标记之间，升级只换标记里面。

| 角色 | 干什么 | Claude Code 示例落点 | Codex 默认配置 |
|---|---|---|---|
| explorer 探索员 | 摸代码、找定义和调用链、恢复"项目做到哪了" | `group/explore` | Terra · medium |
| researcher 尽调员 | 上网调研、选型对比、核实说法和版本号 | `group/research` | Sol · high |
| extractor 转录抽取员 | 对已有材料逐字转录、抽字段、统计 | `group/extract` | Terra · medium |
| reviewer 审查员 | 审查改动或方案，安全、正确性两轴分开派 | `group/review` | Sol · xhigh |
| diagnoser 诊断员 | 排障只取证，给假设、验证命令、回滚方案 | `group/diagnose` | Sol · high |
| writer 文档员 | 把定好的结论写成文档初稿 | `group/write` | Terra · high |
| verifier 复核员 | 关键决策复核、上线前验收、结论冲突裁决，负责人点名才派 | `group/verify` | Sol · xhigh |

要改代码的活交给 Orca worker。表里的模型都只是示例，按你的额度改；推理档由主 bot 按难度在 medium、high、xhigh 里选。

## 进阶

- **多模型组合**：只用一个模型也能跑。想让不同角色走不同模型，用 magpie 路由组，仓库带两份示例组合（`国产.txt`、`Codex.txt`），切换和核对落点见手册的 `参考/组合与路由.md`。
- **WSL 或远程执行机**：登记进个人配置的 `执行机.toml`，再用 `python <本技能目录>/脚本/同步执行机.py <执行机名>` 预览、加 `--执行` 写入，见 `参考/远程执行机.md`。
- **按项目覆盖配置**：项目根放 `.dispatch.toml` 覆盖个人配置的同名项，`脚本/生效配置.py` 列出每个角色实际用什么、来自哪一份。
- **升级**：`git pull` 后 `python 安装.py --全部bot --演练` 预览，再 `python 安装.py --全部bot --写SOUL`；个人配置原样保留。从 v3 升级、清理旧的全局技能，见 [安装与自定义](docs/安装与自定义.md)。

`<本技能目录>` 指 bot 目录下的 `skills/dispatch`，例如 `~/.orca/bots/<bot 目录>/skills/dispatch`。个人配置在 `~/.dispatch/`（环境变量 `DISPATCH_CONFIG_DIR` 可改）。

## 目录结构

```text
agent-dispatch/
├── 安装.py                  初始化、安装或升级（先备份）
├── SOUL片段.md              项目主 bot 的派活规则
├── CLAUDE.md片段.md         Claude Code 全局规则片段
├── AGENTS.md片段.md         Codex 全局规则片段
├── agents/                  7 个角色的正文（Codex 的 toml 由安装器生成）
├── skills/
│   ├── dispatch/            日常派活：SKILL.md 入口，参考/、模板/、组合/、脚本/
│   ├── dispatch-retro/      初始化引导和复盘
│   └── dispatch-feedback/   写反馈
├── magpie/                  路由组和档位的建法、改法
└── docs/                    使用指南、安装与自定义、设计决策、实测记录、设计/
```

## 文档

- [使用指南](docs/使用指南.md)：装完是什么样、什么话会派给谁、Codex 当主会话时有什么不同、实现类任务怎么派、组合怎么切、执行机怎么用、反馈和复盘。
- [安装与自定义](docs/安装与自定义.md)：初始化和安装器参数、个人配置和 `config.toml` 写法、换模型、改角色和权限、同步到执行机、从旧版本升级。
- [设计决策](docs/设计决策.md)和 [v4 设计](docs/设计/v4-bot主会话.md)：为什么这么分工、为什么以 Orca bot 为主会话、为什么框架和个人配置分开、踩过哪些坑。
- [实测记录](docs/实测记录.md)：模型落点、档位、WSL、Codex 主会话和执行机同步的实测数据。

## 参与

用的过程中发现框架的问题（规则缺失或过时、脚本出错、模板不好用），欢迎提 [issue](https://github.com/lordfine/agent-dispatch/issues/new/choose)。复盘技能会帮你按模板起草，提交前记得去掉密钥、账号、内网地址和个人路径。

## 相关项目

- [mattpocock/skills](https://github.com/mattpocock/skills)：流程技能（拷问、出规格、拆票、实现、审查），手册里写了怎么配合。
- [magpie](https://github.com/yetone/magpie)：本地模型网关，负责路由组和档位。官网 https://usemagpie.ai 。
- [Orca](https://github.com/stablyai/orca)：并行起 worker 会话、管理工作区和远程执行机。官网 https://onOrca.dev 。
- [Agent Skills](https://agentskills.io)：Claude Code 和 Codex 共用的技能格式标准，渐进加载的思路来自这里。
- [lordfine/codex-claude-bridge](https://github.com/lordfine/codex-claude-bridge)：把 Codex 和 Claude Code 接在一起的另一套思路，主控固定在 Codex 上；本项目以 Orca bot 为主会话，两边都可作为其 agent。

## 许可

MIT。
