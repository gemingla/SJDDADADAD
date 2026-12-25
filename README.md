# SJDDADADAD

> E听说（ETS100）本机自用答案工具 —— 离线题库 + 自动跟题 + CDP 精确识别题型

本项目是从 [Fuck_ets100](https://github.com/laststudio/Fuck_ets100) 的思路出发、完全重写的本地版本。去掉原项目的会员校验和云端后端依赖，改为读取 E听说 客户端**自己下载的本地资源包**，纯本机、不联网、不修改官方客户端。

## 核心特性

- **离线题库**：直接解析 `%APPDATA%\ETS\<set_id>\content_<id>\content.json`，覆盖 6 种 `structure_type`（`collector.read` / `word` / `choose` / `dialogue` / `picture` / `fill`）
- **CDP 跟题**：通过 E听说 开放的 CDP 端口读取页面路由和 DOM，精确判断当前题型和小题，自动切换显示的答案（~100ms，不受窗口遮挡影响）
- **本地题库 + 自动跟题**：桌面程序 0.5 秒轮询 E听说 进程，检测到打开就自动启动
- **网页端**：液态玻璃风格的答案查看器，支持待完成/已完成/全部作业分类
- **快速清理**：单题跟读作业的一键评分改写（详见 `reports/`）
- **词汇训练支持 + 一键完成**：支持 `first_column_id=127`（`VocabularyModule`）的词汇训练作业（不走本地 ZIP，直接 `g/homework/struct` 取题和答案）；网页端「一键完成」通过 `g/homework/score-sync` 按官方参数提交所有答案并回读分数，无需麦克风
- **常驻守护**：开机自启、进程守护、原子写入状态

## 📦 独立桌面版（免安装 exe）

从 [Releases](https://github.com/gemingla/SJDDADADAD/releases) 下载 `SJDDADADAD.exe`，双击即可运行——**不需要 Python，不需要登录，不用装任何东西**。

- 单文件可执行（约 11 MB），内嵌读取 E听说 进程内存（每 0.5 秒）定位当前题，从本地资源包取答案显示
- **由使用者自己启动**：双击 exe 后它会提示管理员权限（读 E听说 内存需要），不会随 E听说 自动启动
- **极简纯内存跟题**：没有本地题库（不建 `bank.db`、不建作业列表、不支持搜索、运行不写磁盘），也没有一键完成——窗口只做「当前题 → 答案」这一件事
- 纯离线跟题：不联网、不占会话、与 E听说 客户端共存（词汇「一键完成」只在网页端提供）

自己打包：

```powershell
pip install pyinstaller
python build_desktop.py        # 产物：dist/SJDDADADAD.exe
```

## 快速开始

### 环境

- Windows 10/11
- Python 3.10+（项目使用 `requests`、`pytesseract`、`PIL` 等，用 `pip install -r requirements.txt` 安装）
- 已安装并登录 E听说 PC 客户端，且已下载至少一份作业

### 启动

```powershell
# 方式一：双击桌面「网页端.bat」——启动服务并打开浏览器
# 方式二：命令行
python -X utf8 app.py          # Web 服务 http://127.0.0.1:8770
python -X utf8 desk.py         # 桌面跟题窗口
python -X utf8 watcher.py      # 常驻守护（可选）
```

开机自启：`python -X utf8 autostart.py install`

### 使用

1. 在 E听说 里打开任意一份作业（让客户端下载资源包）
2. FeLocal 网页端会自动列出作业，点开查看答案
3. 桌面窗口会跟随 E听说 的题型切换自动显示对应答案

## 项目结构

```
app.py              HTTP 服务（127.0.0.1:8770）
desk.py             Tkinter 桌面跟题窗口
overlay.py          悬浮窗（可选）
watcher.py          进程守护
autostart.py        开机自启安装器
felocal/
  protocol.py       ETS100 云端协议（grlx 签名/登录/作业列表/ZIP解密）
  localpack.py      本地资源包解析与当前题判定
  parser.py         structure_type → 题目/答案
  cdp.py            极简 WebSocket/CDP 客户端
  etlive.py         CDP 实时题型与小题识别
  autoclear.py      快速清理（单题评分改写）
  vocab.py          词汇训练作业解析 + 一键完成（score-sync）
  localbank.py      从本地资源包离线建库（独立版首次启动用）
  ...
build_desktop.py    打包独立桌面版 exe（PyInstaller）
web/index.html      网页端（液态玻璃）
docs/               从 Fuck_ets100 公开文档整理的协议说明
reports/            逆向研究报告（脱敏）
```

## 逆向研究

本项目的技术路线来自对 E听说 客户端的系统性逆向，全部过程记录（已脱敏）都在这个仓库里。

### 协议与解析（`docs/`）

这些是 [Fuck_ets100](https://github.com/laststudio/Fuck_ets100) 公开的技术文档，也是本项目协议层的实现依据：

| 文档 | 内容 |
|------|------|
| `docs/API_DOC.md` | 云端 API 完整协议：grlx 签名算法（`MD5("grlx" + ts + base64(json) + SECRET)`）、登录/设备绑定、`/m/ecard/list`、`/g/homework/list`、CDN ZIP 下载、尾部 336 字节生成 64 位解压密码 |
| `docs/ets100答案解析方法.md` | 6 种 `structure_type` 的答案提取规则（`collector.role` / `3q5a` / `choose` / `fill` / `picture` / `dialogue` / `read`），按地区（广东/北京、初中/高中）分发 |
| `docs/本地模式读取逻辑.md` | 本地 `resource/` 目录结构、按修改时间分组（≤3 秒同组）、`res.json` 模板顺序判定、`sectionData.fileName` 兜底 |
| `docs/云端模式逻辑文档.md` | 云端登录 → 作业列表 → ZIP 下载解密 → 解析答案的完整时序 |
| `docs/畅言网页登录.md` | 企业账号网页登录、`checkLogin` 拦截、`/user/login-zt` 换 token |

### 实测逆向报告（`reports/`）

这些是我们**实际动手实验**的结论，包含所有排除项和失败记录：

| 报告 | 核心结论 |
|------|----------|
| `reports/report_line1.md` | `soundhelper/convertfile` 是死代码——线上 bundle 零命中，9 组参数实测全部失败；真正的 spx 由 `soundhelper/record` 录音时同步生成 |
| `reports/report_line2.md` | `.mp3.spx` 是 E听说私有加密封装（179 样本无 OggS 魔数、熵 7.95、固定头段）；真实编码器在 `D:\ETS\plugins\soundhelper\soundhelper.pln`（导出 `sndConvertfile` / `PcmToSpx`），ffmpeg 造不出来 |
| `reports/report_line3.md` | 重评链路：`ossEvaluateUploadStsToken` 拿 STS → HmacSHA1 生成 policy/signature → 上传 mp3/spx/xml → `/m/audio/sync-v2` 写分；签名由原生 `EtsHelper.encode_api_body_v2` 完成，bundle 无密钥 |
| `reports/report_line4.md` | `is_rejected=true` 触发条件：`except_info=28676`（Nonsense）为云端硬判定，客户端 `pc_accept_reject_score` 只改展示不改 XML，无下发开关 |
| `reports/is_tmp_final.md` | 多题作业写分被合并为临时练习（`is_tmp=1`）的最终定论：8 轮排除（entity 格式 / set_id / item_code / order / column / 时间节奏 / 原生 spx 文件），结论是服务端按提交会话判定，纯 API 无法复刻 |
| `reports/is_tmp_round1.md` / `is_tmp_round5.md` | 分轮实验记录与签名前劫持（presign hook）方案 |

### 关键发现速览

1. **题型识别的根本方法**：E听说 开放 CDP 端口 `127.0.0.1:10086`，直接读 `location.hash` 和 DOM——比 OCR 菜单、比内存 `entity_id` 都准（`entity_id` 实测 70 秒不变，是 set 的首包，不代表当前题）
2. **所谓"加密"其实是 protobuf**：ISE 评分走 `wss://oe-pub.eduaiplat.com/ws/v2/ise`，数据是标准 protobuf；单题评分改写走 `score-pair`（从服务器 score 记录拿 entity/item 配对）即可
3. **音频是私有加密的**：`.spx` 不是标准 Speex，是引擎私有封装；原项目把自动完成放在私有后端，就是要在服务端复刻完整做题会话
4. **多题语音是硬边界**：公开项目和本仓库实测都表明，多题语音满分必须走真实做题流程（含真人录音），纯 API 写分会被服务端判临时练习合并

## 说明

- 本项目仅供**个人学习、离线查阅自己账号下的作业答案**使用
- 不提供、不鼓励任何形式的考试作弊
- 所有账号/token/密码均需用户自己配置，仓库不含任何真实凭据
- 与科大讯飞官方无任何关联

## 致谢

- [Fuck_ets100](https://github.com/laststudio/Fuck_ets100) —— 原始思路与云端协议文档
- [ETS_Auto](https://github.com/yigenhuobah/ETS_Auto) —— CDP 自动化的参考思路
