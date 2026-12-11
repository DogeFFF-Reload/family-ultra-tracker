# Family Ultra Tracker / 家庭 Ultra 额度面板

六个人通过 Google 家庭组共用一份 Google AI Ultra 时，用来看清楚两件事：**全车的 Antigravity 额度还剩多少**，以及**每个人各用掉了多少**。

- 每台电脑装一个 Antigravity 插件：统计本机各模型的 Token 用量，每轮对话结束后在后台同步，不额外消耗模型额度。
- 装了官方 CLI `agy` 的电脑还会顺便读一次全车的官方额度（家庭组共用一个池，谁读都一样），所以不依赖车主电脑开着。
- 车主的 Google 表格（Apps Script）负责接收数据、协调谁来读官方额度、自动校准各模型的权重，并画出面板。
- 设计和取舍见 [docs/PLAN.md](docs/PLAN.md)，面板示意图见 [docs/dashboard-mockup.html](docs/dashboard-mockup.html)。
- **每个家庭用自己的表格和接口**：车主在自己的 Google 账号里部署一份，数据只在你家的表格里，和别的家庭、和本仓库作者都互不相通。
- 遇到问题或有建议，请到 [GitHub Issues](https://github.com/DogeFFF-Reload/family-ultra-tracker/issues) 提（**不要贴安装消息或邀请码**，它们等于密钥）。

## 日常使用（装好之后）

**车主**

- 打开表格的“面板”页：两组（Claude/GPT、Gemini）的全车周已用 %、重置时间、5h 已用 %，以及每个人大约用了全车额度的多少。“未归属”是没装插件的设备、插件掉线期间的用量。
- 不用盯着看：有人超过公平份额（100% ÷ 人数）、某组全车已用超过 80%、或者有人的插件超过 24 小时没同步，会发邮件（或 Webhook）通知你，每个周期每件事只通知一次。
- 菜单 **家庭额度面板**：
  - **添加成员**：给新人生成安装消息，私聊发过去；
  - **重置成员密钥**：有人换电脑、弄丢或泄露了安装消息，旧的立即失效；
  - **删除成员**：退出家庭组的人，已上传的历史数据保留；
  - **立即刷新面板**：平时每 30 分钟自动刷新。
- 已经部署好、还没发安装消息？直接从下面“一、车主”的“添加家人”那一步接着做。
- 代码有更新：`python tools/owner_setup.py --update`，接口地址不变，家人重跑一次原来的安装命令就升级了。

**家人**

- 按车主私聊发来的消息，在终端粘贴那一行安装命令（Windows：右键“开始”→“终端”；Mac：“终端”App），回车。自检有 ✗ 就把那几行截图发给车主。
- 装好后重新打开 Antigravity 聊一句。之后插件在后台自动同步，不用管它，**不额外消耗模型额度**。
- **不用打开表格也能看全家**：
  - 在 Antigravity 里说“全家用了多少”“谁用得最多”，会列出全车已用 % 和每个人的占比；“看下我这周用了多少”只看本机；“额度插件正常吗”做自检。
  - 用 **Antigravity CLI** 的话，底部状态栏会一直显示一行（叠在自带状态栏下面）：`Ultra 全车 Claude 63% · Gemini 17% ｜ 我 Claude 10% · Gemini 0% ｜ 份额 17%`。装插件时自动加上；你已经有自己的状态栏就不会覆盖。不想要：安装时加 `-NoStatusline`（Mac：`--no-statusline`），或在 CLI 里输入 `/statusline delete`。
  - **其他额度只给链接**：[Gemini / Deep Research](https://gemini.google.com)、[NotebookLM](https://notebooklm.google.com)、[Colab](https://colab.research.google.com)、[AI credits / 套餐](https://one.google.com) 每人一份、不在全家共享池里，也没有公开接口可读，所以面板底部和“全家用了多少”的最后只放这几个链接，各自去网页看。
  - 这些数字来自车主的表格（每次同步顺便取回，最多每 10 分钟刷新），和表格面板一致。Antigravity 自带的 `/usage` 页面是 Google 的官方数据，插件没法往里加内容。
- 电脑上装了官方 CLI `agy` 的话，会顺便帮全家读官方额度；没装也不影响统计用量。
- 安装消息里的邀请码等于你的密钥，不要转发或发到群里。

## 目录

```text
plugin/            Antigravity 插件（安装时复制到 ~/.gemini/config/plugins/family-ultra-tracker）
  scripts/fut.py   命令行入口：hook-stop / sync / install / uninstall / doctor / status / quota
  scripts/fut_lib/ 平台层、对话记录扫描、官方额度读取、同步
  templates/       hooks.json 和 SKILL.md 在安装时按本机 Python 路径生成
apps-script/       粘贴到 Google 表格的 Apps Script（Code.gs、Logic.gs、Bundle.gs、appsscript.json）
installer/         一行安装命令下载到的引导脚本（bootstrap.ps1 / bootstrap.sh）
tools/             owner_setup.py：车主一键部署 / 更新；build_bundle.py：把插件和安装脚本打包进 apps-script/Bundle.gs
车主一键部署.cmd   Windows 车主双击入口（调用 tools/owner_setup.py）
安装.cmd           Windows 备用安装方式：双击后粘贴邀请码
install.ps1        Windows 安装脚本（自动装 Python）
install.sh         macOS / Linux 安装脚本（macOS 自动装命令行开发者工具）
tests/             Python 测试 + Apps Script 逻辑和整体流程的 Node 测试
```

## 一、车主：一条命令部署（一次）

需要：Python 3.8+ 和 [Node.js](https://nodejs.org)（用来运行 Google 官方的 Apps Script 命令行工具 clasp，会自动下载，不用单独装）。

下载本仓库（右上角 **Code → Download ZIP** 解压，或 `git clone`），然后：

- **Windows**：双击 `车主一键部署.cmd`
- **macOS / Linux**：`python3 tools/owner_setup.py`

脚本会一步步带你做完，中间只需要在浏览器里点三次：

1. **登录 Google**：浏览器打开 clasp 的登录页，用车主账号登录。授权页上**点“全选”（或把每一项都勾上）再继续**。少勾一项，后面推送代码会失败；脚本登录后会检查，没勾全会提示你重新登录。
2. **打开 Apps Script API 开关**（只有第一次）：脚本会打开 [script.google.com/home/usersettings](https://script.google.com/home/usersettings)，把开关切到“开”，回终端按回车。
3. **授权表格脚本**：浏览器打开接口地址，点“查看权限”→ 选车主账号 →（如果提示“Google 尚未验证此应用”）“高级”→“转至……”→“允许”。这是你自己的脚本，只在你自己的账号里运行。

脚本自动完成的事：

- 新建表格“家庭 Ultra 额度面板”，上传全部脚本（含安装包），部署成网页应用（以车主身份运行、任何人可访问），并把接口地址写进脚本，以后生成的安装消息都用这个地址；
- 初始化各个工作表、安装每 30 分钟的定时刷新、把你登记为车主；
- 在这台电脑上装好插件（等同于家人的一行安装命令）。

最后它会打印表格链接。之后：

- **添加家人**：打开表格 → 菜单 **家庭额度面板 → 添加成员**，弹出的安装消息点“复制全部”，**私聊**发给对方。只显示这一次，丢了用 **重置成员密钥**。
- **共享表格**：右上角 **共享**，家人只给 **查看者** 权限。
- 可选：在“设置”表里填 Webhook 地址（Bark、Server 酱等）、关掉邮件通知，或把 **官方读数来源** 改成“仅车主”。

**更新**：拉取新版本后运行 `python tools/owner_setup.py --update`（Windows：`车主一键部署.cmd --update`）。会重新打包、上传并更新原来的部署，**接口地址不变**；家人重跑一次原来那条安装命令就升级了。

**手动建过表格的**：在 Apps Script 的“项目设置”里复制 **脚本 ID**，再把现在的部署编号（地址里 `/macros/s/` 和 `/exec` 之间那段）一起给它，之后就能用 `--update` 了：

```powershell
python tools/owner_setup.py --update --script-id <脚本 ID> --deployment-id <AKfy... 部署编号>
```

<details>
<summary>不想用命令行：手动部署</summary>

1. 新建 Google 表格 → **扩展程序 → Apps Script**，在“项目设置”里勾选“在编辑器中显示 appsscript.json 清单文件”。
2. 把 `apps-script/` 里的 `Code.gs`、`Logic.gs`、`Bundle.gs`、`appsscript.json` 粘贴进去（后两个 .gs 新建同名脚本文件），保存。
3. **部署 → 新建部署 → 网页应用**，“执行身份：我”，“谁可以访问：任何人”。把得到的 `.../exec` 地址填到表格“设置”表的 **接口地址** 一行。
4. 刷新表格，菜单 **家庭额度面板 → 添加成员**（第一次会要求授权），先给自己生成，然后给家人。
5. 改了代码后：`python tools/build_bundle.py` 重新打包，粘贴新的 `Bundle.gs`，**部署 → 管理部署 → 编辑 → 版本：新版本**（地址不变）。

</details>

> 密钥在脚本里只保存 SHA-256 哈希，表格里只显示后 4 位。邀请码 = 成员名 + 接口地址 + 密钥，等同于密钥，不要发到群里。有人泄露了，用菜单 **重置成员密钥**。
> 一键部署用到的一次性设置码只在部署过程中有效：登记完车主后脚本会再上传一次，把它从线上代码里删掉。

## 二、每个家人：安装插件

**推荐：一行命令。** 按车主发来的消息操作：

- **Windows**：右键“开始”按钮 → “终端”（或“Windows PowerShell”），粘贴消息里 Windows 那一行，回车。
- **Mac**：打开“终端”App，粘贴消息里 Mac 那一行，回车。

命令的样子（邀请码在命令里，**不在网址里**）：

```text
$env:FUT_INVITE='FUT1.…'; irm 'https://script.google.com/macros/s/…/exec?a=win' | iex
curl -fsSL 'https://script.google.com/macros/s/…/exec?a=sh' | FUT_INVITE='FUT1.…' bash
```

**备用：安装包。** 一行命令用不了（公司电脑拦截、杀毒软件报警、家人不放心）时，把整个文件夹拷过去：Windows 双击 `安装.cmd`，Mac 在终端运行 `./install.sh`，然后粘贴邀请码。

安装脚本会自动：

- 找 Python 3.8+；没有的话，Windows 用 winget 只为当前用户安装 Python 3.12，macOS 弹出“命令行开发者工具”的安装窗口（自带 Python），装好后自动继续；
- 把插件复制到 `~/.gemini/config/plugins/family-ultra-tracker`，并把本机 Python 的绝对路径写进 `hooks.json`；
- 把密钥存进 Windows 凭据管理器 / macOS 钥匙串；
- 注册一个每 2 小时运行一次的后台同步（Windows 任务计划 / macOS launchd），这样即使某天没聊天，面板也知道插件还在线；
- 最后自检，逐项显示 ✓ / ✗（接口能不能连通、成员名对不对得上）。没通过时会提示把这几行截图发给车主。

装完重新打开 Antigravity，聊一句，几分钟后车主的表格里就有数据了。

## 三、官方额度谁来读

不需要专门的“车主电脑”。每台装了插件的电脑同步时，如果表格说“该要一次新读数了”（默认距离上次读数超过 10 分钟），就读一次官方额度一起上报：

1. 首选 `agy --print /usage --output-format json`（官方 CLI，需要装好 `agy` 并在 PATH 里）；
2. 备用：装了 [antigravity-harness](https://github.com/Drkarmic/antigravity-harness) 的话，用 `-HarnessDir D:\path\to\harness` 指定目录，会调用 `python -m harness.usage --json`（调用的是内部接口，有服务条款风险，只作为后备）。

- 家里只要有一台常用的电脑装了 `agy`，面板就有官方读数；装的人越多，读数越密，校准越快。
- 没装 `agy` 的电脑读失败后会逐步拉长间隔（最长 6 小时试一次），只上报用量，不影响别的功能。
- 不想让某台电脑读：安装时加 `-NoQuota`（Mac：`--no-quota`）。

先单独试一下本机能不能读：

```powershell
python $env:USERPROFILE\.gemini\config\plugins\family-ultra-tracker\scripts\fut.py quota
```

## 常用命令

`fut.py` 在 `~/.gemini/config/plugins/family-ultra-tracker/scripts/` 下：

| 命令 | 作用 |
|---|---|
| `fut.py status` | 本机自安装以来各模型的用量、上次同步结果 |
| `fut.py sync` | 立即同步（加 `--quota` 强制读一次官方额度） |
| `fut.py doctor` | 自检 |
| `fut.py quota` | 只读官方额度，不上传 |
| `fut.py family` | 全家占比（从表格取最新结果）；`--json` 给程序用 |
| `fut.py statusline` | CLI 状态栏用的那一行（只读本地缓存，不联网） |
| `fut.py uninstall [--purge]` | 卸载插件、定时任务和密钥；`--purge` 连本地数据一起删 |

在 Antigravity 里也可以直接说“全家用了多少”“看下我这周用了多少”“同步一下用量”“额度插件正常吗”。

## 面板怎么算

- 顶部是官方数据：每组的全车周已用百分比、重置时间、5h 已用百分比。
- 每个人的数值 = 本周期加权 Token × 该模型的拟合权重。加权 Token = 输入 + 输出 × 5 + 缓存读取 × 0.1，折算系数可以在“设置”里改。
- **校准**：把全家上报的官方读数按时间串起来，取相邻（间隔至少 9 分钟）两次读数之间的区间，用全家各模型的用量去拟合官方百分比的上涨（非负最小二乘）。跨越重置、额度已用满、最近 1 小时内的区间不参与拟合。样本不够时面板显示“校准中”：Claude/GPT 组先用第一次实测得到的参考权重估算（Opus high 约为 Sonnet high 的 3 倍，见 [docs/CALIBRATION.md](docs/CALIBRATION.md)），其他组按原始用量比例分摊。
- **未归属** = 官方值减去全家拟合值，主要是没装插件的设备、插件掉线期间的用量。拟合值超过官方值时按比例缩小，所以“成员 + 未归属”始终等于官方值。
- 只比较到最新那次官方读数为止的用量，避免读数之后的用量混进来。
- 超过公平份额（100% ÷ 成员数）标黄；最近同步超过 24 小时标红；这两种情况和“某组全车已用超过 80%”都会通知车主，每个周期每件事只通知一次。
- 如果同一周期内不同成员读到的官方值对不上（后读的反而低了 3 个点以上），面板底部标红提示：说明他们看到的可能不是同一个额度池。

## 测试

```powershell
python -m unittest discover -s tests -v
node --test tests/logic.test.js tests/gas.test.js
```

- 车主一键部署用假的 clasp 和假的网页应用跑完整流程：新建、两次推送（第二次写入接口地址）、授权前后、车主登记、一次性设置码被删除、本机装插件、`--update` 地址不变、接管手动建的表格。

- Python 测试覆盖：时间解析、增量读取（半行、文件重写、去重）、文件锁、Windows 凭据管理器读写、官方额度两种 JSON 格式、同步（模拟 Apps Script 的 302 跳转）、安装后生成的 hook 命令能真正执行、邀请码解析和安装、`Bundle.gs` 是否和源码一致，以及**两条一行安装命令的完整流程**（真的用 PowerShell 和 bash 跑引导脚本：解包、安装、自检、连通模拟接口）。
- Node 测试用模拟的 SpreadsheetApp 把 `Code.gs` 完整跑一遍：初始化、加成员（邀请码、安装消息、重置后旧密钥失效、没部署时的提示）、`doGet` 返回的安装脚本、鉴权、上报、幂等覆盖、跨成员防篡改、多成员上报官方读数（去重、冲突提示、仅车主模式）、校准、面板、提醒去重、周期归档。

## 还没在真实环境验证的

- 车主一键部署的真实 clasp 流程（登录、`create-script --type sheets`、`create-deployment` 是否按清单生成网页应用、首次访问 /exec 的授权页）。

- 真实 Antigravity 里 Stop hook 的触发和 `hooks.json` 写法（参照了另外两个 Antigravity 插件的格式）。
- `agy --print /usage --output-format json` 的真实输出（解析器按 rhymesofrivia 项目的测试数据和 harness 的格式写的，两种都兼容）。
- 家人账号上的 `agy /usage` 显示的是不是和车主同一个池（社区反馈是共用的；面板的“读数冲突”提示就是用来发现这一点的）。
- 真实的 Google 表格和网页应用部署，包括 `ScriptApp.getService().getUrl()` 能否自动拿到 `/exec` 地址、`irm` / `curl` 经过 Google 跳转后拿到的安装脚本是否完整。
- 没装 Python 的 Windows 电脑上 winget 自动安装（本机已有 Python，没有真装过）；没装 winget 的老 Windows 10 会提示手动安装。
- macOS 上的钥匙串、launchd、安装脚本和“命令行开发者工具”自动安装（bash 引导脚本在 Windows 的 Git Bash 里跑通过，没在 Mac 上跑过）。

## 致谢

- 对话记录的位置和格式参考了 [rhymesofrivia/antigravity-token-usage-tracker](https://github.com/rhymesofrivia/antigravity-token-usage-tracker)（MIT）。
- 最初的思路来自 [LiuMengxuan04/Gemini-family-token-tracker](https://github.com/LiuMengxuan04/Gemini-family-token-tracker)；官方额度的备用读取方式来自 [Drkarmic/antigravity-harness](https://github.com/Drkarmic/antigravity-harness)。本项目没有复制它们的代码。

## 许可证

MIT，见 [LICENSE](LICENSE)。
