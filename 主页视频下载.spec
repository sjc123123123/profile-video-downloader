# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all
import shutil

datas = [('kuaishou_video_detail.graphql', '.')]
playwright_data, playwright_bins, playwright_hidden = collect_all('playwright')
datas += playwright_data
binaries = playwright_bins
for tool in ('ffmpeg', 'ffprobe'):
    executable = shutil.which(tool)
    if executable:
        binaries.append((executable, '.'))
hiddenimports = playwright_hidden + ['abogus', 'xbogus', 'browser', 'config', 'curl_cffi']
hiddenimports += ['yt_dlp', 'tiktok_core']

a = Analysis(['app.py'], pathex=['.'], binaries=binaries, datas=datas,
             hiddenimports=hiddenimports, hookspath=[], hooksconfig={},
             runtime_hooks=[], excludes=['pymysql', 'db_cookie', 'openpyxl'],
             noarchive=False, optimize=0)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name='主页视频下载',
          debug=False, bootloader_ignore_signals=False, strip=False, upx=False,
          console=False, disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False,
               name='主页视频下载')
