# Manual end-to-end check of the Windows camera's depth stream through WinRT
# MediaFrameReader (the API RGB-D apps use). Needs the tray app and a Xtion.
#   powershell -File tests\depth_check.ps1      (Windows PowerShell 5.1, not pwsh)
param([string]$Like = '*Xtion Camera*', [int]$Seconds = 5, [string[]]$Kinds = @('Depth', 'Color'))
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$m = [System.WindowsRuntimeSystemExtensions].GetMethods()
$asTaskOp = ($m | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
$asTaskAct = ($m | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncAction' })[0]
function AwaitOp($op, $type) { $t = $asTaskOp.MakeGenericMethod($type).Invoke($null, @($op)); if (-not $t.Wait(20000)) { throw 'timeout' }; $t.Result }
function AwaitAct($act) { $t = $asTaskAct.Invoke($null, @($act)); if (-not $t.Wait(20000)) { throw 'timeout' } }

[void][Windows.Media.Capture.Frames.MediaFrameSourceGroup,Windows.Media.Capture,ContentType=WindowsRuntime]
[void][Windows.Media.Capture.MediaCapture,Windows.Media.Capture,ContentType=WindowsRuntime]
[void][Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
[void][Windows.Storage.Streams.Buffer,Windows.Storage.Streams,ContentType=WindowsRuntime]

$groups = AwaitOp ([Windows.Media.Capture.Frames.MediaFrameSourceGroup]::FindAllAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Media.Capture.Frames.MediaFrameSourceGroup]])
$group = $groups | ? { $_.DisplayName -like $Like } | select -First 1
if (-not $group) { 'no Xtion source group'; exit 1 }
"group: $($group.DisplayName)"
foreach ($si in $group.SourceInfos) { "  source: $($si.SourceKind) $($si.MediaStreamType) id=$($si.Id)" }

$mc = New-Object Windows.Media.Capture.MediaCapture
$s = New-Object Windows.Media.Capture.MediaCaptureInitializationSettings
$s.SourceGroup = $group
$s.SharingMode = 'ExclusiveControl'
$s.MemoryPreference = 'Cpu'
$s.StreamingCaptureMode = 'Video'
try {
    AwaitAct $mc.InitializeAsync($s)
    $result = @{}
    foreach ($kind in $Kinds) {
        $src = $null  # (the WinRT map's indexer does not work from PowerShell; enumerate)
        foreach ($kv in $mc.FrameSources) { if ("$($kv.Value.Info.SourceKind)" -eq $kind) { $src = $kv.Value } }
        if (-not $src) { "no $kind source"; exit 1 }
        "$kind formats: " + (($src.SupportedFormats | % { "$($_.Subtype) $($_.VideoFormat.Width)x$($_.VideoFormat.Height)" }) -join ', ')
        $reader = AwaitOp ($mc.CreateFrameReaderAsync($src)) ([Windows.Media.Capture.Frames.MediaFrameReader])
        $st = AwaitOp ($reader.StartAsync()) ([Windows.Media.Capture.Frames.MediaFrameReaderStartStatus])
        "$kind reader: $st"
        $result[$kind] = $reader
    }
    $times = @{ Depth = @(); Color = @() }; $info = $null
    $end = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $end) {
        foreach ($kind in $Kinds) {
            $f = $result[$kind].TryAcquireLatestFrame()
            if (-not $f) { continue }
            $t = $f.SystemRelativeTime
            if ($t -and ($times[$kind].Count -eq 0 -or $times[$kind][-1] -ne $t.Ticks)) {
                $times[$kind] += $t.Ticks
                if ($kind -eq 'Depth' -and -not $info -and $times['Depth'].Count -gt 30) {
                    $vf = $f.VideoMediaFrame; $ci = $vf.CameraIntrinsics; $bmp = $vf.SoftwareBitmap
                    $buf = New-Object Windows.Storage.Streams.Buffer ([uint32]($bmp.PixelWidth * $bmp.PixelHeight * 2))
                    $bmp.CopyToBuffer($buf)
                    $bytes = [System.Runtime.InteropServices.WindowsRuntime.WindowsRuntimeBufferExtensions]::ToArray($buf)
                    $vals = for ($i = 0; $i -lt $bytes.Length; $i += 2 * 97) { [BitConverter]::ToUInt16($bytes, $i) }
                    $valid = @($vals | ? { $_ -gt 0 })
                    $info = @("depth scale (m/unit): $($vf.DepthMediaFrame.DepthFormat.DepthScaleInMeters)",
                              $(if ($ci) { "depth intrinsics: f=($($ci.FocalLength.X), $($ci.FocalLength.Y)) c=($($ci.PrincipalPoint.X), $($ci.PrincipalPoint.Y)) $($ci.ImageWidth)x$($ci.ImageHeight)" } else { 'depth intrinsics: none' }),
                              ("depth {0}x{1} {2}: {3:P0} valid, {4}-{5} mm" -f $bmp.PixelWidth, $bmp.PixelHeight, $bmp.BitmapPixelFormat, ($valid.Count / [Math]::Max(1, $vals.Count)), ($valid | Measure -Minimum).Minimum, ($valid | Measure -Maximum).Maximum))
                    $bmp.Dispose()
                }
            }
            $f.Dispose()  # return the sample to the camera's pool
        }
        Start-Sleep -Milliseconds 5
    }
    foreach ($kind in $Kinds) {
        $d = $times[$kind]; $steps = @(for ($i = 1; $i -lt $d.Count; $i++) { ($d[$i] - $d[$i - 1]) / 10000 })
        $med = if ($steps.Count) { ($steps | Sort-Object)[[int]($steps.Count / 2)] } else { 0 }
        "{0}: {1:N1} unique frames/s, median timestamp step {2:N1} ms" -f $kind, ($d.Count / $Seconds), $med
    }
    $info
    foreach ($r in $result.Values) { AwaitAct $r.StopAsync() }
} catch {
    $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }
    "FAILED: 0x{0:X8} {1}" -f $e.HResult, $e.Message
    exit 1
} finally { $mc.Dispose() }
