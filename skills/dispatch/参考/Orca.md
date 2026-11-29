# Orca worker

需要：底座层（Orca）。远程执行机上的写法另见 `远程执行机.md`。

先跑一次 `orca skills get orchestration` 读版本匹配的指南；这里只记录官方指南没有写到的 Orca 坑。当前版本 1.4.258（2026-11-16 核对）；下面标了版本号的条目是在那个版本上实测的，升级后先看官方指南有没有改。

## 启动

```text
# 常规实现
orca orchestration worker-start --spec-file <任务说明.md> --task-title "<标题>" --worktree current --agent claude --model group/impl --effort <档位> --keep-open
# 复杂实现，独立 worktree（仅 git 仓库）
orca orchestration worker-start --spec-file <说明.md> --task-title "<标题>" --worktree new-child --name <短名> --agent claude --model group/impl-strong --effort <档位> --keep-open
```

- 由 `worker-start` 建 worker 的工作区；受监督的 worker 不要先自己 `worktree create`。改同一批文件的 worker 各用独立工作区。`--keep-open` 表示保留可见终端，用户可以查看和插话。远程 worker 只用 Dispatch ID 称呼。
- `--agent codex` 只在需要 Codex 自己的工具链或做对比时使用：`--model` 写裸模型名，从在用组合 impl 组成员里取，去掉 `codex/` 前缀和 `:档位` 后缀（Orca 1.4.250 实测）。速度档不归派活命令管，是 Orca 启动会话时自己配的，派之前先看体检的“Codex 速度档”一项（见下面“Codex 的速度档”）。直接写 `codex/模型名` 的写法作废，模型名只出现在组合文件里。Codex worker 不读 `~/.claude`，附加规则要抄进说明；它只认 `~/.codex/AGENTS.md`（暂不改）。Codex 原生 worker 遇到上游卡顿、请求被取消后不会自己重试，会一直挂着（1.4.251 实测）；超过 10 分钟没动静就 `worker-stop` 后重派。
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

## 等待和追加

启动 worker 后结束本轮，等 Orca 唤醒；唤醒消息让你跑 `check` 时才跑。追加指令或修正用 `orca orchestration send --to dispatch:<id> --subject ... --body ...`。

worker 被上游 429 等报错打断后会停在提示符，Orca 不通知：向用户报“还在做”之前，先用 `orca terminal read` 看一眼终端尾部（远程加 `--environment`），看到 API 报错就 `send` 一条“继续”，worker 会先跑 check 再接着干（实战项目批14 实测）。

卡片进度用：
```text
orca worktree set --worktree <选择器> --comment "<进度>" --workspace-status in-progress|in-review|completed --json
```
需要用户拍板时用：
```text
orca orchestration gate-create --task <task_id> --question "<问题>" --options '<JSON 数组>'
```

## 让用户看得到、确认后再关

收到 `worker_done` 后先按手册第 6 节验收，验收通过后再关终端：`orca orchestration worker-release --dispatch <dispatch_id>`。验收不通过就别关，用 `send` 发回修正意见。批量释放时回执里的 retained（`ownership_transferred`、`identity_unproven`、`no_owned_resource`）可以忽略，只要 `worker-list` 里没有还在跑的 worker 就行（实战项目批13 实测，1.4.251）。

`--task-title` 写成用户一眼能认出的中文标题，启动后告诉用户在哪个工作区、标题是什么；汇报时写清已关闭的 worker 和标题。关掉的会话记录还在，可以用 `orca search "<标题关键词>" --scope all --sort newest` 找回。

## 派活历史（给派活记录和复盘用）

`orca orchestration task-list --json` 列任务；`orca orchestration dispatch-show --task <task_id> --json` 给出派出时间、完成时间、状态，以及 `follow_up_of_dispatch_id`（这次是哪次派活的返工或续派，用它串起同一张票的返工链）。`worker-show --dispatch <id> --full --json` 里有 model、effort 字段，旧记录可能为空，空的话用 magpie 用量按时间对。远程执行机上的派活加 `--environment <远程服务器名>`。
