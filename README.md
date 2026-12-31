# SDLC Tickets (`sdlc-tickets`)

面向 **Antigravity** 与 **Codex** 与 **Claude Code** 的端到端 **SDLC 研发流程插件**：用长期存在的 **Ticket 账本** 替代一次性 session 快照，让需求与修复在多 session、多 Git worktree、并行分支、合入主干与上下文压缩之间保持连续；内置 `Intent → Spec → Plan` 三阶段独立冷上下文评测与人工门禁、6 层测试边界与 UI 视觉闭环、`lite / standard / strict` 三级验证与防降级升级、实时 `PreToolUse` 写边界与 `fix`/返工测试文件锁、Continuous Evals CI 门禁与事故沉淀飞轮、规范化原子提交以及研发可视化看板。

> **设计渊源与工程化定位**：本项目是 Anthropic [The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook) 的**跨运行时工程化落地实践**。我们将该 Playbook 提出的契约化工件流转（`intent.md → spec.md → plan.md`）、`Skills`（制度知识）+ `Hooks`（确定性护栏）双层治理、独立上下文验证、缺陷先行锁测试、UI 视觉闭环与 Continuous Evals CI 等方法论，固化为跨 **Antigravity / Codex / Claude Code** 开箱即用的可执行工作流；并进一步补齐了 Playbook 留白的**跨 Session / 多 Worktree 无冲突 Ticket 事件账本**、**SHA-256 Mandate 防偏离审计**与**按风险分级（`lite / standard / strict`）的验收闭环**。

## 解决什么问题

在 AI 辅助的 `intent → spec → plan → task` 研发流程里，session 会越开越多。如果按 session 记任务状态，很容易出现：

- 每次新开 session 都要人工回忆“这轮对话应该接上之前哪个 plan”；
- 多 session / 多 worktree 并行实施时，单一状态文件互相覆盖，合并时产生冲突；
- 删掉 worktree 或切换分支后，进度和交接上下文容易丢失。

`sdlc-tickets` 把管理单位从 **session** 提升为 **Ticket**（1 条长期工作线 = 1 张 Ticket）：

```text
启动新 Session（Antigravity / Codex Hook 只读注入开放 Ticket 简表）
  └─▶ 修改代码或文档前先做归属路由：
        ├─ 纯问答 / 闲聊 / 问别的项目 ──▶ 保持未绑定，不写任何文件
        ├─ 延续已有工作线             ──▶ attach <ticket-id>（或在父 Ticket 下挂 Follow-up FU-001）
        └─ 开启全新工作线             ──▶ new <ticket-id>
              ├─ feature：Intent ──▶ intent-readiness ──▶ [readiness-eval 独立评审] ──(人工批准)──▶ Spec
              │           Spec   ──▶ spec-readiness   ──▶ [readiness-eval 独立评审] ──(人工批准)──▶ Plan
              │           Plan   ──▶ plan-readiness（含 6 层测试边界 / UI 视觉闭环 / 验证分级）──▶ [readiness-eval] ──(人工批准)──▶ Executing
              │           Executing ──▶ 开 worktree/分支 ──▶ 编码 + 内环单测/UI 截图闭环 + TASK 随代码提交 ──▶ Verifying
              │           Verifying ──▶ 按批准分级 + 防降级自动升级路由：
              │                     ├── tier=lite（低风险单模块，无升级信号）──▶ [lite-verifier 只读实测主路径+邻近2流+轻量审计]
              │                     ├── tier=standard/strict（或自动升级）──▶ [independent-test 外环黑盒+UI验收] ──▶ [implementation-check 只读偏离审计]（strict 另需 Continuous Evals）
              │                     ├── fail-rework（≤2 轮，自动锁测试文件）──▶ 结构化 blocker 回流 Executing 修复 ──▶ 新上下文复审（超 2 轮熔断 Blocked）
              │                     ├── fail-drift ──▶ 停机 Blocked 呈报人工裁决（A: 回 Executing 改代码回正 / B: 回 Spec/Plan 修订重批 Mandate）
              │                     └── pass / pass-with-followups ──(人工验收)──▶ integrate ──▶ Done
              └─ fix：    Executing（Red 新建复现测试→commit 自动锁测试→Green 修复）──▶ lite-verifier / implementation-check ──▶ Done（可选沉淀永久 evals/*.json）
```

## 与《The AI-native SDLC playbook》的工程化映射

[The AI-native SDLC playbook](https://claude.com/resources/articles/the-ai-native-sdlc-playbook) 指出了 AI 编程时代的核心矛盾：**写代码不再是瓶颈，围绕代码的传统串行交接、人工逐行审查与静态门禁才是瓶颈**。`sdlc-tickets` 将其中的关键 Play 从“团队流程规范”转化为确定性的脚本、Hook 与账本机制，并在多会话协同层做了工程增强：

| Playbook 核心理念（Stages 1–6） | `sdlc-tickets` 的工程化落地与增强 |
|---|---|
| **Plan & Design：以版本化 Markdown 工件替代口头/工单传话**（`intent.md → spec.md`，把审查重心前移到意图与规格） | `intent-readiness` / `spec-readiness` 工作坊 + 独立冷上下文 `readiness-eval`（禁止作者自评、校准分数门槛、5-Nit 上限）+ 人工批准后写入 `mandate` 事件并绑定文档 SHA-256。 |
| **Build：Plan Mode 先行与计划同步**（先定 `plan.md` 再编码，实施偏离须同步更新契约） | `plan-readiness` 拆解并行 lane、6 层测试边界与风险分级；验收时 `implementation-check` 逐项核对代码与 `Intent/Spec/Plan`、`DEC-*`，偏离即触发 `fail-drift` 熔断交人工裁决。 |
| **Build：Skills 承载制度知识 + Hooks 充当确定性护栏**（Advisory 引导 + Deterministic 硬拦截） | 11 个标准化 `SKILL.md` 与 `rules/AGENTS.md` 统一跨端行为；默认挂载 `PreToolUse`（`pretool_guard.py`）与 `check_implementation.py`，确定性拦截越界写入、受保护路径修改与角色越权。 |
| **Build：并行 Worktree 会话与独立 Subagents**（Playbook 中并行会话彼此隔离，仅靠人脑串联） | 内置 4 个最小权限隔离角色（`readiness-evaluator` / `lite-verifier` / `independent-tester` / `implementation-checker`）；新增**追加式 `ticket-events/*.json` 账本 + 主 worktree 共享交接层**，彻底解决多 worktree 合并冲突与压缩丢线。 |
| **Test：内环自检、UI 视觉闭环、Bug 复现锁测试与独立上下文验收** | Builder 内环单测 + UI 2–3 轮截图对比闭环；`fix` 强制先提交失败复现测试（Red）并由 `test-lock` / Hook 锁死测试文件防止改弱断言（Green & 返工）；外环按 `lite / standard / strict` 分级路由独立验收与防降级自动升级。 |
| **Test & Maintain：Continuous Evals in CI 与事故回流闭环**（配置变更回归门禁，线上故障沉淀为永久 Eval） | `continuous-evals`（`run_evals.py` + `agent-evals.yml`）在 `AGENTS.md` / `CLAUDE.md` / `skills/` / `hooks/` 变更时自动跑回归门禁；支持 `--scaffold-from-ticket` 将 `fix` / 事故单一键转化为永久 `evals/*.json`。 |

## 插件包含内容

| 组件 | 作用 |
|---|---|
| `plugin.json` | Antigravity 插件清单（`sdlc-tickets`）。 |
| `hooks.json` | Antigravity `SessionStart` Hook：根据 stdin 中的 `cwd` / `workspacePaths` 定位目标仓库并注入当前绑定 Ticket 或开放 Ticket 简表；非 Git 目录静默跳过。 |
| `.claude-plugin/plugin.json` | Claude Code 插件清单（`skills/` 自动发现；含 `displayName`、关键词等元数据）。 |
| `.claude-plugin/marketplace.json` | Claude Code 市场清单，支持 `/plugin marketplace add unirain/sdlc-tickets` 与 `/plugin install sdlc-tickets@unirain`。 |
| `hooks/hooks.json` | Claude Code 的 `SessionStart`、`PreCompact` 与默认 `PreToolUse`（`pretool_guard.py` 写边界/测试锁护栏）Hook，通过 `${CLAUDE_PLUGIN_ROOT}` 定位脚本；非 Git 目录静默跳过。 |
| `rules/AGENTS.md` | 通用 SDLC 路由、阶段门禁、测试锁、分级验证与持续 Eval 约束规则（Antigravity 启用插件即生效；Claude Code 由 `SessionStart` Hook 注入同一份文本）。 |
| `agents/` | 4 个插件级独立上下文角色定义：`readiness-evaluator`（只读文档评审）、`lite-verifier`（低风险单次只读实测与轻量审计）、`independent-tester`（仅写测试目录的外环测试）、`implementation-checker`（纯只读实现与设计偏离审计）。 |
| `skills/manage-tickets/` | Ticket 账本 CLI（`scripts/tickets.py`，零第三方依赖、纯 Python 标准库）、`verify` 验证门禁、`test-lock` 审计锁、worktree 清理前检查 `doctor`、以及自包含 HTML 研发看板（`assets/board.html`）。 |
| `skills/intent-readiness/` | 意图访谈、结构化校验、独立冷上下文评测与人工批准门禁（产出 `intent.md`）。 |
| `skills/spec-readiness/` | 技术规格工作坊、一致性校验、独立冷上下文评测与人工批准门禁（产出 `spec.md`）。 |
| `skills/plan-readiness/` | 依赖拆解、并行 lane、6 层测试边界 + UI 视觉闭环 + 三级验证分级规划、独立冷上下文评测与人工批准门禁（产出 `plan.md` 与 `plans/tasks/*.md`）。 |
| `skills/readiness-eval/` | 独立冷上下文阶段评审 skill（支持 `context: fork` 与只读子 Agent）：禁止作者自评，绑定文档 SHA-256，与 `3=Sufficient` 对齐的 `75/80` 校准门槛与分数等级展示、目标文档语言自适应、Round 2 增量复核、5-Nit 上限，显式声明未检查项，本地落盘报告。 |
| `skills/lite-verifier/` | 面向常规 `fix`、`followup` 与单模块低风险 `tier=lite` 需求的快速纯只读验证 skill（Antigravity / Codex / Claude Code 三端一等可用）：执行 `check_implementation.py` 防降级检测、实测改动主路径 + 2 个邻近流、跑受影响单测与轻量审计，默认跳过重型 `independent-test`（仅高风险触发自动升级）。 |
| `skills/independent-test/` | 外环独立黑盒测试 skill（仅用于 `tier=standard/strict` 或自动升级/显式指定，干净上下文、仅允许写测试目录、严禁改生产代码）：审计 Builder 单测并独立编写/执行 Functional / Integration / Smoke / E2E / Regression 与 UI 视觉验收（`fix` 升级场景限定窄作用域）。 |
| `skills/implementation-check/` | 纯只读实现与设计偏离审计 skill（含确定性前置/边界/UI/分级自动升级脚本 `scripts/check_implementation.py` 与默认挂载的 `PreToolUse` 写边界+测试锁拦截脚本 `scripts/pretool_guard.py`）：校验 Mandate SHA-256、write-set/受保护面、防删弱测试、只读工作树指纹、全量 Spec/Plan ID 与 `DEC-*` 设计思路一致性，记录结构化 `tickets.py verify`（支持自动返工闭环、2 轮熔断与偏离升级）。 |
| `skills/continuous-evals/` | Continuous Evals 持续评测与 CI 门禁 skill（含零依赖沙箱隔离运行器 `scripts/run_evals.py`、业务模板 `assets/` 及 `--scaffold-from-ticket` 事故转永久 Eval 脚手架），针对 `CLAUDE.md`/`AGENTS.md`/`skills/`/`hooks/` 与模型变更做持续回归门禁。 |
| `skills/commit-code-changes/` | 原子化本地 Git 提交，将新产生的 Ticket 事件文件与对应代码/文档放在同一个 commit。 |
| `skills/board/` | 看板入口 skill：`/sdlc-tickets:board` 一条命令生成并打开看板，也说明实时 `serve` 与发布方式。 |
| `evals/` & `.github/workflows/` | 插件自身的确定性回归 Eval 套件与双路 CI（`ci.yml` 零成本确定性测试与 Eval；`agent-evals.yml` 配置路径触发与每日定时回归门禁）。 |
| `codex/hooks.json.template` | Codex `SessionStart`、`PreCompact` 与默认 `PreToolUse` 护栏 Hook 模板（`install.sh --no-guard` 可跳过护栏）。 |
| `scripts/install.sh` | 一键安装、本地注册表管理与批量升级脚本，支持 `--codex` / `--agy`、`--project` / `--global`、`--discover`、`--list-installs`、`--upgrade-all` 与安装指纹写入。 |

## 存储架构与 Worktree 连续性保证

业务仓库内的数据按**「Git 不可变账本 / 机器内部运行态 / 单 Ticket 本地人类过程产物」**清晰拆分，互不污染、不丢不乱：

1. **提交到 Git 的账本层** — `docs/plans/<ticket-id>/`
   - `ticket.md`：静态头信息（ID、类型、标题、父 Ticket、目标），创建后基本不改。
   - `ticket-events/<时间戳>-<随机hex>.json`：**一条不可变事件一个文件**（`created`、`phase`、`mandate`、`branch`、`task`、`followup`、`integrated`、`handoff`、`decision`、`verification`、`test_lock`）。
   - 当前 Ticket 状态由脚本实时汇总**所有 worktree 工作区（含未提交事件）与所有本地分支树（`git ls-tree`）**中的事件文件并按文件名去重折叠得出。
   - **合并不冲突**：同一张 Ticket 在多个 worktree 并行推进时只新增不同事件文件；事件随代码一起合入主干（自动识别 `main` / `master`）。
2. **纯机器内部运行态（不提交）** — `<主 worktree>/.codex/tickets/`
   - 通过 `git rev-parse --path-format=absolute --git-common-dir` 解析到主 worktree，所有 worktree 共享同一份 `sessions/`、`assignments/`、`checkpoints/`、`.lock` 与 `board/`，清理临时 worktree 不会丢失会话绑定与交接记录。
3. **单个 Ticket 的本地过程产物（不提交）** — `<主 worktree>/docs/plans/<ticket-id>/local/`
   - 同样通过 `git rev-parse --path-format=absolute --git-common-dir` 强制解析到**主 worktree 根目录**（绝不写入临时 worktree，避免删除 worktree 丢报告或并行 worktree 互不可见），统一收拢单张 Ticket 的全部人类可读过程产物：
     ```text
     <main-worktree>/docs/plans/<ticket-id>/local/
     ├── reviews/        # intent/spec/plan readiness-eval、independent-test、implementation-check、lite-verifier 报告
     ├── screenshots/    # UI 验收截图
     ├── evals/          # 本地评测 JSON/产物
     ├── backups/        # 发布前备份快照等
     └── diagrams/       # 可选 /archify 作图源 candidate.json、交互式 HTML 与 finalize 回执（静态内嵌图导出至 docs/plans/<ticket-id>/diagrams/）
     ```
   - **目标仓库 `.gitignore` 配置**：建议在业务仓库 `.gitignore` 中同时忽略上述两类本地目录（`tickets.py doctor` 在缺少 `docs/plans/*/local/` 忽略规则时会给出非阻断提醒，且即使暂未配置也不会误触发陈旧验证或未规划文件告警）：
     ```gitignore
     .codex/tickets/
     docs/plans/*/local/
     ```

## 安装方式

`scripts/install.sh` 使用 `--codex` / `--agy` 指定安装目标（可同时传），使用 `--project <path>` 或 `--global` 指定作用范围：

```bash
git clone https://github.com/unirain/sdlc-tickets.git
```

### 1. Codex（`--codex`）

Codex 自动从 `.agents/skills/`（项目级）或 `~/.agents/skills/`（全局）发现 skill，并从 `.codex/hooks.json` / `~/.codex/hooks.json` 加载生命周期 Hook：

```bash
# 安装到指定项目（推荐）：11 个 skill 写入 <repo>/.agents/skills/，并合并 <repo>/.codex/hooks.json（含默认 PreToolUse 护栏）
./sdlc-tickets/scripts/install.sh --codex --project /path/to/your-repo

# 全局安装：11 个 skill 写入 ~/.agents/skills/，并合并 ~/.codex/hooks.json（保留已有其他 skill 与 Hook）
./sdlc-tickets/scripts/install.sh --codex --global

# 如仅需安装 skill、不写入 hooks.json，可附加 --no-hooks；如仅跳过 PreToolUse 护栏，可附加 --no-guard
./sdlc-tickets/scripts/install.sh --codex --project /path/to/your-repo --no-hooks
./sdlc-tickets/scripts/install.sh --codex --project /path/to/your-repo --no-guard
```

- 更新 `.codex/hooks.json` 时会**安全合并**，保留其他工具已有的 Hook 配置，重复安装幂等更新；首次在 Codex 打开仓库时运行一次 `/hooks` 信任即可。

### 2. Antigravity（`--agy`）

Antigravity 自动发现并启用工作区 `.agents/plugins/` 或全局 `~/.gemini/config/plugins/` 下的插件包（含 11 个 skill、4 个独立角色定义、规则和 `SessionStart` Hook）：

```bash
# 安装到指定项目：<repo>/.agents/plugins/sdlc-tickets/
./sdlc-tickets/scripts/install.sh --agy --project /path/to/your-repo

# 全局安装：~/.gemini/config/plugins/sdlc-tickets/
./sdlc-tickets/scripts/install.sh --agy --global
```

#### 同时安装到 Codex 与 Antigravity

两个目标参数可以组合使用：

```bash
# 项目级双端安装：插件写入 .agents/plugins/sdlc-tickets/，.agents/skills/* 创建相对软链接避免重复文件，并合并 .codex/hooks.json
./sdlc-tickets/scripts/install.sh --agy --codex --project /path/to/your-repo

# 全局双端安装：分别安装到 ~/.gemini/config/plugins/sdlc-tickets/ 与 ~/.agents/skills/（并合并 ~/.codex/hooks.json）
./sdlc-tickets/scripts/install.sh --agy --codex --global
```

#### 多仓库批量升级与自动更新提醒

每次通过 `scripts/install.sh` 安装时，会自动完成两件事：
1. 在目标安装目录的 `manage-tickets/.sdlc-tickets-install.json` 写入来源仓库路径、安装 commit 与升级命令；
2. 将该目标仓库及安装参数登记到本机 `~/.config/sdlc-tickets/installs.json`（可用 `SDLC_TICKETS_REGISTRY` 覆盖，或传 `--no-register` 跳过）。

当本机 `sdlc-tickets` 源码仓库产生新提交后：
- **被动自动提醒**：在任意已安装仓库打开新会话时，`SessionStart` Hook（Antigravity / Codex / Claude Code）会在 `<10ms` 内完成纯本地比对（无网络请求），落后时直接提示落后提交数与一键升级命令；`tickets.py doctor` 与 `tickets.py check-update` 也会同步报告（设 `SDLC_TICKETS_SKIP_UPDATE_CHECK=1` 可静默）。
- **主动一键批量升级**：

```bash
# 首次纳管历史已安装的本地仓库（自动识别 --agy / --codex / --no-hooks / --no-guard，跳过临时 worktree）
./sdlc-tickets/scripts/install.sh --discover ~/workspace

# 查看所有已登记仓库的版本与落后提交数
./sdlc-tickets/scripts/install.sh --list-installs

# 预览并一键升级所有落后仓库（保留各自原有参数；--prune 可清理已删除目录）
./sdlc-tickets/scripts/install.sh --upgrade-all --dry-run
./sdlc-tickets/scripts/install.sh --upgrade-all --prune

# 移除不再同步的仓库登记（不删仓库内文件）
./sdlc-tickets/scripts/install.sh --unregister /path/to/your-repo
```

### 3. Claude Code

仓库根目录已包含 Claude Code 原生清单（`.claude-plugin/`、`agents/` 与 `hooks/hooks.json`），安装后自动注册 11 个 skill、4 个独立只读/测试子 Agent 与 3 个 Hook（`SessionStart`、`PreCompact`、`PreToolUse`）。注意 `install.sh --agy` / `--codex` 不会注册 Claude Code 插件——Claude Code 只从市场、`--plugin-dir`（如 `claude --plugin-dir .agents/plugins/sdlc-tickets`）或 `~/.claude/skills` 加载。

#### 安装

```bash
# 一步安装（自动添加市场，需 Claude Code 2.1.275+）
/plugin install sdlc-tickets --marketplace unirain/sdlc-tickets

# 或分两步安装
/plugin marketplace add unirain/sdlc-tickets
/plugin install sdlc-tickets@unirain

# 或临时加载本地副本（开发调试，不写入设置）
claude --plugin-dir /path/to/sdlc-tickets
```

安装后可用 `claude plugin list` 确认已启用，`claude plugin details sdlc-tickets` 查看注册了哪些 skill 与 Hook。

团队协作：把下面两项加入项目 `.claude/settings.json` 并提交；每位成员克隆后执行一次 `claude plugin install sdlc-tickets@unirain --scope project`。

```json
{
  "extraKnownMarketplaces": {
    "unirain": {
      "source": {
        "source": "github",
        "repo": "unirain/sdlc-tickets"
      }
    }
  },
  "enabledPlugins": {
    "sdlc-tickets@unirain": true
  }
}
```

#### 在会话中如何使用

1. **会话开始即自动接管。** `SessionStart`（`startup` / `resume` / `clear` / `compact` / `fork`）会注入：当前 worktree 与分支、本 session 的 id、可直接复制的路由命令、开放 Ticket 简表（已绑定时改为该 Ticket 的状态、任务与最近交接），以及插件规则（路由、阶段门禁、提交约束）。非 Git 目录静默跳过；纯问答保持未绑定，不写任何文件。
2. **先路由，再改代码。** 按注入的提示让 Claude `attach` 已有 Ticket 或 `new` 一条新的；注入的命令已带本 session id，可直接复制：

```bash
# 形如（路径随插件安装位置而定，`--plugin-dir` 模式下指向本地仓库）
python3 ~/.claude/plugins/cache/unirain/sdlc-tickets/0.1.0/skills/manage-tickets/scripts/tickets.py attach checkin-flow --session <session-id>
```

3. **按阶段门禁与独立验收推进。** `feature` Ticket 依次走 `intent-readiness` → `spec-readiness` → `plan-readiness`（每阶段人工批准前必须先经过干净上下文的 `readiness-eval`，禁止作者自评），实施完成后进入 `Verifying` 按 `verification_tier` 路由：`tier=lite`（常规 `fix` / 单模块低风险变更）走快速纯只读 `lite-verifier`（跳过 `independent-test`）；`tier=standard/strict`（或自动升级）走 `independent-test`（仅写测试目录的外环黑盒测试）→ `implementation-check`（纯只读防偏离审计，可复用同 commit 新鲜通过的测试证据）。11 个 skill 均可显式调用（Claude Code 中带插件前缀）：

| Skill | 调用 | 用途 |
|---|---|---|
| `manage-tickets` | `/sdlc-tickets:manage-tickets` | 建单、绑定、交接、里程碑、验证记录、看板 |
| `intent-readiness` | `/sdlc-tickets:intent-readiness` | 意图访谈、独立评测与人工批准（产出 `intent.md`） |
| `spec-readiness` | `/sdlc-tickets:spec-readiness` | 技术规格工作坊、独立评测与人工批准（产出 `spec.md`） |
| `plan-readiness` | `/sdlc-tickets:plan-readiness` | 依赖拆解、并行 lane、6 层测试边界与独立评测（产出 `plan.md`） |
| `readiness-eval` | `/sdlc-tickets:readiness-eval` | 独立冷上下文评审 `intent/spec/plan`（目标语言一致、含最终分数与等级） |
| `lite-verifier` | `/sdlc-tickets:lite-verifier` | 小 bug (`fix`) 与 `tier=lite` 快速纯只读验证（默认跳过 `independent-test`） |
| `independent-test` | `/sdlc-tickets:independent-test` | `standard/strict` 外环独立黑盒测试与 UI 视觉验收（仅写测试目录，不改生产代码） |
| `implementation-check` | `/sdlc-tickets:implementation-check` | 纯只读代码实证、分级防降级与 Intent/Spec/Plan 设计偏离审计 |
| `continuous-evals` | `/sdlc-tickets:continuous-evals` | Agent 配置/规则/Hook 持续评测门禁与事故转永久 Eval 脚手架 |
| `commit-code-changes` | `/sdlc-tickets:commit-code-changes` | 原子提交，Ticket 事件随代码同一 commit |
| `board` | `/sdlc-tickets:board` | 生成看板并直接打开 |

4. **压缩前后不丢线。** `PreCompact` 在压缩前把绑定与交接写入 `.codex/tickets/checkpoints/`，且在 Claude Code 下不输出任何内容，避免被当作压缩摘要的指令；压缩后 `SessionStart`（`source: compact`）立即恢复该 Ticket 的上下文。
5. **提交与合入。** 用 `commit-code-changes` 提交，`docs/plans/<id>/ticket-events/*.json` 与对应代码放在同一个 commit，永远不要提交 `.codex/tickets/` 与 `docs/plans/*/local/`；合回主干后执行 `integrate`。
6. **看板。** 输入 `/sdlc-tickets:board` 即可生成并直接打开看板（等价于说“打开 ticket 看板”）；也可用注入内容里的脚本路径手动执行：

```bash
$TICKETS board --open    # 生成静态 HTML 并直接打开
$TICKETS board           # 只生成，输出 output 路径
$TICKETS serve --port 8765  # 实时看板 http://127.0.0.1:8765/
```

> 排查：没有看到注入内容时，确认 `claude plugin list` 中插件为 enabled、当前目录在 Git 仓库内，并用 `/hooks` 查看 Hook 是否已加载。

## 常用命令

所有命令仅依赖系统 `python3`（无需安装额外依赖），可在目标仓库任意 worktree 下直接运行：

```bash
# 按安装方式设置脚本路径（或直接使用 SessionStart Hook 输出的路径）：
# Codex 项目安装：
TICKETS="python3 .agents/skills/manage-tickets/scripts/tickets.py"
# Codex 全局安装：
# TICKETS="python3 ~/.agents/skills/manage-tickets/scripts/tickets.py"
# Antigravity 项目安装：
# TICKETS="python3 .agents/plugins/sdlc-tickets/skills/manage-tickets/scripts/tickets.py"
# Antigravity 全局安装：
# TICKETS="python3 ~/.gemini/config/plugins/sdlc-tickets/skills/manage-tickets/scripts/tickets.py"
# Claude Code：使用 SessionStart 注入内容里的插件缓存绝对路径即可

# 查看 Ticket
$TICKETS list                     # 查看所有开放中的 Ticket
$TICKETS list --all               # 查看全部（含 Done / Cancelled）
$TICKETS show <ticket-id>       # 查看详情、Mandate、任务清单与最近交接

# 建单、绑定与交接
$TICKETS new <slug> --title "..." --goal "..." --attach --session <sid>
$TICKETS new <slug> --kind fix --parent <parent-id> --title "..."
$TICKETS attach <ticket-id> --session <sid> --first-request "..."
$TICKETS handoff --session <sid> --summary "..." --set-next-step "..." --milestone

# 里程碑、独立验证与 Worktree 生命周期
$TICKETS phase <id> Spec|Plan|Executing|Verifying|Done
$TICKETS mandate <id> --doc docs/plans/<id>/intent.md --doc docs/plans/<id>/spec.md --doc docs/plans/<id>/plan.md --task TASK-001 --task TASK-002 [--tier lite|standard|strict]
$TICKETS test-lock <id> --lock [--repro-test tests/test_bug.py]   # fix Red 提交后显式全锁测试
$TICKETS test-lock <id> --unlock --reason "人工授权更新预期断言"   # 审计留痕解锁
$TICKETS branch <id> --task TASK-001 --purpose "..."
$TICKETS task <id> TASK-001 --status Done --commit <sha>
$TICKETS path                     # 输出机器运行态目录 <main-worktree>/.codex/tickets
$TICKETS path <id> [--reviews|--screenshots|--evals|--backups|--diagrams|--json]  # 输出该 Ticket 在主 worktree 下的 local/ 目录
$TICKETS verify <id> --stage check --tier lite|standard|strict --verdict pass|pass-with-followups|fail-rework|fail-drift --scope full --evaluator-mode isolated-subagent --report docs/plans/<id>/local/reviews/<id>-check-<sha8>.md [--eval-case evals/<id>.json] [--blocker "..."] [--drift-item "..."] [--affected-task TASK-001] [--sync-phase] --note "..."
$TICKETS followup <id> --open "修复边界问题"
$TICKETS integrate <id> --branch <feat-branch>
$TICKETS doctor --before-cleanup /path/to/worktree
$TICKETS check-update             # 检查当前安装副本是否落后于本机 sdlc-tickets 源码仓库

# 确定性实现前检与角色写边界校验（由 lite-verifier / implementation-check / independent-test 调用）
SKILLS_ROOT=".agents/skills"  # 或 .agents/plugins/sdlc-tickets/skills
python3 "$SKILLS_ROOT/implementation-check/scripts/check_implementation.py" <id>
python3 "$SKILLS_ROOT/implementation-check/scripts/check_implementation.py" <id> --enforce-role independent-tester --since <pre-test-sha>
python3 "$SKILLS_ROOT/implementation-check/scripts/check_implementation.py" <id> --enforce-role implementation-checker --expect-fingerprint <fp>
python3 "$SKILLS_ROOT/implementation-check/scripts/check_implementation.py" <id> --enforce-role lite-verifier --expect-fingerprint <fp>

# Continuous Evals 校验、运行门禁与事故转 Eval 脚手架
python3 "$SKILLS_ROOT/continuous-evals/scripts/run_evals.py" evals/ --validate-only --rubrics-glob 'skills/*/evals/cases.json'
python3 "$SKILLS_ROOT/continuous-evals/scripts/run_evals.py" evals/ --mode deterministic --min-pass-rate 1.0 --verbose
python3 "$SKILLS_ROOT/continuous-evals/scripts/run_evals.py" --scaffold-from-ticket <fix-ticket-id> --out evals/

# 默认随 Claude Code / Codex Hook 挂载的 PreToolUse 写边界与测试锁护栏（自动识别子 Agent 角色与 fix/rework 测试锁）
python3 "$SKILLS_ROOT/implementation-check/scripts/pretool_guard.py" --role builder|independent-tester|implementation-checker|readiness-evaluator|lite-verifier

# 研发看板
$TICKETS board                    # 生成自包含静态 HTML（默认 .codex/tickets/board/index.html）
$TICKETS board --open             # 生成后直接在浏览器/查看器中打开
$TICKETS serve --port 8765        # 启动本地实时看板 http://127.0.0.1:8765/
```

## 研发可视化看板

一条命令即可打开：`/sdlc-tickets:board`（也可在任意 skill 里执行 `board --open`）。

内置看板（`board` / `serve`）采用从上到下四行可折叠泳道布局：**计划中（Intent / Spec / Plan）**、**进行中（Executing / Verifying）**、**已完成（Done）**、**暂停 · 阻塞（Paused / Blocked）**：

- 支持行内阶段筛选、关键词搜索、按类型（`feature` / `fix`）、进行中分支和风险提示筛选；
- **已完成**泳道针对大量历史 Ticket 做了可扩展设计：支持近 30 天 / 近 90 天 / 全部时间筛选、卡片分页展开（默认 12 张，点击“再显示”增量加载）、按月分组的紧凑列表视图，以及“含已取消”开关；
- 点击任意卡片或列表行可打开右侧详情抽屉，查看 Mandate 文档 SHA-256 指纹、TASK 进度、独立验证记录与过期提醒、分支合入状态、最近本地交接记录与完整事件时间线。

## 本地测试

```bash
pytest tests/ -q
```

离线单测覆盖：事件折叠、跨 worktree 未合入进度可见性、多 lane 无冲突合并、`verify` 验证记录与代码变更过期检测、`feature` 强门禁 / `fix` 软提示 `Done` 校验、`evaluate_intent/spec/plan.py` SHA-256 与测试边界校验、`check_implementation.py` 防篡改/越界/删弱测试/ID 清单、`doctor` 清理前保护、`master` 默认分支识别、Antigravity / Codex / Claude Code Hook 协议、看板渲染与打开、以及 `install.sh` 端到端安装。
