Set fso = CreateObject("Scripting.FileSystemObject")
ScriptDir = fso.GetParentFolderName(WScript.ScriptFullName)
root = ScriptDir & "\"
Set sh = CreateObject("WScript.Shell")
Set env = sh.Environment("Process")
env("PATH") = root & "tools\ffmpeg;" & root & ".python;" & root & ".python\Scripts;" & root & ".python\Lib\site-packages\nvidia\cublas\bin;" & root & ".python\Lib\site-packages\nvidia\cudnn\bin;" & env("PATH")
env("PYTHONIOENCODING") = "utf-8"
env("QT_AUTO_SCREEN_SCALE_FACTOR") = "1"
sh.CurrentDirectory = root
sh.Run """" & root & ".python\pythonw.exe"" -X utf8 """ & root & "app\main.py""", 1, False
