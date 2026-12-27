# 工大 AIMS 灵动岛（HFUT-AIMS-Island）v2.0.0

在 Windows 桌面顶部查看合肥工业大学 AIMS 账号今天已经使用的 Token、每日上限和请求次数。数据来自平台的账号账本，包含其他设备或客户端产生的用量，无需配置 API Key 或本地代理。

**2.0 新增**：在展开卡片中查看输入和输出 Token，点击钥匙图标管理当前账号的 API 密钥。

<img src="docs/preview.png" alt="折叠浮窗、增量提醒与输入输出用量明细，图中为模拟数据" width="472">

## 快速开始

适用于 Windows 10/11，需要 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) 和学校 AIMS 平台账号。

1. 连接校园网或学校 VPN。
2. [下载 AIMS-Island.exe](https://github.com/ASnh3/HFUT-AIMS-Island/releases/latest/download/AIMS-Island.exe) 并双击运行。可在 [Releases](https://github.com/ASnh3/HFUT-AIMS-Island/releases) 查看各版本说明。若下载的是源码，请按下方「源码运行」安装。
3. 首次启动会打开学校的「AIMS 平台登录」窗口。用自己的学校账号登录，无需填写地址。同步成功后，登录窗口会自动隐藏，浮窗显示今日用量。

**从 1.0 升级**：右键退出旧浮窗，再用新版 EXE 替换原文件。在同一个 Windows 用户下，程序沿用原来的窗口偏好和仍然有效的登录状态。

## 如何使用

- **查看用量**：鼠标悬停展开卡片，点击图钉固定，按 `Esc` 收起。用量增加时，折叠浮窗会短暂显示增量。
- **输入与输出**：总量更新后再获取明细。平台缺少某一项时，该项显示为 `—`。总量和请求次数不变时，明细约每 12 秒刷新一次。
- **调整位置**：按住浮窗空白处拖动，靠近屏幕顶部可以自动吸附。右键可打开菜单。
- **同步与设置**：正常连接时约每 3 秒更新一次。点击刷新按钮可立即请求同步。齿轮菜单提供置顶、开机自启和重新登录等选项。

| 显示状态 | 含义 |
| --- | --- |
| 已同步 | 展开卡片可查看最近一次成功取数的时间。今日用量为 `0` 表示平台明确返回了零。 |
| 同步延迟 | 后台心跳或上次成功取数已经超过 20 秒，或时间信息不完整。当前数字是上次同步的结果。 |
| 暂无数据 | 平台返回的用量数据缺少有效的今日 Token 数。程序会自动重试，也可以手动刷新。 |
| 待登录 | 在登录窗口完成认证。若窗口已关闭，点击「重新连接」。 |

## API 密钥管理

点击展开卡片顶部的钥匙图标，或右键选择「API 密钥管理」。在这里可以复制 OpenAI 兼容的 Base URL，并管理当前账号的推理密钥。只查看用量时无需创建密钥。

- **新建**：填写名称和有效期。新密钥默认遮盖，请在离开面板前点击「复制密钥」并保存到需要使用它的客户端。
- **复制**：仅在主动点击时，程序才把完整密钥放入 Windows 剪贴板。已有密钥能否再次复制取决于平台权限。
- **删除**：核对密钥名称后再次确认。操作超时时，请先刷新列表确认结果，再决定是否重试。

这些功能和输入输出明细使用默认的 WPF 界面。若自动回退到 Tkinter，仍可查看账号总量。

## 通过 WebVPN 登录（可选）

如果需要通过学校的 WebVPN 网页访问 AIMS，请先退出浮窗。在浏览器中通过 WebVPN 打开 AIMS，复制地址栏中的完整地址，保留路径前缀。在程序所在目录打开 PowerShell，将下方引号内的文字替换为复制的地址，再运行：

```powershell
$env:AIMS_PLATFORM_URL = "通过 WebVPN 进入 AIMS 后的完整地址"
.\AIMS-Island.exe
```

这样设置的 `AIMS_PLATFORM_URL` 只对当前 PowerShell 窗口及其启动的程序生效。要恢复默认入口，退出浮窗后在文件资源管理器中双击程序即可。

## 本机数据

默认目录为 `%LOCALAPPDATA%\AimsUsageWidget\`，可通过 `AIMS_WIDGET_DATA_DIR` 更改。

| 文件或目录 | 用途 |
| --- | --- |
| `webview2_profile/` | WebView2 浏览器配置和持久化登录状态 |
| `web_session_state.json` | 同步期间的用量、显示名称、心跳和最近成功时间，正常退出时清理 |
| `web_api_request.json`、`web_api_response.json` | 密钥操作的临时请求与响应。返回数据通过 Windows DPAPI 加密后写入，读取后删除 |
| `ui_prefs.json` | 窗口位置、主题、置顶和自启偏好 |
| `web_*.signal` | 刷新、显示登录窗口和重新登录等操作的通知 |

同一个 Windows 用户运行多个副本时会共用登录状态。换账号请在设置中选择「重新登录」。要重置本机浏览器配置，请先退出浮窗，再移除上表中的 `webview2_profile` 目录。提交问题时请勿附上个人数据目录或密钥。

## 源码运行

使用带 Tkinter 的 Windows 版 Python，建议 Python 3.11。程序默认使用 WPF，无法加载 WPF 组件时回退到 Tkinter 和 Pillow。

在项目根目录执行：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe main.py
```

## 构建 EXE

在同一项目目录中安装构建依赖，运行 PyInstaller 打包脚本：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

构建脚本从 `aims_usage/__init__.py` 读取版本号，输出以下文件：

- `dist\AIMS-Island.exe`：Windows 单文件程序，作为 GitHub Release 附件发布。
- `dist\HFUT-AIMS-Island-2.0.0-source.zip`：按 `build.ps1` 中的文件清单生成的源码包，解压后可在项目根目录重新构建。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

当前有 33 个测试方法，覆盖用量与输入/输出明细解析、API 密钥规范化/校验与命令通道、格式化、偏好设置、界面渲染以及保留的旧版代理和账本模块。默认入口不启动旧版代理。

## 许可证

[MIT](LICENSE)
