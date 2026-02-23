Set objShell = CreateObject("WScript.Shell")
scriptPath = "D:\work\RemoteRestart\remote_restart_gui.py"
objShell.Run "python """ & scriptPath & """", 0, False
