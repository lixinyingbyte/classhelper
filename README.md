# 573Helper · 教室多媒体电脑常驻助手

面向教室多媒体电脑的 Windows 桌面常驻软件：在屏幕右上角以无边框置顶半透明悬浮窗显示**当前课程、下一节课、普通考试倒计时、高考倒计时**，并自动完成**希沃展台照片按课程归档、跑操提醒、每日定时关机、过期缓存清理**等日常事务。

- 技术栈：Python 3.10+、PySide6、watchdog、openpyxl
- 界面：无边框悬浮窗 + 系统托盘 + 设置窗口（5 个分页）
- 配置：`%APPDATA%\573Helper\config.json`（JSON，集中管理、损坏自动兜底）
- 交付：可直接 `python main.py` 运行，也可用 PyInstaller 打成单文件 `573Helper.exe`

---

## 一、界面预览

| 悬浮窗（右上角） | 设置 · 课表与作息 |
| --- | --- |
| ![悬浮窗](docs/overlay_preview.png) | ![课表](docs/settings_1_schedule.png) |

| 考试与高考 | 跑操与关机 |
| --- | --- |
| ![考试](docs/settings_2_exams.png) | ![关机](docs/settings_3_reminder.png) |

| 展台与清理 | 悬浮窗外观 |
| --- | --- |
| ![展台](docs/settings_4_archive.png) | ![外观](docs/settings_5_overlay.png) |

> 预览图由 `python scripts/render_previews.py` 用真实界面控件渲染生成，日期固定为演示时间 2026-12-31 10:20。

---

## 二、功能总览

### 1. 悬浮窗
- 置顶、无边框、半透明，**不进入任务栏、不出现在 Alt+Tab、尽量不抢焦点**（`WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE`）。
- 显示：时钟与日期、当前课程（含“进行中 · 剩余 N 分钟”）、下一节（含“还有 N 分钟 / 明天 / N 天后”与跨天星期）、普通考试倒计时、高考倒计时；无课显示“暂无课程”，无考试显示“暂无考试安排”。
- 每整分钟自动刷新，跨天自动更新；可在设置中调整显示/隐藏、透明度（35%–100%）、字号（10–24）、上边距与右边距。
- 普通考试：只显示今天及以后的最近一场，过去考试自动过滤；没有时显示“暂无考试安排”。今天考试显示“今天”，否则“距下一次普通考试还有 X 天”。
- 高考倒计时：每年 **6 月 7 日**开始，结束日可配置（默认 **6 月 10 日**）；期间显示“高考进行中”，结束后自动进入下一年，年份不写死。

### 2. 课表
- 支持导入 **Excel（.xlsx，明细表 / 周矩阵两种版式）、ICS（.ics）、JSON**；也可在设置里手动维护作息表与课程。
- 导入失败会弹窗给出**具体到文件、工作表、行号或第几条**的原因，并附带“已跳过 N 条”的明细。
- 导入成功即保存为内部统一模型（星期、节次、课程名、开始、结束），重启自动加载；支持托盘“重新加载课表”，源文件更新后一键刷新。
- 同一节次时间被修改时，对应课程时间自动同步，保证悬浮窗与归档匹配一致。

### 3. 考试
- 支持 **CSV、JSON、Excel（.xlsx）** 导入，也可手动添加/删除。
- 导入后自动去重、按日期升序排序，并过滤已经过去的考试；高考单独计算，不混入普通考试列表。

### 4. 跑操提醒
- 默认每天 **10:00**（可修改），到点后：悬浮窗高亮跑操横幅（默认 10 分钟自动收起）、系统托盘通知、可选提示音（`winsound.Beep`，后台线程，不卡界面）。
- **同一天只提醒一次**，去重日期写入配置，重启后也不会重复提醒。
- 提醒时按当前关机配置说明后续动作：已注册则提示“电脑将在 60 秒后自动关机，取消请 Win+R 运行 `shutdown /a`”；未注册成功则明确提示“自动关机任务尚未注册成功”。

### 5. 每日定时关机
- 默认三个时间点：**10:00（跑操提醒后关机）、12:00、21:00**。10:00 由跑操关覆盖，定时关机列表默认放中午与晚上，均可增删改；界面实时预览“当前生效的关机时间”。
- 通过 Windows 任务计划程序注册每日任务：`schtasks /Create /TN 573Helper_Shutdown_HHMM /TR "shutdown.exe /s /f /t 60" /SC DAILY /ST HH:MM /F`。
- 任务由系统计划程序执行，**退出软件后依然生效**；只有关闭对应功能或修改时间时才删除/更新本软件自己的任务（只操作 `573Helper_Shutdown_` 前缀，不碰其他任务）。
- 注册失败（权限不足、被安全策略拦截等）会在日志、设置页状态区与托盘通知中明确说明原因，**不会让程序崩溃**。

### 6. 希沃展台照片自动归档
- 自动探测目录：`D:\EasiCameraPhoto`、`C:\EasiCameraPhoto`、`%USERPROFILE%\Pictures\展台照片`，也可在设置中手动选择。
- 优先使用 watchdog 监控（回调线程经 Qt 队列信号回到主线程），watchdog 不可用或线程停止时自动降级为定时轮询兜底。
- 新照片不会立即处理：等待约 1–2 秒并确认大小/修改时间稳定、非 0 字节后才归档，避免拿到只写了一半的文件；启动前已存在的照片不自动处理。
- 时间判定：文件名中的 `yyyyMMddHHmmss`（兼容 `_`、`-` 分隔）优先，否则取文件修改时间。
- 课程匹配：优先精确落在某节课的起止区间内；否则归到当天时间最近的一节；当天无课则归入“未匹配课程”。
- 归档路径：`归档根目录\YYYY-MM-DD\课程名\原文件名`（默认根目录 `%USERPROFILE%\Pictures\展台归档`），重名自动追加 `_1`、`_2`。
- 默认 `archive.dry_run = true`：只记录计划、不移动源文件，确认无误后在设置中关闭“试运行”再启用真实归档；运行时还会校验“归档根目录不能等于或位于展台照片目录内部”，防止循环监控。

### 7. U 盘插拔与照片导出
- 轮询检测可移动磁盘（`GetLogicalDrives` + `GetDriveTypeW`），新插入时弹窗询问是否创建导出文件夹并选择日期与课程；启动时已插着的 U 盘不打扰。
- 导出到 `<U 盘>\573Helper导出\YYYY-MM-DD\<课程名>\`，选择某天某节课后把该课程归档照片复制过去；界面显示该课程已归档照片数量与目标路径，重名自动加后缀。
- 托盘菜单“导出照片到 U 盘…”可随时手动打开同一对话框。

### 8. 过期缓存清理
- 清理展台照片目录中超过 N 天（默认 30 天）的图片；默认**关闭**，可在设置里启用。
- 支持 `dry_run` 试运行（默认开启），报告扫描数量、跳过项与候选删除列表；托盘“立即清理缓存…”与设置页按钮都先生成报告，真实删除前二次确认。
- 跳过非图片文件、跳过最近 1 小时内修改过的文件；逐个删除，单个失败只记录并继续，不中断整体清理。
- 支持每日定时（默认 22:30）或软件启动后执行，同一天只执行一次。

### 9. 设置窗口与系统托盘
- 设置窗口非模态，左侧 5 个分页：课表与作息、考试与高考、跑操与关机、展台与清理、悬浮窗；关闭窗口最小化到托盘，不退出程序。
- 托盘菜单：显示/隐藏悬浮窗、打开设置、重新加载课表、导出照片到 U 盘…、立即清理缓存…、退出；双击托盘图标打开设置。
- 单实例运行（`QLockFile`），重复启动会提示“573Helper 已在运行”；退出时保存配置并停止监控线程，**不会删除关机任务**。

---

## 三、快速开始

### 环境要求
- Windows 10/11，Python 3.10 及以上（开发验证使用 Python 3.13）
- 依赖见 `requirements.txt`：`PySide6`、`watchdog`、`openpyxl`（测试另需 `pytest`，图标脚本需 `Pillow`）

```bat
pip install -r requirements.txt
python main.py
```

首次运行会自动生成默认配置并打开设置窗口；可先用 `examples\` 中的示范文件在设置里导入体验：

| 文件 | 说明 |
| --- | --- |
| `examples\课程表_明细.xlsx` | Excel 明细表：星期 / 节次 / 课程名称 / 开始时间 / 结束时间 |
| `examples\课程表_矩阵.xlsx` | Excel 周矩阵：节次 + 时间列 + 星期列 |
| `examples\课程表.ics` | 标准 iCalendar 课表（每周重复事件） |
| `examples\课程表.json` | JSON 课表（`periods` + `courses`） |
| `examples\考试.csv` / `.json` / `.xlsx` | 考试名称 + 日期 |

> 示例文件可随时用 `python scripts/generate_examples.py` 重新生成。

### 命令行参数
| 参数 | 作用 |
| --- | --- |
| `--data-dir <目录>` | 使用指定目录作为数据目录（配置、日志、锁文件），便于测试或多套配置；等价于环境变量 `HELPER573_DATA_DIR` |
| `--version` | 打印版本号后退出 |

### 开机自启（可选）

在项目根目录运行 `autostart.bat`（双击默认安装），会在**当前用户**的启动文件夹创建快捷方式 `573Helper.lnk`，登录 Windows 后自动启动 573Helper。无需管理员权限，不修改注册表，也不影响其他用户。

```bat
autostart.bat                              :: 双击或直接运行：安装开机自启
autostart.bat install                      :: 安装/更新（优先用 dist\573Helper.exe，没有则回退 pythonw main.py）
autostart.bat install "D:\Apps\573Helper.exe"  :: 指定任意位置的 exe 作为自启目标（适合把 exe 拷到别处部署）
autostart.bat status                       :: 查看当前自启状态（快捷方式位置、目标、启动参数、工作目录）
autostart.bat uninstall                    :: 取消开机自启
```

- 默认目标：项目下的 `dist\573Helper.exe`；如果尚未打包且本机有 Python，则回退为 `pythonw.exe main.py`（无控制台窗口）。
- 快捷方式路径：`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\573Helper.lnk`（即 `shell:startup`），也可以在“任务管理器 → 启动应用”中看到并禁用。
- 若之后移动了 exe 或项目目录，请重新运行 `autostart.bat install <新路径>` 更新快捷方式。
- 可随时用 `autostart.bat uninstall` 取消自启，不影响软件本身的配置与已注册的关机任务。

### 数据与日志位置
| 内容 | 路径 |
| --- | --- |
| 配置 | `%APPDATA%\573Helper\config.json`（原子写入；损坏时自动备份为 `config.corrupt-时间.json` 并回退默认配置） |
| 日志 | `%APPDATA%\573Helper\logs\573Helper.log`（滚动日志，同时输出到 stderr） |
| 单实例锁 | `%APPDATA%\573Helper\573Helper.lock` |
| 默认归档根目录 | `%USERPROFILE%\Pictures\展台归档` |

---

## 四、项目结构与文件职责

```text
573Helper/
├─ main.py                         # 程序入口：参数解析、单实例锁、QApplication、图标/字体/样式、启动控制器
├─ 573Helper.spec                  # PyInstaller 打包配置（单文件窗口程序）
├─ build.bat                       # 一键打包脚本（安装依赖 → 生成图标 → PyInstaller）
├─ autostart.bat                   # 开机自启管理：install（默认）/ status / uninstall
├─ requirements.txt                # 运行与开发依赖
├─ pytest.ini                      # pytest 配置（testpaths=tests）
├─ README.md
├─ app/
│  ├─ __init__.py                  # 版本号与显示名
│  ├─ paths.py                     # 数据目录/配置/日志/锁文件、默认归档目录、希沃目录候选、资源路径
│  ├─ parsing.py                   # 文本归一化与各类解析：星期、节次（含中文数字）、时间、时间区间、日期、中文格式化
│  ├─ models.py                    # 内部统一模型：PeriodTime、Course、Exam（冻结 dataclass + 字典互转）
│  ├─ schedule.py                  # 课程状态：当前课程、下一节、星期标签、按时间匹配最近课程
│  ├─ countdowns.py                # 普通考试倒计时、高考倒计时（自动跨年、结束日校验）、导入摘要
│  ├─ config.py                    # 默认配置、容错归一化、原子读写、关机计划合并 effective_shutdown_plan、归档根解析
│  ├─ logging_setup.py             # 日志初始化（滚动文件 + stderr，统一 logger 名 helper573）
│  ├─ task_scheduler.py            # Windows 任务计划程序封装（ShutdownTaskManager.sync）
│  ├─ controller.py                # 应用控制器：托盘、定时器、跑操/清理检查、照片监控接线、U 盘提示、设置保存、任务同步、退出
│  ├─ importers/
│  │  ├─ common.py                 # ImportFailure、ImportData 数据类、多编码文本读取
│  │  ├─ ics_import.py             # ICS 解析（折行、RRULE、时区、跳过 VALARM、未匹配时间分配节次）
│  │  ├─ schedule_import.py        # 课表导入分发：Excel 明细/矩阵、JSON、ICS（kind 可强制指定）
│  │  └─ exam_import.py            # 考试导入分发：CSV（自动分隔符）、JSON、Excel
│  ├─ automation/
│  │  ├─ photo_archive.py          # 照片时间解析、课程匹配、归档/试运行、重名处理、U 盘导出、归档目录查询
│  │  ├─ cache_cleaner.py          # 过期图片清理（试运行/真实删除、跳过规则、统计结果）
│  │  ├─ directory_monitor.py      # 目录监控（watchdog 优先、轮询兜底、写入稳定检查、信号回主线程）
│  │  └─ usb_monitor.py            # 可移动磁盘轮询检测（插入/移除信号）
│  └─ ui/
│     ├─ theme.py                  # 全局 QSS 样式表（Fusion 浅色卡片风）
│     ├─ icons.py                  # 程序图标（运行时 QPainter 绘制，不依赖外部文件）
│     ├─ common.py                 # 通用按钮、结果列表对话框、确认框、清理报告格式化、文本省略
│     ├─ overlay.py                # 右上角悬浮窗（刷新逻辑、跑操高亮横幅、位置与外观、置顶不抢焦点）
│     ├─ settings_dialog.py        # 设置窗口（5 个分页：课表/考试/跑操关机/展台清理/悬浮窗）
│     └─ usb_export_dialog.py      # U 盘导对话框（选 U 盘、日期、课程，预览照片并导出）
├─ assets/                         # app.ico / app.png（脚本生成，用于 exe 图标）
├─ docs/                           # 界面预览图
├─ examples/                       # 示范课表与考试文件
├─ scripts/
│  ├─ generate_examples.py         # 生成 examples/ 示范文件
│  ├─ make_icon.py                 # 生成 assets/ 图标
│  ├─ render_previews.py           # 渲染 docs/ 界面预览图
│  ├─ autostart.ps1                # 开机自启实现：在启动文件夹创建/删除 573Helper.lnk（由 autostart.bat 调用）
│  └─ smoke_e2e.py                 # 端到端冒烟：真实启动 main.py，验证悬浮窗/归档/退出
└─ tests/
   ├─ conftest.py                  # 离屏平台配置、qapp fixture、wait_until
   ├─ test_core.py                 # 解析、模型、课程状态、倒计时、配置、关机计划
   ├─ test_importers.py            # 课表（Excel/ICS/JSON）与考试（CSV/JSON/Excel）导入
   ├─ test_task_scheduler.py       # 关机任务同步（FakeSchtasks 模拟，不触碰真实系统任务）
   ├─ test_automation.py           # 照片归档、U 盘导出、清理、监控（轮询与 watchdog）、U 盘检测
   └─ test_ui.py                   # 悬浮窗、设置窗口、U 盘导出对话框、控制器逻辑
```

### 架构分层

```text
┌───────────────────────────── 界面层 app/ui ─────────────────────────────┐
│ OverlayWindow（悬浮窗）  SettingsDialog（设置 5 页）  USBExportDialog     │
└───────────────▲───────────────────────────────▲─────────────────────────┘
                │ 信号/方法调用                  │
┌───────────────┴──────── 应用控制器 controller.py ───────────────────────┐
│ 托盘菜单 · 整分钟刷新 · 5 秒 tick（跑操/每日清理）· 设置保存 · 任务同步   │
│ 照片监控接线 · U 盘插入提示 · 重新加载课表 · 退出保存                     │
└───▲───────────────▲─────────────────▲──────────────────▲───────────────┘
    │               │                 │                  │
┌───┴─────┐  ┌──────┴──────┐  ┌───────┴───────┐  ┌───────┴────────┐
│ 领域逻辑 │  │  导入器      │  │ 自动化         │  │ Windows 集成   │
│ models   │  │ importers/*  │  │ photo_archive │  │ task_scheduler │
│ schedule │  │ (Excel/ICS/  │  │ cache_cleaner │  │ (schtasks)     │
│ countdown│  │  JSON/CSV)   │  │ directory_mo. │  │ usb_monitor    │
│ config   │  │              │  │ usb_monitor   │  │                │
└──────────┘  └──────┬───────┘  └───────────────┘  └────────────────┘
                     └──────────── app/config.py（唯一配置事实来源）──────┘
```

- **配置是唯一事实来源**：默认值集中在 `config.default_config()`，所有模块从配置读取参数，业务代码不写死路径、时间与年份。
- **界面与逻辑解耦**：归档、清理、导入、关机计划计算都是纯 Python 模块，可以在没有界面的情况下单独测试；界面只负责收集输入与展示结果。
- **线程模型**：监控回调在 watchdog 线程触发，经 `Signal(QueuedConnection)` 回到主线程后再操作界面和文件；声音提示在后台线程播放，避免阻塞事件循环。
- **容错优先**：导入逐行收集错误；清理/归档先试运行再真实操作；任务计划同步永远不抛异常而是返回逐项失败原因；托盘不可用时退化为弹窗提示。

---

## 五、文件格式说明

### 课表导入
- **Excel 明细表**：表头行（前 15 行内自动识别）含 `星期 / 节次 / 课程(名称) / 开始时间 / 结束时间`（支持常见别名，如“周几”“节”“开始”“结束”）。开始、结束两列都为空的行视为作息表；只有开始时间时可用 `08:00-08:45` 区间写法。
- **Excel 周矩阵**：表头含至少两个不同星期列（如“星期一 … 星期五”），左侧有 `节次`、`开始时间`、`结束时间`（或“时间”列写 `08:00-08:45`）。单元格为空、`-`、`—`、`/`、`无` 视为无课。多个工作表会依次尝试，优先采用含课程的。
- **ICS**：解析 `VEVENT` 的 `SUMMARY / DTSTART / DTEND / RRULE`（`FREQ=WEEKLY`、`BYDAY`、`UNTIL`），支持折行与 `TZID`/UTC 转本地时间，跳过 `VALARM`、`CANCELLED` 与 `RECURRENCE-ID` 覆盖事件。单次事件按开始日星期导入并给出警告；时间未能匹配已有作息表时，按钟点顺序自动分配新节次并警告。
- **JSON**：根可以是对象或数组：
  ```json
  {
    "periods": [{"period": 1, "start": "08:00", "end": "08:45"}],
    "courses": [{"weekday": 1, "period": 1, "name": "语文", "start": "08:00", "end": "08:45"}]
  }
  ```
  兼容字段别名：`weekday/星期/周几/day`、`period/节次/节/节`、`name/课程/课程名/课程名称/course`、`start/开始时间/开始`、`end/结束时间/结束`；顶层 `periods` 优先于课程里的显式时间（不一致时给出警告）。
- 时间支持 `8:00`、`08:00`、`8点30分`、`1430` 等写法；节次支持阿拉伯数字与中文数字（如 `第十二节`）。导入至少需要一门有效课程，否则报错并说明原因。

### 考试导入
- **CSV**：自动识别 `,`、`;`、`\t` 分隔符与 UTF-8/GB18030 编码；表头需包含名称列（`name/考试名称/名称/考试/exam/examname`）与日期列（`date/考试日期/日期/时间/examdate`）。
- **JSON**：数组或 `{"exams": [{"name": "...", "date": "2027-01-18"}]}`。
- **Excel**：前 10 行内找表头，逐行读取；错误会指出“工作表‘x’第 N 行：…”。
- 日期支持 `2027-01-18`、`2027/1/18`、`2027.1.18`、`2027年1月18日` 等写法。导入结果自动去重合并并提示，全部过期时会告知“没有可用的未来考试”并保留原列表。

---

## 六、分阶段实现与验证方法

项目按四个阶段推进，每个阶段都附带可运行的验证方式（所有测试使用离屏 Qt 平台，不会弹窗、不会触碰真实系统任务）。

### 阶段一：核心领域与配置
**内容**：`parsing.py`、`models.py`、`schedule.py`、`countdowns.py`、`config.py`、`paths.py`、`logging_setup.py`
**验证**：

```bat
python -m pytest tests/test_core.py -q
```
覆盖：时间/节次/星期/日期解析、内部模型容错、当前课程与跨天下一节、普通考试与高考倒计时（含结束日校验、闰年、“高考进行中”、自动跨年）、配置归一化与损坏回退、关机计划合并（跑操关机覆盖 10:00）。

### 阶段二：导入器与任务计划
**内容**：`importers/*`（Excel 明细/矩阵、ICS、JSON、考试 CSV/JSON/Excel）、`task_scheduler.py`
**验证**：

```bat
python -m pytest tests/test_importers.py tests/test_task_scheduler.py -q
```
覆盖：四种课表来源与三种考试来源的正常/错误/空文件路径、逐行错误提示、ICS 折行与未匹配时间分配、关机任务创建/更新/删除（只删除 `573Helper_Shutdown_` 前缀）、失败逐项收集、非 Windows 与 schtasks 被拦截时的明确报错。

也可以用示例文件快速自检：
```bat
python -c "from app.importers.schedule_import import load_schedule_file; d=load_schedule_file('examples/课程表_明细.xlsx'); print(len(d.courses), len(d.errors))"
```

### 阶段三：自动化能力
**内容**：`automation/photo_archive.py`、`cache_cleaner.py`、`directory_monitor.py`、`usb_monitor.py`
**验证**：

```bat
python -m pytest tests/test_automation.py -q
```
覆盖：照片时间解析（文件名优先、mtime 回退）、课程匹配（区间内 / 最近一节 / 当天无课）、归档与试运行、重名追加、非法目录名清理、清理的跳过规则（非图片、未过期、最近 1 小时）与 dry-run、watchdog 与轮询监控的稳定性检查、U 盘导出与可移动磁盘检测。

### 阶段四：界面、控制器与交付
**内容**：`ui/*`（悬浮窗、设置窗口、导出对话框、主题、图标）、`controller.py`、`main.py`、`scripts/`、`examples/`、`assets/`
**验证**：

```bat
python -m pytest tests/test_ui.py -q
python scripts/smoke_e2e.py
python scripts\render_previews.py
```
- `tests/test_ui.py`：悬浮窗各状态文案、字号/透明度/位置、跑操横幅自动收起、设置窗口读写与校验（如归档目录不能在展台目录内时阻止保存）、U 盘导出对话框、控制器跑操提醒每天一次与持久化。
- `scripts/smoke_e2e.py`：真实启动 `main.py`（临时数据目录、关闭关机功能），验证进程存活、悬浮窗置顶且不进任务栏/不抢焦点、watchdog 发现新照片并按课程真实归档、正常退出后配置仍完整可读。**不会注册任何关机任务**。
- `scripts/render_previews.py`：以真实 Windows 平台插件渲染 `docs/` 下的预览图（需要本机有中文字体）。

### 全量测试
```bat
python -m pytest
```
当前共 149 项测试，全部通过。

---

## 七、PyInstaller 打包

### 方式 A：一键脚本
```bat
build.bat
```
脚本会安装依赖、检查/安装 PyInstaller、重新生成图标，并按 `573Helper.spec` 打包；成功后生成 `dist\573Helper.exe`（单文件、无控制台窗口）。

### 方式 B：手动命令
```bat
pip install -r requirements.txt
pip install pyinstaller
python scripts\make_icon.py
python -m PyInstaller --noconfirm --clean 573Helper.spec
```

### 打包要点说明
- 入口 `main.py`，`console=False` 生成窗口程序，`icon=assets/app.ico`。
- `hiddenimports` 显式加入 watchdog 的 Windows 观察器实现与 openpyxl 读写器子模块，避免运行时 `ImportError`。
- 排除 `tkinter`、`pytest`、`PIL` 等用不到的模块以减小体积（图标在运行时由 `app/ui/icons.py` 用 QPainter 绘制，不依赖 Pillow）。
- 运行时数据（配置、日志）始终写在 `%APPDATA%\573Helper`，**不写入 exe 所在目录**，因此 exe 可放在任意位置或只读目录。
- 常见问题：
  - 首次启动若被杀毒软件拦截，请将 `573Helper.exe` 加入信任；单文件程序启动时会解压到临时目录，首次启动稍慢属正常现象。
  - 若需在无网络环境部署，请在联网机器上打包后直接拷贝 `dist\573Helper.exe` 即可，无需目标机安装 Python。
  - 需要以管理员身份运行才能注册关机任务的环境：请右键“以管理员身份运行”，或在任务计划程序中确认当前账户有创建任务的权限。

---

## 八、安全、容错与已知限制

- **路径与权限**：所有文件操作（导入、保存配置、移动/删除照片、导出 U 盘）均捕获 `OSError` 并在日志与界面中给出具体原因；单个文件失败不会中断批处理。
- **归档与清理先试运行**：两项功能默认 `dry_run = true`；真实执行前界面会二次确认，并展示将要处理的文件列表。
- **防止误删**：清理只处理展台照片目录内的图片文件，跳过非图片与最近 1 小时修改的文件；归档运行时校验归档目录不在展台目录内部。
- **任务计划安全**：只创建/删除 `573Helper_Shutdown_` 前缀的任务；退出软件不删除任务；关闭定时关机或修改时间时同步更新。
- **已知限制**：
  - 关机任务依赖 `schtasks.exe`，在受安全策略限制或权限不足的账户下会注册失败；程序会明确提示失败原因并继续运行，此时跑操提醒中的文案会变为“自动关机任务尚未注册成功”。
  - 启动前已存在于展台目录的照片按设计不自动归档；启动后新写入的图片才会被处理。历史照片可在设置 →“展台与清理”页点击“扫描现有图片并归档…”手动处理（同样支持先试运行）。
  - 开机自启由 `autostart.bat` 通过当前用户“启动”文件夹快捷方式实现，**用户登录 Windows 后**自动运行；如需在未登录时也运行，请改用任务计划程序并勾选“不管用户是否登录都要运行”。
  - Excel 只支持 `.xlsx`；旧版 `.xls` 会在导入时明确提示另存为 `.xlsx`。
  - ICS 中 `FREQ=WEEKLY` 以外的重复规则（如每天、每月）会明确报错，不会静默忽略。

---

## 九、开发与测试

```bat
python -m pytest                  # 全量测试（离屏 Qt，约 45 秒）
python -m pytest tests/test_core.py -q
python scripts\smoke_e2e.py       # 真实启动冒烟（约 6 秒）
```
- `tests/conftest.py` 设置 `QT_QPA_PLATFORM=offscreen`，所有界面测试在离屏平台运行；`render_previews.py` 与 `smoke_e2e.py` 使用真实平台插件。
- 关键逻辑均有中文注释；可调参数（默认时间、节次、阈值、颜色样式）集中在 `config.py` 或对应模块顶部常量中。
