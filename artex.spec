# 단일 실행 파일 빌드: uv run pyinstaller --noconfirm --clean artex.spec
# 결과물은 dist/artex (Windows는 dist/artex.exe). 빌드한 OS와 CPU에서만 동작한다.
from PyInstaller.utils.hooks import copy_metadata

a = Analysis(
    ["src/artex_cli/__main__.py"],
    pathex=["src"],
    # --version이 읽는 패키지 메타데이터
    datas=copy_metadata("artex-cli"),
    excludes=["tkinter", "unittest", "pydoc", "sqlite3", "pytest"],
)
# 빌드한 PC의 폴더 경로가 들어 있는 파일은 뺀다.
a.datas = [d for d in a.datas if not d[0].endswith("direct_url.json")]
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="artex",
    console=True,
    upx=False,
)
