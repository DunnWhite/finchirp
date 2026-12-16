# 让 `python -m finchirp` 能直接运行，效果等同命令行的 `finchirp`
from .cli import main

if __name__ == "__main__":
    main()
