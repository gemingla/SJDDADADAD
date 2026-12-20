# -*- coding: utf-8 -*-
"""
打包独立桌面版 exe —— 用 PyInstaller 生成单文件窗口程序。

用法（在仓库根目录）：
    python build_desktop.py

产物：
    dist/SJDDADADAD.exe

说明：
    * 窗口程序读取 %APPDATA%\\ETS 下 E听说 已下载的资源包，离线运行
    * 首次启动会从本地资源包自动建库（data/bank.db，放在 exe 同目录）
    * 自动跟题依赖 E听说 客户端开放的 CDP 端口（127.0.0.1:10086）
"""
from __future__ import annotations

import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))

# 排除与本程序无关的大依赖，避免 PyInstaller 分析卡住 / exe 体积膨胀
EXCLUDES = [
    "PyQt5", "PyQt6", "PySide2", "PySide6",
    "pandas", "numpy", "matplotlib", "scipy", "cv2", "zmq",
    "lark", "rich", "orjson", "IPython", "jupyter", "notebook",
    "pytesseract", "PIL",
    "sklearn", "torch", "tensorflow", "openai",
    "openpyxl", "docx", "pptx",
]


def main() -> int:
    cmd = [
        sys.executable, "-X", "utf8", "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onefile", "--windowed",
        "--uac-admin",
        "--name", "SJDDADADAD",
        "--icon", os.path.join(HERE, "packaging_icon.ico"),
        "--distpath", os.path.join(HERE, "dist"),
        "--workpath", os.path.join(HERE, "build"),
        "--specpath", HERE,
        "--log-level", "WARN",
    ]
    for m in EXCLUDES:
        cmd += ["--exclude-module", m]
    cmd.append(os.path.join(HERE, "desk.py"))

    print("PyInstaller 打包中…")
    r = subprocess.run(cmd, cwd=HERE)
    if r.returncode != 0:
        print("打包失败")
        return r.returncode
    out = os.path.join(HERE, "dist", "SJDDADADAD.exe")
    print("✓ 产物:", out, f"({os.path.getsize(out) / 1024 / 1024:.1f} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
