# auto-wechat

[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-0078d4)](#系统要求)
[![Python](https://img.shields.io/badge/python-3.8%2B-3776ab)](#开发环境)
[![PyQt5](https://img.shields.io/badge/GUI-PyQt5-41cd52)](https://pypi.org/project/PyQt5/)
[![License](https://img.shields.io/badge/license-EULA-blue)](LICENSE.txt)

> 微信 PC 客户端的本地化自动化助手：通过 UI Automation 操作微信窗口，提供**定时发送**、**群发消息**、**自动回复**（含 LLM 智能回复）以及**联系人提取**等能力。
>
> 全部操作在你本机进行，不依赖网页微信，不上传聊天数据到任何第三方服务器。

![主界面](pictures/GUI.png)

---

## 目录

- [项目简介](#项目简介)
- [主要功能](#主要功能)
- [系统要求](#系统要求)
- [快速开始](#快速开始)
- [使用指南](#使用指南)
  - [1. 全局设置](#1-全局设置)
  - [2. 选择发送对象](#2-选择发送对象)
  - [3. 添加发送内容](#3-添加发送内容)
  - [4. 群发 / 单条发送](#4-群发--单条发送)
  - [5. 定时发送](#5-定时发送)
  - [6. 自动回复（含 LLM）](#6-自动回复含-llm)
- [代码调用方式](#代码调用方式)
- [开发者指南](#开发者指南)
- [项目结构](#项目结构)
- [常见问题](#常见问题)
- [隐私与免责](#隐私与免责)
- [更新日志](#更新日志)
- [致谢](#致谢)

---

## 项目简介

`auto-wechat` 是一款基于 [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows) 的 PC 微信桌面端自动化工具。

自 2021 年网页微信无法登录起，主流的微信机器人方案都失效了。本项目通过直接驱动 PC 微信客户端的 UI 控件，把常用的辅助功能封装在 PyQt5 图形界面中，让非开发者也能在几次点击内完成"定时群发"、"关键词自动回复"、"批量添加好友任务"等场景。

**典型使用场景**

- 给几十个客户在固定时间点发同样的话术（节假日祝福、活动通知）
- 群里有人问问题时自动回复一个固定的链接
- 临时需要把一份资料 / 文件批量发给多个同事
- 用 LLM 智能回复充当 7×24 小时的简单客服

---

## 主要功能

### 群发与定时

- **批量群发**：在「用户列表」添加多个联系人/群聊，按顺序自动发送多条文字或文件
- **定时任务**：自定义年月日时分，到点自动发指定范围的消息；支持一个时间字段输入多个值（用英文逗号分隔）一次性展开成多条定时
- **防止自动下线**：可选开启，每隔 1 小时自动轻触微信窗口，避免长时间挂机被踢下线
- **中断热键**：`Ctrl+Alt+Q` —— 任何时刻按下，立即停止当前群发或自动回复

### 自动回复

- **关键词规则**：可针对指定联系人/群聊，匹配消息后回复固定文本
- **LLM 智能回复**：回复内容填 `llm` 即可触发大模型回复，兼容 OpenAI / DeepSeek / 硅基流动 / Ollama 等所有 OpenAI-compatible 接口
- **多轮短期记忆**：同一联系人的最近 N 轮对话自动带上上下文（默认 10 轮）
- **长期记忆**：模型回复中的 `【记忆】key=value` 标记会被自动提取并持久化到 `llm_memory.json`
- **冷却时间**：同一联系人在冷却期内只回复一次，避免刷屏

### 联系人与群聊

- 一键导出好友列表（CSV，含备注、标签）
- 一键导出群聊列表（TXT）
- 支持从 TXT 文件批量加载发送对象

### 内容格式

- 文本消息支持 `\n` 换行
- 支持群内 `@指定人` 或 `@所有人`
- 文件消息支持多选、批量发送
- 支持从 TXT 批量加载内容（`all:内容` 或 `1,2,3:内容` 格式）

### 适配

- 支持微信 4.1.8.x 和 4.1.9.x（在「全局设置」中切换）
- 支持微信 简/繁/英 三种界面语言
- 自定义微信「显示/隐藏窗口」快捷键

---

## 系统要求

| 项目 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 / 11（64 位）|
| 微信 | 4.1.8.x 或 4.1.9.x（需已登录）|
| Python（仅源码运行需要）| 3.8+ |
| Windows 讲述人 | **必须开启**（详见下方 ⚠️）|

> ⚠️ **首次运行必读**
>
> 程序依赖 `uiautomation` 读取微信窗口的控件树，而 `uiautomation` 在 Windows 上需要**开启"讲述人"（Narrator）** 才能拿到完整控件信息。
>
> 开启方法：`Win + Ctrl + Enter`，或 `设置 → 辅助功能 → 讲述人 → 打开`。
>
> 验证方法：开启后点击微信内的按钮，应该能看到讲述人高亮的方框跟随鼠标。如果能看到方框，说明控件树已可访问。
>
> **程序启动后，可以再次关掉讲述人**（建议用 Win+R 输入 `narrator` 回车），但首次调试时务必保持开启。

---

## 快速开始

> 💡 **推荐普通用户使用「方式一（源码包）」**：解压后双击 `start.bat` 即可，**避开 Win11 智能应用控制对未签名 exe 的拦截**。高级用户/开发者可直接用「方式二」。

### 方式一：下载源码包双击启动（⭐ 推荐）

1. 打开 [Releases](../../releases) 页面，下载 **`auto-wechat-vX.Y.Z-source.zip`**
2. 解压到任意目录（路径里不要有中文，保持完整目录结构）
3. 开启 Windows 讲述人：`Win + Ctrl + Enter`（**重要**）
4. **双击 `start.bat`**（在资源管理器里直接双击）
   - 首次启动会自动创建虚拟环境并安装依赖（约 1-2 分钟）
   - 之后启动只要 2 秒
5. 在「全局设置」中选择你的微信版本和界面语言

> 💡 **命令行里？** 不要在 PowerShell 里直接输入 `start`（它是 PowerShell 内置命令）。
> 用 `.\start.bat` 或 `cmd /c start.bat`。
> 已经装好依赖后可以直接 `.\.venv\Scripts\python.exe wechat_gui.py` 跑。

> ✅ 整个过程不依赖 exe，绕过 Windows 智能应用控制的所有拦截。

### 方式二：直接运行 exe（高级用户）

1. 打开 [Releases](../../releases) 页面，下载 `auto-wechat.exe`
2. 双击运行
3. **如果弹出"无法运行"或 SmartScreen 警告**，参见下方 [常见问题](#常见问题) 第 2 条

### 方式三：从源码运行（开发者）

```bash
# 1. 克隆仓库
git clone https://github.com/<your-account>/auto-wechat.git
cd auto-wechat

# 2. （推荐）创建虚拟环境
python -m venv .venv
.\.venv\Scripts\activate

# 3. 安装依赖
#    requirements.txt 是 UTF-16 编码，pip 会自动处理
pip install -r requirements.txt

# 4. 启动 GUI
python wechat_gui.py
```

### 方式四：自行打包

```bash
# 在项目根目录执行（输出在 dist/auto-wechat.exe）
python pack.py
```

可选参数：

```bash
python pack.py --icon path/to/icon.ico  # 指定图标
python pack.py --version 2.0.1         # 写入 VERSION 文件
python pack.py --distpath D:\release    # 指定输出目录
```

打包指南与发布到 GitHub 的步骤见 [RELEASE.md](RELEASE.md)。

---

## 使用指南

### 1. 全局设置

启动程序后，第一步先在顶部「全局设置」里配置好：

- **微信启动快捷键**：和微信里 `设置 → 快捷键 → 显示/隐藏窗口` 保持一致（默认 `Ctrl+Alt+W`）
- **微信版本**：在下拉框里选择与你 PC 微信版本号匹配的那一项
- **微信语言**：与微信界面的语言保持一致，否则控件名对不上

> 提示：如果不确定版本号，打开微信 `设置 → 关于微信` 查看版本号。版本号不一定完全一致时，选**最接近**的即可。

### 2. 选择发送对象

在「待发送用户列表」中：

- **添加用户**：点击「添加用户」，输入要发送的**微信昵称**（注意是搜索框里显示的第一个名字，不是备注名）。多个用户用英文逗号分隔
- **加载用户 txt 文件**：每行一个名字的 TXT 一次性导入
- **保存微信好友列表**：导出 PC 微信所有好友为 CSV（含备注、标签），方便你挑选

> ⚠️ 联系人名必须和微信搜索结果中**字面完全一致**，包括空格和符号。

![选择发送对象](pictures/search-example.png)

### 3. 添加发送内容

在「待发送内容」中按**从上到下**的顺序添加内容：

- **添加文本内容**：会弹出三栏输入框
  - `要@的人`（可空，留空则不@任何人；要@所有人就填 `所有人`）
  - `发送内容`（支持 `\n` 换行）
  - `发送给哪些用户`（可空，留空默认发给全部用户；填 `1,2,3` 则只发给前三个）
- **添加文件**：支持一次选多个文件
- **加载内容 txt 文件**：每行一条内容，格式 `all:内容` 或 `1,2,3:内容`

### 4. 群发 / 单条发送

点「发送」按钮，程序会按顺序：

1. 搜索第一个用户 → 进入聊天窗口
2. 按顺序发送所有匹配该用户的内容
3. 等待一段**随机间隔时间**（避免被检测）
4. 搜索下一个用户 → 重复

> **中断**：任何时刻按 `Ctrl+Alt+Q` 立即停止。
>
> **间隔时间**：在「发送不同用户时的间隔（秒）」填一个区间（如 `3-8`），每次发送时会随机选一个值。区间相同时退化为固定间隔。

### 5. 定时发送

1. 在「待发送时间」中点「添加时间」
2. 按提示输入：
   - `月 (1~12)`：例如 `7`
   - `日 (1~31)`：例如 `26`
   - `小时（0~23）`：例如 `9`
   - `分钟 (0~59)`：例如 `0`
   - `起点-终点`：消息列表里的下标范围，如 `1-3`
3. 点击「开始定时」，状态变成红色
4. 同一个时间字段可以用英文逗号分隔多个值，例如分钟填 `0,30`，会一次性生成两条定时

> 已执行过或过期的任务会自动跳过；60 秒内的任务会被触发，超过 60 秒的过期任务会被忽略。

### 6. 自动回复（含 LLM）

在「自动回复」区操作：

1. 点「添加规则」，输入：
   - `联系人 / 群聊名称`：与微信字面一致
   - `标签`（可选）：仅用于在列表里分组
   - `回复内容`：**填 `llm` 触发 LLM 智能回复**；其他文字作为固定回复
   - `自定义 Prompt`（可选）：仅在 `llm` 模式下生效，覆盖全局 system prompt
2. 填好 LLM 配置（见下）后点「启动自动回复」

#### LLM 智能回复配置

「LLM 智能回复」区域里：

| 字段 | 说明 |
| --- | --- |
| 启用 | 勾选后才真正发起 API 请求 |
| API Key | 你的服务方 Key，输入框默认隐藏，可点「显示」 |
| API URL | 默认 `https://api.openai.com/v1`；DeepSeek 用户填 `https://api.deepseek.com/v1`；Ollama 填 `http://localhost:11434/v1` |
| 模型 | 例如 `gpt-4o-mini`、`deepseek-chat`、`qwen2.5:7b` |
| 系统提示词 | 默认是简短友好回复，可改成自己的角色设定 |
| Temperature / Max Tokens | 调生成风格 |

开启「记忆」后（GUI 里在「轮询周期」区可调短期轮数）：

- **短期记忆**：进程内多轮对话，N 轮（默认 10 轮）
- **长期记忆**：模型在回复中输出 `【记忆】key=主题, value=内容` 会被自动提取到 `llm_memory.json`，下次对话时注入 system prompt

随时可以点 GUI 里的「清空长期记忆库」按钮。

> 长期记忆文件 `llm_memory.json` 与配置文件同目录；卸载前记得手动删除。

---

## 代码调用方式

如果你想把本项目当作库使用，直接 `from versions.xxx import WeChat` 即可。常用方法：

```python
from versions import VERSIONS, get_default_version
import importlib

# 1. 根据版本号加载 WeChat class
module_path = VERSIONS[get_default_version()]
WeChat = importlib.import_module(module_path).WeChat

# 2. 实例化
wc = WeChat(
    path=r"D:\Program Files\Tencent\WeChat\Weixin.exe",  # 可省略
    locale="zh-CN",
)

# 3. 发送文本
ok = wc.send_msg(
    name="文件传输助手",
    at_names=[],          # 不@人
    text="你好，这是一条测试消息",
    search_user=True,     # 每次都先搜索
)

# 4. 发送文件
wc.send_file(
    name="文件传输助手",
    path=r"D:\test\report.pdf",
    search_user=True,
)

# 5. 提取所有联系人（返回 pandas DataFrame）
df = wc.find_all_contacts()
df.to_csv("contacts.csv", index=False, encoding="utf_8_sig")

# 6. 提取所有群聊
groups = wc.find_all_groups()
print(groups)
```

更详细的 API 可直接看 `versions/wechat_4_1_9_21.py` 里的注释。

> 未实现的方法（保留为占位符，调用会抛 `NotImplementedError`）：`check_new_msg()`、`get_dialogs()`、`save_dialog_pictures()`、`get_dialogs_by_time_blocks()`。

---

## 开发者指南

### 添加新的微信版本

当微信更新后控件结构变化，需要新增适配版本：

1. 在 `versions/` 下新建一个文件，例如 `wechat_4_2_0.py`，从最新版本的文件复制
2. 用 `automation.py` 重新探测新版本微信的控件树，更新文件里硬编码的 `Depth` 等参数
3. 在 `versions/__init__.py` 的 `VERSIONS` 字典里加一行（**最新版本放最前面**）
4. 跑 `python pack.py` 重新打包

```bash
# 实时查看微信窗口的控件树
python automation.py -t 1 -d 20
# 输出也会写到 @AutomationLog.txt
```

参数说明：

- `-t delay`：每次探测的间隔秒数
- `-d depth`：递归深度
- `-r root`：根控件名（默认从桌面开始）
- `-c cursor`：是否只探测鼠标位置处的控件

### 多版本兼容性

`wechat_gui.py` 通过 `importlib.import_module()` 动态加载版本模块，所以：

- 切换版本时无需重启程序
- 打包时务必保留 `pack.py` 里的 `--collect-submodules versions` 与每个版本文件显式 `--hidden-import`

### UI 控件深度的脆弱性

`uiautomation` 依赖 Windows 控件层级。微信每次大版本更新都可能改变层级，导致 `Depth=15` 这种硬编码值失效。**因此每次微信大版本更新后必须重新探测**。`automation.py` 就是为此准备的工具。

### 调试技巧

- 启动报错时查看 `easychat_crash.log`（位于 exe 同目录或项目根目录）
- 确认讲述人已开启且微信版本号选择正确
- 把微信窗口最小化再恢复一次，有时能刷新 uiautomation 的缓存

---

## 项目结构

```
auto-wechat/
├── wechat_gui.py          # PyQt5 主界面
├── module.py              # 自定义控件 + ClockThread / AutoReplyThread
├── llm_client.py          # OpenAI-compatible LLM 客户端（含记忆模块）
├── clipboard.py           # Windows 文件剪贴板（CF_HDROP）
├── wechat_locale.py       # 中/繁/英控件名映射
├── automation.py          # 控件树探测工具（开发用）
├── pack.py                # PyInstaller 打包脚本
├── requirements.txt       # 依赖列表
├── LICENSE.txt            # 终端用户许可协议
├── versions/              # 多版本微信适配实现
│   ├── __init__.py        # 版本注册表（VERSIONS 字典）
│   ├── wechat_4_1_9_21.py # 微信 4.1.9.21 实现
│   └── wechat_4_1_8_107.py# 微信 4.1.8.107 实现
├── pictures/              # README 配图
├── dist/                  # 打包产物（不入库）
└── build/                 # PyInstaller 中间产物（不入库）
```

> 程序首次运行后会在工作目录生成：
> - `wechat_config.json`：所有配置（联系人、内容、定时、LLM Key 等）
> - `llm_memory.json`：长期记忆（仅在 LLM 记忆功能开启后）
> - `easychat_crash.log`：未捕获异常堆栈（如有）

---

## 常见问题

<details>
<summary><b>Q：启动后搜不到联系人，提示「跳过无效联系人」</b></summary>

A：通常原因有：
1. 联系人名字与微信搜索结果不完全一致（注意空格、特殊字符）
2. 微信版本号选错，去「全局设置 → 微信版本」里换
3. 讲述人没开，先确认 `Win+Ctrl+Enter` 开启后微信按钮能高亮
4. 搜索等待时间太短，把「搜索联系人等待时间（秒）」调到 `0.5-1.0`
</details>

<details>
<summary><b>Q：双击 exe 弹出 SmartScreen / 「此应用无法在你的设备上运行」</b></summary>

A：本项目未对 exe 进行代码签名。Windows 11 的「智能应用控制（Smart App Control）」或 Win10 的 SmartScreen 会因此拦截。解法三选一：

**方法 1：解除文件锁定**
1. 右键 `auto-wechat.exe` → 属性
2. 底部「安全」一行有个「解除锁定」复选框 → 勾选 → 应用 → 确定
3. 双击运行

**方法 2：在「评估」模式下可临时关智能应用控制**
设置 → 隐私和安全 → Windows 安全中心 → 应用和浏览器控制 → 智能应用控制 → 关闭
（仅当显示「评估」时可直接关；如果是「已开启」状态，关不掉，只能重装系统）

**方法 3：从源码运行（最稳，绕过签名问题）**

```bash
git clone https://github.com/<your-account>/auto-wechat.git
cd auto-wechat
pip install -r requirements.txt
python wechat_gui.py
```
</details>

<details>
<summary><b>Q：LLM 提示 401 / 余额不足</b></summary>

A：在「LLM 智能回复」区检查：
- API Key 是否填对（注意前后空格）
- API URL 是否是服务方提供的地址
- 模型名是否支持（如 DeepSeek 的 `deepseek-chat` 与 `deepseek-reasoner` 是不同模型）

错误弹窗会自动脱敏 API Key，不会显示完整内容。
</details>

<details>
<summary><b>Q：定时任务没触发</b></summary>

A：检查：
1. 是否点了「开始定时」按钮（状态文字应变成红色"已开始"）
2. 任务时间是否在 60 秒窗口内（程序每分钟轮询一次，±60 秒的容差）
3. 微信是否在前台（被其他窗口遮挡可能导致搜索失败）
4. 看 `easychat_crash.log` 是否有报错
</details>

<details>
<summary><b>Q：想让程序开机自启</b></summary>

A：把 exe 的快捷方式放到 `shell:startup` 目录（`Win+R` 输入 `shell:startup` 回车）。
</details>

<details>
<summary><b>Q：能不能支持 macOS / Linux？</b></summary>

A：不能。`uiautomation` 是 Windows 专属库，且 PC 微信本身没有 macOS / Linux 客户端。
</details>

---

## 隐私与免责

- 程序**仅在本机运行**，不会主动上传任何聊天数据。
- LLM 智能回复功能开启后，**你收到的新消息内容**会按你填写的 API URL 发送给对应服务方（如 OpenAI、DeepSeek）。请确保你有权这么做。
- API Key 仅保存在你本机的 `wechat_config.json` 中。GUI 输入框默认隐藏，错误弹窗已脱敏。
- 长期记忆文件 `llm_memory.json` 可随时通过 GUI 的「清空长期记忆库」按钮删除。
- 详细条款见 [LICENSE.txt](LICENSE.txt)。

> ⚖️ **请遵守微信用户协议**：本工具仅供个人在自有设备、自有微信账号上做辅助操作。**禁止用于骚扰、诈骗、刷量、群控等违规用途**，由此产生的账号封禁、法律纠纷等后果由使用者自行承担。

---

## 更新日志

### v2.0（2026-07）

- 整体 UI 重构：PyQt5 现代化样式表，深色顶栏 + 卡片式布局
- 重命名项目 `easyChat` → `auto-wechat`
- 修复：`versions.wechat_4_1_8_107` 在 PyInstaller 打包后找不到的问题
- 清理：移除若干调试脚本、备份文件、内部测试手册

<details>
<summary><b>展开更早的更新记录</b></summary>

#### 2026-07
- 记忆模块增强：短期（多轮上下文）+ 长期（用户事实库，`llm_memory.json` 持久化）
- 隐私与稳定性：API Key 显示/隐藏切换，错误弹窗自动脱敏
- 安全加固：记忆文件原子写，损坏自动备份

#### 2026-06
- 发送间隔与搜索等待时间支持随机区间

#### 2026-05
- 修复搜索好友不存在时误发送的问题
- 修复折叠群聊无法发送的 bug

#### 2026-04
- 支持手动设置微信打开热键
- 新增多微信版本兼容支持

#### 2026-04
- 修复"防止自动下线"导致的程序闪退

#### 2026-03
- 仅支持微信 4.1.8+；修复打开微信时弹出新登录窗口的问题
- 修复定时任务执行出错没有报错提醒的问题
- 修复定时发送会发送过期任务的问题

#### 2026-02 ~ 2026-01
- 修复获取好友列表自动停止
- 上传文件支持多选

#### 2025-12 ~ 2025-08
- 支持提取联系人列表与群聊列表
- 搜索忽略搜索栏目，避免选到群聊

#### 2025-08
- 优化定时发送（感谢 [@wustghj](https://github.com/wustghj)）

更早历史请查看 git log。
</details>

---

## 致谢

- [Python-UIAutomation-for-Windows](https://github.com/yinkaisheng/Python-UIAutomation-for-Windows) — Windows 控件自动化的基石
- [PyQt5](https://www.riverbankcomputing.com/software/pyqt) — 跨平台 GUI 框架
- 所有在 Issues / PR 中反馈 bug 和提建议的同学们

---

如果觉得这个项目对你有帮助，欢迎点个 ⭐ 鼓励一下作者。
