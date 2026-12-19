# 注册表备份恢复器

> **把桌面图标、任务栏、右键菜单、文件关联等 15 类 Windows 常用设置一键备份 / 恢复 —— 纯 Python + tkinter 单文件小工具，零第三方依赖、免安装、可移植。**

![Python](https://img.shields.io/badge/Python-3.8%2B-blue?logo=python&logoColor=white)
![tkinter](https://img.shields.io/badge/GUI-tkinter-informational)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-2563eb?logo=windows&logoColor=windowsbg)
![Dependencies](https://img.shields.io/badge/Dependencies-none-brightgreen)
![License](https://img.shields.io/badge/License-MIT-green)

![界面](screenshot.png)

## 这是什么

Windows 里很多"顺手调好的设置"都藏在注册表深处：桌面图标排好的顺序、任务栏固定的应用、右键菜单、文件默认打开方式…… 装个软件或切一次分辨率就被改乱，却不知道去哪改回来。

「注册表备份恢复器」把这些常用设置整理成 15 个分类，每类都可以：

- 一键导出成 `.reg` 备份，保存在程序根目录的 `backups` 文件夹；
- 随时点「恢复」回到备份时的状态，**恢复前还会自动再备份一次当前状态**；
- 给备份起名字，方便认出"装完驱动后的桌面""重装系统前"；
- 给分类加自定义标签，主页搜索标题或标签都能直达。

备份和恢复全程调用 Windows 自带的 `reg.exe export / import`，不依赖任何第三方库。

## 功能特性

- **15 个备份分类**：桌面图标布局、任务栏布局、开始菜单、资源管理器设置、文件夹视图与窗口、右键菜单、开机启动项、壁纸与主题、文件关联与默认程序、网络与代理设置、鼠标与键盘、窗口颜色与外观、区域与时间格式、系统声音方案、隐私权限设置。
- **左上角搜索**：按标题 / 简介 / 标签实时筛选，`Enter` 直达唯一结果，`Esc` 清空，`Ctrl+F` 随时聚焦。
- **每个分类都有「有什么用」说明**：例如桌面图标布局备份可防止移动快捷方式时被 Windows 乱排顺序。
- **备份起名**：点「立即备份」会先弹出起名窗口，最长 40 字；留空则只显示备份时间。
- **微调备份**：「文件关联与默认程序」和「右键菜单」支持逐项勾选要备份的内容。
  - 顶部搜索框直接过滤（例如输入 `ppt` 只看 `.ppt / .pptm / .pptx`，输入 `http` 看 `http / https`）；
  - 右侧勾选框点一下即取消；取消勾选的扩展名 / 协议 / 右键项，以后备份和还原都不会影响它；
  - 左下角「保存」：保存勾选并立即备份，**以后也只备份当前内容**；
  - 右下角「应用」：按当前勾选**仅这一次**备份，不改动以后保存的设置。
- **恢复记录**：每次恢复（成功 / 失败）都会留下一条记录，方便回看。
- **安全机制**：
  - 恢复前自动备份当前状态，备份范围与本次要恢复的项一致；
  - 导入失败自动用恢复前备份回滚；
  - 需要整体还原的项先删旧项再导入，避免旧值残留；
  - Windows 保护的默认程序关联（`UserChoice`）恢复时按需弹出一次 UAC，由管理员进程一次性完成「删除 → 导入 → 失败回滚」；
  - 正在备份 / 恢复时不允许关闭窗口，避免半途中断。
- **恢复后一键重启资源管理器**：桌面图标、任务栏、右键菜单等改完点一下即可生效。
- **零依赖、可移植**：只用 Python 标准库（tkinter / winreg / subprocess），没有硬编码路径，复制文件夹到任意电脑都能跑。

## 15 个分类与对应的注册表项

| 分类 | 备份的注册表位置（均为当前用户 HKCU） |
|---|---|
| 桌面图标布局 | `Software\Microsoft\Windows\Shell\Bags\1\Desktop` |
| 任务栏布局 | `...\CurrentVersion\Explorer\StuckRects3`、`Taskband`、`Streams\Desktop` |
| 开始菜单 | `...\CurrentVersion\Explorer\StartPage2` |
| 资源管理器设置 | `...\CurrentVersion\Explorer\Advanced` |
| 文件夹视图与窗口 | `Software\Microsoft\Windows\Shell\Bags`、`BagMRU` |
| 右键菜单（可微调） | `Software\Classes\{*,Directory,Directory\Background,Folder,AllFilesystemObjects}\shellex\ContextMenuHandlers` 下各扩展项 |
| 开机启动项 | `...\CurrentVersion\Run`、`RunOnce`、`Explorer\StartupApproved\Run` |
| 壁纸与主题 | `...\CurrentVersion\Themes`、`Control Panel\Desktop`、`...\Windows\DWM` |
| 文件关联与默认程序（可微调） | `...\Explorer\FileExts` 下各扩展名 + `Software\Microsoft\Windows\Shell\Associations\UrlAssociations` 下各协议（http / https 等） |
| 网络与代理设置 | `...\CurrentVersion\Internet Settings` |
| 鼠标与键盘 | `Control Panel\Mouse`、`Keyboard` |
| 窗口颜色与外观 | `Control Panel\Colors`、`Control Panel\Desktop\WindowMetrics` |
| 区域与时间格式 | `Control Panel\International` |
| 系统声音方案 | `AppEvents\Schemes` |
| 隐私权限设置 | `...\CapabilityAccessManager\ConsentStore` |

## 运行

- 双击 `启动.bat`（推荐），或命令行 `python main.py`。
- 环境：Windows 10 / 11，Python 3.8+（自带 tkinter 即可），**不需要管理员权限**（只有恢复含默认程序关联 `UserChoice` 的备份时才按需弹一次 UAC）。
- 更详细的操作说明见 [使用说明.md](使用说明.md)。

## 备份文件结构

```
backups/
├─ tags.json                        自定义标签
├─ fine_tune.json                   已保存的微调勾选设置
└─ 桌面图标布局/
   ├─ 2026-12-19_14-30-00.reg       备份文件（UTF-16LE，可直接用 reg import / regedit 导入）
   ├─ 2026-12-19_14-30-00.json      元数据（名称、包含哪些注册表项、创建时间等）
   └─ history.json                  该分类的恢复记录
```

## 命令行参数

- `python main.py --open desktop_icons`：启动后直接打开某个分类详情页。
- `python main.py --selftest`：运行内置自检（临时创建测试项，验证备份 / 恢复 / 命名 / 标签 / 微调 / 受保护项检测后清理，输出 `SELFTEST OK`）。

## 常见问题

- **恢复后界面没变化？** 桌面图标、任务栏、右键菜单、资源管理器设置等需要重启资源管理器或注销才生效，详情页右上角有「重启资源管理器」按钮。
- **恢复文件关联时弹 UAC？** Windows 保护 `UserChoice` 默认程序关联项，普通权限无法写入；点「是」后由管理员进程一次性完成删除、导入与失败回滚，点「否」不会改动注册表。
- **提示某些注册表项在当前系统中不存在，已跳过？** 说明这些项本来就没生成（比如还没设置过某些右键扩展或扩展名），不影响其它项。
- **不想备份全部扩展名？** 进「文件关联与默认程序」→「微调备份」，只勾选需要的扩展名 / 协议后点「保存」。

## License

[MIT](LICENSE) © 2026 Zeray-World

如果这个小工具帮到了你，欢迎点个 Star ⭐ 支持一下～
