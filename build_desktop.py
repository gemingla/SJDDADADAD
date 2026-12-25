# -*- coding: utf-8 -*-
"""
打包独立桌面版 exe —— 用 PyInstaller 生成单文件窗口程序。

用法（在仓库根目录）：
    python build_desktop.py

产物：
    dist/SJDDADADAD.exe

说明：
    * 纯内存跟题：读取 E听说 进程内存定位当前题，从本地资源包显示答案
    * 不建本地题库、不联网、不带一键完成；需管理员权限读内存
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
    # 精简版桌面只跟题：排除题库/联网/词汇一键完成模块（网页端保留）
    "bank", "localbank", "vocab", "service", "protocol", "autoclear",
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
