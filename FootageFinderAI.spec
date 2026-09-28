# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec cho Footage Finder AI (onedir).

- assets/examples bundle vào _internal (resolve qua sys._MEIPASS).
- QtWebEngine cần cho browser Envato nhúng.
- aria2c.exe KHÔNG bundle ở đây; build script copy cạnh .exe sau khi build
  vì app tìm nó ở portable_root()/bin/aria2c.exe (cạnh exe, ngoài _internal).
"""

import os

BASE = os.path.abspath(SPECPATH)

a = Analysis(
    [os.path.join(BASE, 'main.py')],
    pathex=[BASE],
    binaries=[],
    datas=[
        (os.path.join(BASE, 'assets'), 'assets'),
        (os.path.join(BASE, 'examples'), 'examples'),
    ],
    hiddenimports=[
        'PySide6.QtWebEngineCore',
        'PySide6.QtWebEngineWidgets',
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='FootageFinderAI',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[os.path.join(BASE, 'assets', 'icons', 'app_icon.ico')],
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='FootageFinderAI',
)
