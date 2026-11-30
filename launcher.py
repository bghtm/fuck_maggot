"""PyInstaller 的入口：打包成 exe 后双击只出托盘图标，没有控制台窗口。

源码运行等价于：
    python -m fuck_maggot desktop
"""

from fuck_maggot.desktop import main

if __name__ == "__main__":
    raise SystemExit(main())
