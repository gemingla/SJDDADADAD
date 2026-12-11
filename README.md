# SJDDADADAD

> E听说（ETS100）本机自用答案工具 —— 离线题库 + 自动跟题 + CDP 精确识别题型

本项目是从 [Fuck_ets100](https://github.com/laststudio/Fuck_ets100) 的思路出发、完全重写的本地版本。去掉原项目的会员校验和云端后端依赖，改为读取 E听说 客户端**自己下载的本地资源包**，纯本机、不联网、不修改官方客户端。

## 核心特性

- **离线题库**：直接解析 `%APPDATA%\ETS\<set_id>\content_<id>\content.json`，覆盖 6 种 `structure_type`（`collector.read` / `word` / `choose` / `dialogue` / `picture` / `fill`）
- **CDP 跟题**：通过 E听说 开放的 CDP 端口读取页面路由和 DOM，精确判断当前题型和小题，自动切换显示的答案（~100ms，不受窗口遮挡影响）
- **本地题库 + 自动跟题**：桌面程序 0.5 秒轮询 E听说 进程，检测到打开就自动启动
- **网页端**：液态玻璃风格的答案查看器，支持待完成/已完成/全部作业分类
- **快速清理**：单题跟读作业的一键评分改写（详见 `reports/`）
- **常驻守护**：开机自启、进程守护、原子写入状态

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
  ...
web/index.html      网页端（液态玻璃）
docs/               从 Fuck_ets100 公开文档整理的协议说明
reports/            逆向研究报告（脱敏）
```

## 说明

- 本项目仅供**个人学习、离线查阅自己账号下的作业答案**使用
- 不提供、不鼓励任何形式的考试作弊
- 所有账号/token/密码均需用户自己配置，仓库不含任何真实凭据
- 与科大讯飞官方无任何关联

## 致谢

- [Fuck_ets100](https://github.com/laststudio/Fuck_ets100) —— 原始思路与云端协议文档
- [ETS_Auto](https://github.com/yigenhuobah/ETS_Auto) —— CDP 自动化的参考思路
