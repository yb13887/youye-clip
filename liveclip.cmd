@echo off
setlocal
set "ROOT=%~dp0"
set "PATH=%ROOT%tools\ffmpeg;%ROOT%.python;%ROOT%.python\Scripts;%ROOT%.python\Lib\site-packages\nvidia\cublas\bin;%ROOT%.python\Lib\site-packages\nvidia\cudnn\bin;%PATH%"
set "PYTHONIOENCODING=utf-8"
set "QT_AUTO_SCREEN_SCALE_FACTOR=1"
start "" "%ROOT%.python\pythonw.exe" -X utf8 "%ROOT%app\main.py"
