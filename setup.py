# 打包脚本：pip install -e . 时读取这里的信息
from setuptools import setup, find_packages

setup(
    name="finchirp",                       # 发行包名
    version="0.1.0",
    description="The simplest coding agent: a tiny CLI in one small package",
    packages=find_packages(),              # 自动找到 finchirp/ 包
    install_requires=["requests"],         # 运行期唯一的外部依赖
    python_requires=">=3.8",
    # 安装后在 PATH 里生成 finchirp 命令，调用 finchirp.cli.main()
    entry_points={"console_scripts": ["finchirp=finchirp.cli:main"]},
)
