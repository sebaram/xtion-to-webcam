$ErrorActionPreference = 'Continue'
net stop frameservermonitor 2>&1
net stop frameserver /y 2>&1
"services stopped - reading trace"
type "C:\dev\xtion-to-webcam\driver\mfsource.log" 2>&1
