# -*- coding: utf-8 -*-
"""
重邮校园网自动登录 —— 图形界面启动器
双击这个文件就行（.pyw 不会弹黑框）。

带参数时透传给命令行入口，例如：
  pythonw 校园网助手.pyw --watch
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import cqupt_login  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cqupt_login.main())
    sys.exit(cqupt_login.run_gui())
