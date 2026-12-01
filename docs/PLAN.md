# 家庭 Ultra 额度面板 — 方案

> 2026-12-01 定稿，同日第二版（对照问题清单和 GitHub 调研后修订）。车主：我。六人通过 Google 家庭组共用 Google AI Ultra（20x），主要用 Antigravity。
> 面板示意：[dashboard-mockup.html](dashboard-mockup.html)

## 目标

让车主和家人看到：全车额度还剩多少，以及每个人各用掉了多少，做到用量公平可见。

## 基础来源（第二版调整）

- **统计端**：不再修补 [LiuMengxuan04/Gemini-family-token-tracker](https://github.com/LiuMengxuan04/Gemini-family-token-tracker)（Windows 上 `import fcntl` 直接报错，仓库也没有许可证），改为参照 [rhymesofrivia/antigravity-token-usage-tracker](https://github.com/rhymesofrivia/antigravity-token-usage-tracker)（MIT、纯标准库、三平台）的做法重写：
  - 扫描 `~/.gemini/{antigravity,antigravity-cli,antigravity-ide}/brain/*/.system_generated/logs/transcript.jsonl`（为空时用 `transcript_full.jsonl`），按文件偏移增量读取。
  - 这样桌面版、CLI、IDE 三个入口和子代理的对话都能算进去，不依赖 hook 传来的单个 transcript 路径。
  - hook 只负责在每轮结束时拉起后台同步，本身不做任何耗时操作。
- **官方额度**：首选官方 CLI 命令 `agy --print /usage --output-format json`（不读 OAuth 凭据、不调用内部接口、不消耗模型额度）。
  - 备用：如果车主电脑上有 [Drkarmic/antigravity-harness](https://github.com/Drkarmic/antigravity-harness)，可以配置为调用 `python -m harness.usage --json`（它调用内部接口 `v1internal:retrieveUserQuotaSummary`，有服务条款风险，只作为后备）。
  - 只在车主一台设备上读取，每次间隔至少 10 分钟。
- 其余调研过的项目（yuhuan-dev/antigravity-usage-monitor 等）都是单人工具，只借鉴思路，不作为依赖。

## 前提：共享额度池（已查证）

- 社区反馈一致：家庭组共用 Antigravity 的 5h 和每周额度；Gemini 和 Claude/GPT 两组各自独立、各自重置。Google 官方没有文档说明，只在 Google One 帮助里确认了 **AI credits** 在家庭内共享。
- **Gemini App、NotebookLM 是每人独立的额度**，不占这个共享池。
- 因此官方百分比里"插件统计不到"的部分，主要来自：没装插件的设备、插件掉线期间的用量、以及其他可能共用这个池子的入口。面板用 **"未归属"** 一行单独显示这部分，不摊到家人头上。
- 未确认的说法：通过家庭共享加入的成员，顶级模型的周基础额度可能是 0%，只能消耗共享的 AI credits。暂不处理；如果属实，这部分用量不会让官方百分比上涨，校准会自动忽略额度已用满的区间。

## 模型组

- **第一版固定两组**：Claude/GPT 一组，Gemini 一组，每组都有 weekly 和 5h 两个额度桶。
- 分组规则写在表格的"设置"里（按模型名用正则匹配），改规则不需要更新家人的插件。
- 以后车主用单个模型跑几次对话，看哪些组的百分比一起下降，一起降的就是同一组，再据此调整规则。

## 功能清单

### 每台电脑上的插件
1. **跨平台**：文件锁 Windows 用 `msvcrt`、Mac 用 `fcntl`；安装时找到真实的 Python 解释器（排除微软商店的占位程序），把它的绝对路径写进 `hooks.json`，hook 不再依赖 `python3` 这个命令名。
2. **按模型统计**：本地 SQLite 记录每一步的模型、输入、输出、缓存读取 Token，并按 10 分钟分桶汇总。
3. **后台同步**：每轮结束后，把"有变化的 10 分钟分桶"POST 到 Apps Script。服务器按"设备 + 分桶 + 模型"覆盖写入，重复发送不会重复计数，断网后补发也能落到正确的时间段。
4. **任何装了 `agy` 的设备都帮全家读官方额度**：两组的 weekly 和 5h 已用百分比、重置时间，随同步一起上报。家庭组共用一个额度池，谁读都一样，所以不依赖车主电脑开着。
   - 表格在每次回复里告诉设备"下一次读数什么时候需要"（默认上一次读数 + 10 分钟），各设备据此错开，不会六台一起读。
   - 没装 `agy` 的设备读失败后按 10、20、40 分钟……最长 6 小时退避，不会反复白跑。
   - 安装时可用 `-NoQuota` 关掉本机读取。
5. **安装只需一个邀请码**（含成员名、接口地址、密钥）；密钥存进 Windows 凭据管理器 / macOS 钥匙串。

### Google 表格 + Apps Script
6. **接收接口**：Apps Script 部署成网页应用。每位成员一个独立密钥；脚本只保存密钥的 SHA-256 哈希（存在脚本属性里，表格里看不到），校验通过后只能写这个成员自己的数据。默认所有成员都能上报官方额度；车主可在"设置"里改成"仅车主"。5 分钟内的重复读数只存一条。写入时用 `LockService` 加锁，每台设备的数据各占一行，互不覆盖。
7. **自动校准**：把所有成员上报的官方读数按时间串起来，取间隔至少 9 分钟的相邻读数之间的区间，用"这段时间全家各模型的加权 Token"去拟合"官方百分比的上涨"（非负最小二乘）。
   - 排除：跨越重置的区间、额度已用满的区间、最近 1 小时内的区间（等家人的数据同步上来）。
   - 拟合不到的残差就是"未归属"，**不强行让六个人加起来等于官方总数**。
   - 样本不够时按原始 Token 估算，面板标"校准中"；样本够了自动切换，标"已校准"。
8. **周期**：按官方返回的周重置时间自动换周期，旧周期的结果存进"历史周期"表。车主可以在"设置"里手动指定周期起点。
9. **通知车主**：有人超过公平份额、某个组的全车用量超过 80%、或者某台设备超过 24 小时没同步时，发邮件给车主（Apps Script 的 `MailApp`）；也可以在"设置"里填一个 Webhook 地址（Bark、Server 酱等）。每种通知在一个周期内只发一次。

### 权限
- 表格只给家人**查看**权限，只有车主能编辑。"只有车主能改周期、改设置"由 Google 表格自身的权限保证。

### 表格结构
| 工作表 | 内容 |
|---|---|
| 面板 | 给全家看的视图（见下） |
| 设置 | 通知开关、Webhook、分组规则、周期设置、成员名单（密钥只显示后 4 位） |
| 设备 | 每台设备一行：成员、设备名、系统、插件版本、最近同步时间 |
| 明细 | 每台设备每个 10 分钟分桶每个模型一行 |
| 官方读数 | 各设备上报的每次官方百分比，记录是谁上报的 |
| 校准记录 | 每组拟合出的模型权重、样本数、状态 |
| 历史周期 | 每个周期结束时每人的最终占用 |

## 面板设计（v2，沿用）

- **顶部**：Claude/GPT 和 Gemini 两组的全车周已用百分比、重置时间、5h 已用百分比（官方数据）、官方读数的时间；旁边显示校准状态。
- **每人一行**：显示"用了全车周额度 ≈X%"，两组分开。计算方式：该成员本周期的加权 Token × 拟合权重；如果全家拟合值之和超过官方值，就按比例缩小到官方值。
- **"未归属"一行**：官方值减去全家拟合值（不为负）。
- **条形图**：`SPARKLINE`；超过公平份额（100% ÷ 成员数）时变黄。
- **最近同步**：超过 24 小时标红，用来区分"他用得少"和"他的插件掉线了"。
- 数值前面加 "≈"，表示是估算值。
- 副标题显示最新官方读数来自谁。
- **读数冲突提醒**：同一周期内，如果后一个成员读到的值比前一个成员低 3 个点以上，说明两人看到的可能不是同一个额度池，面板标红提示。

## 两个平台版本：Windows 版和 Mac 版

同一套代码，用 `platform` 层区分系统差异。

| 项目 | Windows 版 | Mac 版 |
|---|---|---|
| Python 解释器 | 安装时依次尝试 `py -3`、`python`，排除 WindowsApps 下的占位程序 | `python3` |
| hooks.json | 安装脚本写入解释器的绝对路径 | 同左 |
| 文件锁 | `msvcrt.locking` | `fcntl.flock` |
| 插件目录 | `%USERPROFILE%\.gemini\config\plugins\family-ultra-tracker` | `~/.gemini/config/plugins/family-ultra-tracker` |
| 数据目录 | `%USERPROFILE%\.gemini\antigravity\plugin_data\family-ultra-tracker` | `~/.gemini/antigravity/plugin_data/family-ultra-tracker` |
| 密钥保存位置 | Windows 凭据管理器 | macOS 钥匙串（`security` 命令） |
| 读官方额度（装了 agy 的设备都会读） | `agy --print /usage --output-format json` | 同左（不再需要读钥匙串里的 Antigravity 凭据） |
| 后台同步进程 | `DETACHED_PROCESS` + `CREATE_NO_WINDOW`，不弹黑窗 | `start_new_session=True` |
| 安装脚本 | 一行命令 / `安装.cmd` → `install.ps1` | 一行命令 / `install.sh` |

## 安装流程

- **车主一键部署**（`tools/owner_setup.py`，Windows 双击 `车主一键部署.cmd`）：用 Google 官方的 clasp（npx 自动下载）登录 → `create-script --type sheets` 新建表格和绑定脚本 → 推送代码（含 Bundle.gs）→ `create-deployment` 部署网页应用 → 把 `/exec` 地址写进生成的 `Config.gs` 再推送一次（解决 `ScriptApp.getService().getUrl()` 拿到旧地址的问题）→ 车主在浏览器授权一次 → 用一次性设置码 POST 给网页应用登记车主、建表、装定时器，返回车主自己的邀请码 → 本机装插件 → 再推送一次删掉设置码的哈希。
  - 设置码：脚本本地随机生成，线上只放 SHA-256；只在表格里还没有车主时有效。
  - 车主只需在浏览器里点三次：登录、打开 Apps Script API 开关（首次）、授权脚本。
  - `--update`：重新打包、推送、更新同一个部署，地址不变；`--script-id/--deployment-id` 可以接管手动建的表格。
  - 打开新表格时 `onOpen` 自动建好各工作表；添加成员时自动装定时刷新。不再需要“初始化表格”“安装定时刷新”两个菜单步骤。
- **车主手动部署**（备用）：粘贴 Apps Script 并部署 → 设置表填接口地址 → “添加成员” → 表格只共享“查看”权限给家人。
- **车主**“添加成员”时，表格直接生成一段安装消息：一行安装命令（Windows / Mac 各一行）+ 邀请码。邀请码 = base64url(JSON{成员名, 接口地址, 密钥, 是否车主})，以 `FUT1.` 开头，只显示一次。
- **家人**：打开终端粘贴那一行。网页应用的 `doGet(?a=win|sh)` 返回引导脚本，插件和安装脚本以 zip 内嵌其中（`apps-script/Bundle.gs`，由 `tools/build_bundle.py` 生成）；引导脚本解包后运行 `install.ps1` / `install.sh`。邀请码通过环境变量传入，不出现在网址里。
- 没有 Python 时自动装：Windows 用 winget（当前用户范围，尽量不弹管理员确认），macOS 触发“命令行开发者工具”安装并等待。
- 备用：安装包里双击 `安装.cmd`（内部用 `-ExecutionPolicy Bypass` 绕过脚本限制）或运行 `install.sh`，粘贴邀请码。
- 升级：车主重新生成 Bundle.gs 并发布新版本，家人重跑同一行命令。
- 装完运行 `doctor` 自检：解释器、配置、密钥、接口连通、找到的 transcript 目录，并提示本机能不能读官方额度（找不到 `agy` 不算失败）。

## 实现顺序

1 平台层和本地统计 → 2 同步协议 → 3 Apps Script 接收端和面板 → 4 官方额度 → 5 自动校准 → 6 周期和通知 → 7 安装脚本 → 在车主电脑实测 → 找一台 Mac 实测。

## 暂不做
- 5h 窗口的个人排名（以后可加一列，或在 5h 已用超过 70% 时提醒）。
- 按用量分摊费用的列。
- 统计 AI credits 的消耗。
