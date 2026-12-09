"""PyInstaller 入口：以模块方式启动 app.main。

直接把 app/main.py 当入口脚本跑会丢掉包上下文（相对导入失败），
所以 exe 的入口是这个文件，它再调 app.main.main()。
源码运行时仍用 python -m app.main。
"""
from app.main import main

if __name__ == "__main__":
    main()
