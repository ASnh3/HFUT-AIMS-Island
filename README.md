# 工大 AIMS 灵动岛（HFUT-AIMS-Island）

在 Windows 桌面顶部查看合肥工业大学 AIMS 账号今天已经使用的 Token、每日上限和请求次数。数据来自平台的账号账本，包含其他设备或客户端产生的用量，无需配置 API Key 或本地代理。

![浮窗的折叠、增量提醒和展开状态](docs/preview.png)

## 快速开始

适用于 Windows 10/11，需要 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) 和学校 AIMS 平台账号。

1. 连接校园网或学校 VPN。
2. [下载 AIMS-Island.exe](https://github.com/ASnh3/HFUT-AIMS-Island/releases/latest/download/AIMS-Island.exe) 并双击运行。可在 [Releases](https://github.com/ASnh3/HFUT-AIMS-Island/releases) 查看各版本说明。若下载的是源码，请按下方「源码运行」安装。
3. 首次启动会自动打开学校的「AIMS 平台登录」窗口，直接登录即可，无需填写平台地址。同步成功后，登录窗口会自动隐藏，浮窗显示今日用量。登录状态有效时，再次启动会自动同步。

## 如何使用

- **查看用量**：鼠标悬停可展开详情，点击图钉固定，按 `Esc` 收起。用量增加时，折叠浮窗会短暂显示增量。
- **调整位置**：按住浮窗空白处拖动，靠近屏幕顶部可以自动吸附。右键可打开菜单。
- **同步与设置**：正常连接时约每 3 秒更新一次。点击刷新按钮可立即请求同步。齿轮菜单提供置顶、开机自启和重新登录等选项。

| 显示状态 | 含义 |
| --- | --- |
| 已同步 | 展开卡片可查看最近一次成功取数的时间。今日用量为 `0` 表示平台明确返回了零。 |
| 同步延迟 | 后台心跳或上次成功取数已经超过 20 秒，或时间信息不完整。当前数字是上次同步的结果。 |
| 暂无数据 | 平台返回的用量数据缺少有效的今日 Token 数。程序会自动重试，也可以手动刷新。 |
| 待登录 | 在登录窗口完成认证。若窗口已关闭，点击「重新连接」。 |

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
| `web_session_state.json` | 用量、显示名称、当前页面地址、心跳和最近成功同步时间 |
| `ui_prefs.json` | 窗口位置、主题、置顶和自启偏好 |
| `web_*.signal` | 刷新、显示登录窗口和重新登录等操作的通知 |

要重新登录，请在设置中选择「重新登录」。要重置本机浏览器配置，请先退出浮窗，再移除上表中的 `webview2_profile` 目录。提交问题时请勿附上个人数据目录。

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

输出文件为 `dist\AIMS-Island.exe`。发布时将 EXE 作为 GitHub Release 附件上传，源码仓库只保留构建脚本和 `AimsUsageWidget.spec` 等源文件。

## 测试

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

当前有 26 个测试方法，覆盖用量解析、格式化、偏好设置、界面渲染以及保留的旧版代理和账本模块。默认入口不启动旧版代理。

## 许可证

[MIT](LICENSE)
