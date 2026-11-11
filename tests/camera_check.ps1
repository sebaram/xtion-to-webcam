# Manual end-to-end check of the Windows camera through WinRT MediaCapture (the
# Windows Camera app's API). Needs the tray app running and a Xtion connected.
#   powershell -File tests\camera_check.ps1 [-Width 1280 -Height 720] [-Like '*Xtion Camera 2*']
# Windows PowerShell 5.1 (powershell.exe), not pwsh: it needs the WinRT projection.
param([string]$Out = "$env:TEMP\xtion_check.jpg", [string]$Like = '*Xtion*', [int]$Width = 0, [int]$Height = 0)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$m = [System.WindowsRuntimeSystemExtensions].GetMethods()
$asTaskOp = ($m | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskAct = ($m | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function AwaitOp($op, $type) { $t = $asTaskOp.MakeGenericMethod($type).Invoke($null, @($op)); if (-not $t.Wait(20000)) { throw 'timeout' }; $t.Result }
function AwaitAct($act) { $t = $asTaskAct.Invoke($null, @($act)); if (-not $t.Wait(20000)) { throw 'timeout' } }

[void][Windows.Devices.Enumeration.DeviceInformation,Windows.Devices.Enumeration,ContentType=WindowsRuntime]
[void][Windows.Media.Capture.MediaCapture,Windows.Media.Capture,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.InMemoryRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime]
[void][Windows.Media.MediaProperties.ImageEncodingProperties,Windows.Media.MediaProperties,ContentType=WindowsRuntime]

$devs = AwaitOp ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync([Windows.Devices.Enumeration.DeviceClass]::VideoCapture)) ([Windows.Devices.Enumeration.DeviceInformationCollection])
foreach ($d in $devs) { "camera: $($d.Name)" }
$vcam = $devs | ? { $_.Name -like $Like } | select -First 1
if (-not $vcam) { 'no Xtion camera enumerated'; exit 1 }

$mc = New-Object Windows.Media.Capture.MediaCapture
$s = New-Object Windows.Media.Capture.MediaCaptureInitializationSettings
$s.VideoDeviceId = $vcam.Id
$s.StreamingCaptureMode = 'Video'
try {
    AwaitAct $mc.InitializeAsync($s)
    "InitializeAsync OK: $($vcam.Name)"
    $vdc = $mc.VideoDeviceController
    $kind = [Windows.Media.Capture.MediaStreamType]::VideoRecord
    $props = $vdc.GetAvailableMediaStreamProperties($kind)
    "modes: " + (($props | % { "$($_.Width)x$($_.Height)@$($_.FrameRate.Numerator)" }) -join ', ')
    if ($Width) {
        $p = $props | ? { $_.Width -eq $Width -and $_.Height -eq $Height } | select -First 1
        AwaitAct $vdc.SetMediaStreamPropertiesAsync($kind, $p)
        $cur = $vdc.GetMediaStreamProperties($kind)
        "selected: $($cur.Width)x$($cur.Height)"
        Start-Sleep 4  # the tray switches the sensor
    }
    $stream = New-Object Windows.Storage.Streams.InMemoryRandomAccessStream
    AwaitAct $mc.CapturePhotoToStreamAsync([Windows.Media.MediaProperties.ImageEncodingProperties]::CreateJpeg(), $stream)
    "photo bytes: $($stream.Size)"
    $net = [System.IO.WindowsRuntimeStreamExtensions]::AsStreamForRead($stream.GetInputStreamAt(0))
    $fs = [System.IO.File]::Create($Out); $net.CopyTo($fs); $fs.Close()
    "saved $Out"
} catch {
    $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }
    "FAILED: 0x{0:X8} {1}" -f $e.HResult, $e.Message
    exit 1
} finally { $mc.Dispose() }
