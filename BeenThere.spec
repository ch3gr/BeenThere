"""Build the standalone Windows app with the map and its offline assets."""
from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)

name = "BeenThere"
version = VSVersionInfo(
    ffi=FixedFileInfo(filevers=(1, 0, 0, 0), prodvers=(1, 0, 0, 0)),
    kids=[
        StringFileInfo([StringTable("040904B0", [
            StringStruct("FileDescription", name),
            StringStruct("InternalName", name),
            StringStruct("OriginalFilename", name + ".exe"),
            StringStruct("ProductName", name),
            StringStruct("FileVersion", "1.0"),
            StringStruct("ProductVersion", "1.0"),
        ])]),
        VarFileInfo([VarStruct("Translation", [1033, 1200])]),
    ],
)

app = Analysis(
    ["main.py"],
    datas=[("desktop/style.qss", "desktop"), ("desktop/assets/*.gz", "desktop/assets")],
    # ijson selects the backend at runtime.
    hiddenimports=["ijson.backends.yajl2_c", "ijson.backends.python"],
)
exe = EXE(
    PYZ(app.pure), app.scripts, app.binaries, app.datas, [],
    name=name, version=version, console=False, upx=False,
)
