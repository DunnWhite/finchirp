from setuptools import setup, find_packages

setup(
    name="finchirp",
    version="0.1.0",
    description="The simplest coding agent: a tiny CLI in one small package",
    packages=find_packages(),
    install_requires=["requests"],
    python_requires=">=3.8",
    entry_points={"console_scripts": ["finchirp=finchirp.cli:main"]},
)
