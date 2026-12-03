# Orca worker

远程执行机上的写法另见 `远程执行机.md`。

怎么起 worker、怎么等、怎么读输出、怎么释放，以 Orca 自带的规则（bot 的 AGENTS.md / CLAUDE.md 里 Orca 写的那部分）和 `orca skills get orchestration` 为准，这里不重复；这篇只记派活策略和官方指南没写到的坑。当前核对到 Orca 1.4.282（2026-11-29）；标了版本号的条目是在那个版本上实测的，升级后先看官方指南有没有改。

## 启动

```text
orca orchestration worker-start --item <事项号> --spec-file <任务说明.md> --task-title "<标题>" --worktree new-child --name <短名> --agent claude --model group/impl --effort <档位>
```

- 每个 worker 都带 `--item`，挂在它实际在做的那个事项上；上层事项用评论引用下层事项，不重复挂（worker 挂在上层事项以后，回下层事项续派会被拒）。
- 由 `worker-start` 建 worker 的工作区，不要先自己 `worktree create`；改同一批文件的 worker 各用独立工作区。要基于功能分支开工，加 `--base-branch <分支>`；bot 的家是文件夹工作区，`new-child` 要带 `--repo id:<repoId>`（`orca repo list` 查）。
- 不默认加 `--keep-open`：worker 交回后由 Orca 自己收尾；用户要盯着看或插话时才加。
- 同一个路由组一分钟内最多起 3 个 worker，多的往后排。
- `--agent codex` 只在需要 Codex 自己的工具链或做对比时使用：`--model` 写裸模型名，从在用组合 impl 组成员里取，去掉 `codex/` 前缀和 `:档位` 后缀（Orca 1.4.250 实测）。速度档不归派活命令管，派之前先看下面“Codex 的速度档”。Codex worker 不读 `~/.claude`，附加规则要抄进说明。Codex 原生 worker 遇到上游卡顿、请求被取消后不会自己重试，会一直挂着（1.4.251 实测）；超过 10 分钟没动静，用 `orca orchestration worker-read` 看一眼，确实卡住就 `worker-stop` 后重派。
- 非 Git 文件夹可以登记：`orca repo add --path <绝对路径> --kind folder --json`。
- 远程执行机上的工作区，`worktree list`、`worktree rm` 也要带 `--environment <远程服务器名>`，不带只看到本机的，会误以为已经删掉或不存在。复用已有工作区（`--worktree <精确选择器>`）时不能再带 `--name`。

## Codex 的速度档

- 派活命令里没有速度档这个参数。Codex 类型的 worker 带的速度档，是 Orca 启动会话时自己配的，分三层（Orca 1.4.281，2026-11-29 读它自带的代码；第 2 层换了模型、速度档跟着丢掉的那一种情况实测过）：
  1. 打底的是 Orca 设置里给 Codex 记住的默认模型，和这个模型名下的选项。它来自负责人在 Orca 的普通对话里选模型、选速度；在机器人的对话里选的只记到那个机器人头上，不改这份默认值。
  2. 再叠上 Orca 设置里 Agents → Codex 的“新对话默认模型”。它写的模型和记住的不一样时，记住的那份选项整个丢掉；一样或没写时，它的选项盖在上面。
  3. 最后套命令里的 `--model`、`--effort`：模型和档位换得掉，速度档换不掉。前两层叠出来的选项里带着速度档，worker 就带着它跑，命令里写什么模型都一样。

  不带 `--model` 时，模型也取叠出来的那个，可能是个已经停用的来源。
- 续接旧会话（`resumeFrom`）时 Orca 不叠第 2 层，只用记住的那份。这一条只读了代码，没实测。
- 这份默认值随时可能变，派活的人收不到提示。2026-11-28 到 29 出过一次：记住的默认值带着极速，一个项目的 33 个 Codex worker 发了约 2,850 条极速请求，烧掉了大半个 7 天额度窗口。事后负责人在 Orca 设置里 Agents → Codex 的“新对话默认模型”换了一个模型，18:01 实测新派的 worker 是标准速度。
- 规矩：
  1. 派 `--agent codex` 的 worker 之前，跑一次体检（`python <本技能目录>/脚本/体检.py`），看“Codex 速度档”一项。它只读 Orca 状态库的副本和 Codex 自己的配置，不调用模型。查到加速或读不到配置时，先别派。请负责人按提示核实并把相关速度档改回标准。仅更换“新对话默认模型”仍会保留记住的加速档，体检会继续报告。不要替用户选速度档。只想查这一项：`python <本技能目录>/脚本/Codex速度档.py`。
  2. 用户本人点名要加速时才派，并在汇报里写明这次按加速价扣额度。
  3. 派完以后核对实际用的速度档：`python <本技能目录>/脚本/Codex速度档.py --dispatch <dispatch_id>`，它按派活编号找到会话记录，读实际生效的值。用户没有点过加速、查出来却不是标准的，`worker-stop` 并告诉用户。退出码为 `2` 表示读不到或读不懂会话记录，须人工再确认一次速度档，确认后才能按标准处理。
  4. `worker-show` 的启动参数里只有模型和档位，没有速度档，不能拿它当“没带速度档”的证据。
  5. 按加速档跑过的 Codex worker 不要续活（不要给旧的派活编号发新任务），重新派。

## 返工和续派

- 同一事项，原 worker 手上的基线、决定和证据仍适用：用 `orca orchestration send --to dispatch:<id> --item <事项号> --subject ... --body ...` 发回原 worker，只说这次要补什么。
- 换了基线或范围，旧结论已经不适用，或每轮都要重新分辨哪些记录有效：新开 worker，用 `--retry-of <原 dispatch>` 挂回同一事项，带上当前基线、已有定位、已定取舍、上轮摘要和 diff。会话时长、总 token 或缓存读取量本身都不是换人的理由。
- 返工链靠 Orca 的派活关系（`--retry-of`、对同一 dispatch 的 follow-up）串，标题里不用编号。要汇总一个事项的执行者、返工链、实际模型和 token，跑 `python <本技能目录>/脚本/事项取证.py <事项号>`。

## 要用户拍板

放到对应事项的“需要你”上（`orca bot item set <n> --status needs-you --ask ... --option ... --recommended ...`），一次问完、每个给推荐；不用 gate，也不在 bot 之间来回传。

## Orca 现在缺的，怎么绕

| 缺口 | 影响 | 绕法 |
|---|---|---|
| 远端派活不能同时挂事项（`--item` 和 `--on` 不能一起用，1.4.282） | 远端 worker 不在事项上，状态和唤醒对不上 | 先启动，再 `orca bot item link <n> dispatch:<id>` 挂上 |
| 没有“名额空出来”“外部测试跑完”这类事件 | 主 bot 只能设提醒来回查 | 把等待放进 worker 的活里，跑完再回报；本机长任务可以在脚本末尾调 `orca automations run <id>` 触发一条自动化；实在要主 bot 等，设一次性提醒 |
| 没有按项目暂停 | 项目暂停以后，自动化照样唤醒主 bot | 暂停时把这个项目的自动化逐个停掉并记在事项上，恢复时再打开 |
| worker 信息里看不到实际速度档 | 速度档出错发现不了 | 用 `脚本/Codex速度档.py --dispatch <id>` 核对 |

## 派活历史（复盘用）

`orca orchestration task-list --json` 列任务；`orca orchestration dispatch-show --task <task_id> --json` 给出派出时间、完成时间、状态，以及 `follow_up_of_dispatch_id`。`worker-show --dispatch <id> --full --json` 里有 model、effort 字段，旧记录可能为空，空的话用 magpie 用量按时间对。远程执行机上的派活加 `--environment <远程服务器名>`。按事项看用 `脚本/事项取证.py`。
