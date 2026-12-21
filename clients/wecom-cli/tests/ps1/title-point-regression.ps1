param([Parameter(Mandatory)][string]$DriverDir)
$ErrorActionPreference='Stop'
. (Join-Path $DriverDir '_send-points.ps1')
Add-Type -AssemblyName System.Drawing
Add-Type 'public class WeComWin32 { public static uint Dpi = 96; public static uint GetDpiForWindow(System.IntPtr h) { return Dpi; } }'
function Assert-True($Value,[string]$Why) { if (-not $Value) { throw $Why } }
function Get-WeComWindowInfo { param($Hwnd) return @{Hwnd=101;Pid=4321;W=$script:width;H=$script:height} }
function Throw-DriverError { param($Code,$Message) throw ('WECOMDRIVE|'+$Code+'|'+$Message) }
function Invoke-RestMethod { param($Uri,$Method,$Headers,$ContentType,$Body,$TimeoutSec)
    $script:modelCalls++
    $script:lastUri=$Uri
    $script:lastAuth=$Headers.Authorization
    $script:lastRequest=[Text.Encoding]::UTF8.GetString($Body) | ConvertFrom-Json
    return @{content=$script:modelContent}
}
$script:logs = New-Object Collections.ArrayList
function Write-DriverLog { param($Message)
    if ($script:failLog) { throw 'private-diagnostic-error' }
    [void]$script:logs.Add($Message)
}
function Open-WeComNamedChat { param($Hwnd,$Name) $script:searched=$Name }
function Resolve-WeComMainWindow { param([switch]$NoRestore)
    if (-not $NoRestore) { $script:mayRestore++ }
    return 101 }
function Get-WeComWindowSnapshot { param($Hwnd,$Path) Copy-Item -LiteralPath $script:shot -Destination $Path;return @(0,0,1000,800) }
function Get-WeComCopiedTitle { param($Hwnd,$Section,$Point)
    $script:copies++
    return $script:copied }
$oldLocal=$env:LOCALAPPDATA;$oldUrl=$env:AID_WECOM_SERVER_URL;$oldToken=$env:AID_WECOM_SERVER_TOKEN
$oldRuntimeUrl=$env:AIDWORK_RUNTIME_SERVER;$oldRuntimeToken=$env:AIDWORK_RUNTIME_DEVICE_TOKEN
$dir=Join-Path $env:TEMP ('wecom-send-points-'+[guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $dir | Out-Null
$env:LOCALAPPDATA=$dir;$env:AID_WECOM_SERVER_URL='https://legacy.invalid';$env:AID_WECOM_SERVER_TOKEN='legacy-token'
$env:AIDWORK_RUNTIME_SERVER='https://paired.example.invalid';$env:AIDWORK_RUNTIME_DEVICE_TOKEN='synthetic-device'
$script:width=1000;$script:height=800;$script:shot=Join-Path $dir 'shot.png'
$bmp=[Drawing.Bitmap]::new(1000,800)
try { $bmp.Save($script:shot,[Drawing.Imaging.ImageFormat]::Png) } finally { $bmp.Dispose() }
try {
    Assert-True (Test-WeComTitleMatch -Title '群 A' -Expected '群 A' -Group) 'group title must compare exact text'
    Assert-True (-not (Test-WeComTitleMatch -Title '群 A' -Expected '群A' -Group)) 'group title cannot ignore spaces'
    Assert-True (Test-WeComTitleMatch -Title '陆伟' -Expected '陆伟') 'personal target requires an exact title'
    Assert-True (-not (Test-WeComTitleMatch -Title '陆伟民' -Expected '陆伟')) 'similar default search result must not be sent a message'
    Assert-True (-not (Test-WeComTitleMatch -Title '陆伟（技术部）' -Expected '陆伟')) 'unknown identity suffix must not turn a prefix into a match'
    Assert-True (-not (Test-WeComTitleMatch -Title '陆伟@其他' -Expected '陆伟')) 'unknown account suffix must not turn a prefix into a match'
    Assert-True (Test-WeComTitleMatch -Title '陆伟@微信' -Expected '陆伟' -RequireWechat) 'known WeChat identity suffix is an exact match'
    Assert-True (Test-WeComTitleMatch -Title '陆伟 @微信' -Expected '陆伟' -RequireWechat) 'known displayed separator before WeChat suffix remains an exact match'
    Assert-True (-not (Test-WeComTitleMatch -Title '陆伟@其他' -Expected '陆伟' -RequireWechat)) 'WeChat target cannot match another account suffix'
    $script:modelCalls=0
    $script:modelContent='{"divider_x":400,"title_x":440,"title_y":38,"input_x":620,"input_y":710}'
    $point=Get-WeComTitlePoint -Hwnd 101 -ImagePath $script:shot
    Assert-True ($point.x -eq 440 -and $point.input_x -eq 620 -and $point.input_y -eq 710) 'one model response must provide both points'
    Assert-True ($script:modelCalls -eq 1) 'one calibration invokes model exactly once'
    Assert-True ($script:lastUri -eq 'https://paired.example.invalid/api/local-tools/runtime/wecom/calibrate') 'calibration must use the paired server device API'
    Assert-True ($script:lastAuth -eq 'Bearer synthetic-device') 'calibration must use the paired device identity, not a client binding'
    Assert-True (@($script:lastRequest.PSObject.Properties.Name).Count -eq 1) 'calibration request must contain only screenshot, never arbitrary model or tenant'
    Assert-True (-not (Test-Path -LiteralPath $point.cache_path)) 'unverified model points must not enter cache'
    $url=$lastRequest.image
    $bytes=[Convert]::FromBase64String($url.Substring('data:image/png;base64,'.Length))
    $memory=[IO.MemoryStream]::new($bytes)
    try { $img=[Drawing.Image]::FromStream($memory); try {
        Assert-True ($img.Width -eq 1000 -and $img.Height -eq 800) 'model must see title and input in one full-window frame'
    } finally {$img.Dispose()} } finally {$memory.Dispose()}
    Save-WeComTitlePoint $point
    $cached=Get-WeComCachedPoints -Hwnd 101
    Assert-True ($cached.source -eq 'cache' -and $cached.x -eq 440 -and $cached.input_x -eq 620 -and $cached.divider_x -eq 400) 'same geometry reuses both cached points and the actual divider'
    Assert-True ($script:modelCalls -eq 1) 'cache read must not invoke GLM'
    $script:width=1360
    $grown=Get-WeComCachedPoints -Hwnd 101
    Assert-True ($grown.source -eq 'cache' -and $grown.x -eq 440 -and $grown.y -eq 38 -and
        $grown.input_x -eq 620 -and $grown.input_y -eq 710 -and $grown.divider_x -eq 400 -and $script:modelCalls -eq 1) 'external contact sidebar width growth keeps the original points and divider without GLM'
    $reuse = Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir -ReuseCache -SessionPid 4321
    Assert-True ($reuse.w -eq 1360 -and $reuse.h -eq 800 -and $reuse.dpi -eq 96 -and $reuse.source -eq 'cache' -and
        -not $script:mayRestore -and -not $script:searched -and -not $script:copies -and $script:modelCalls -eq 1) 'config uses valid points without restoring, navigating, copying or calling the model'
    $failure='';try{Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir -ReuseCache -SessionPid 111 | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|UI_CHANGED|*' -and -not $script:searched) 'changed process must not borrow the prior identity'
    $script:width=900
    Assert-True ($null -eq (Get-WeComCachedPoints -Hwnd 101)) 'width shrink invalidates both points'
    $script:width=1000
    $script:height=700
    Assert-True ($null -eq (Get-WeComCachedPoints -Hwnd 101)) 'height change invalidates both points'
    $script:height=800
    [WeComWin32]::Dpi=120
    Assert-True ($null -eq (Get-WeComCachedPoints -Hwnd 101)) 'DPI change invalidates both points'
    [WeComWin32]::Dpi=96
    $cache=Get-Content -LiteralPath $point.cache_path -Raw -Encoding UTF8 | ConvertFrom-Json
    Assert-True ($cache.schema -eq 3 -and $cache.divider_x -eq 400) 'save the measured divider in schema 3'
    $cache.divider_x=450
    $cache | ConvertTo-Json -Compress | Set-Content -LiteralPath $point.cache_path -Encoding UTF8
    Assert-True ($null -eq (Get-WeComCachedPoints -Hwnd 101)) 'cached divider claiming the title is in the list pane must miss'
    Remove-Item -LiteralPath $point.cache_path -Force
    $script:logs.Clear()
    $script:modelContent='{"divider_x":400,"title_x":440,"title_y":38,"input_x":300,"input_y":710,"private":"private-model-text"}'
    $failure='';try{Get-WeComTitlePoint -Hwnd 101 -ImagePath $script:shot | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|CONTENT_UNAVAILABLE|*') 'input point outside chat area must fail without caching'
    Assert-True (-not (Test-Path -LiteralPath $point.cache_path)) 'bad point must not poison cache'
    Assert-True (($script:logs -join ';') -match 'phase=candidate title_x=440 title_y=38 input_x=300 input_y=710.*phase=candidate_rejected' -and
        ($script:logs -join ';') -notmatch 'private-model-text|phase=saved') 'rejecting geometry still records the numeric candidate without raw model output'
    $script:modelContent='{"divider_x":955,"title_x":1050,"title_y":38,"input_x":980,"input_y":710}'
    $failure='';try{Get-WeComTitlePoint -Hwnd 101 -ImagePath $script:shot | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|CONTENT_UNAVAILABLE|*') 'title coordinates must stay inside the actual window even with a valid divider offset'
    $env:AIDWORK_RUNTIME_DEVICE_TOKEN=''
    $failure='';try{Get-WeComTitlePoint -Hwnd 101 -ImagePath $script:shot | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|CONFIG_MISSING|*') 'legacy client binding alone cannot impersonate a paired device'
    $env:AIDWORK_RUNTIME_DEVICE_TOKEN='synthetic-device'
    # 自会话标题全等是模型坐标写入缓存的最后条件。
    $script:modelContent='{"divider_x":400,"title_x":450,"title_y":40,"input_x":650,"input_y":720}'
    $script:copied='Wrong'
    $failure='';try{Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|UI_CHANGED|*') 'wrong self title must reject calibration'
    Assert-True (-not (Test-Path -LiteralPath $point.cache_path)) 'wrong self title must not cache'
    $legacy='{"schema":2,"w":1000,"h":800,"dpi":96,"title_x":440,"title_y":38,"input_x":620,"input_y":710}'
    Set-Content -LiteralPath $point.cache_path -Encoding UTF8 -Value $legacy
    Assert-True ($null -eq (Get-WeComCachedPoints -Hwnd 101)) 'legacy cache without a divider must be recalibrated, never guessed'
    $failure='';try{Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|UI_CHANGED|*' -and
        (Get-Content -LiteralPath $point.cache_path -Encoding UTF8) -ceq $legacy) 'failed title proof must not overwrite legacy cache'
    $script:copied='Self'
    $script:logs.Clear()
    $ok=Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir
    Assert-True ($script:searched -eq 'Self' -and $ok.input_y -eq 720) 'self search and exact title verify both points'
    $logs = $script:logs -join ';'
    Assert-True ($logs -match 'phase=cache_before title_x=440 title_y=38 input_x=620 input_y=710.*phase=candidate title_x=450 title_y=40 input_x=650 input_y=720.*phase=saved title_x=450 title_y=40 input_x=650 input_y=720' -and
        $logs -notmatch '\bSelf\b|\bWrong\b|synthetic-device') 'calibration trace must join saved old points, model candidate and verified new points without the self title or credential'
    $recalibrated = Get-WeComCachedPoints -Hwnd 101
    Assert-True ($recalibrated.x -eq 450 -and $recalibrated.input_x -eq 650 -and $recalibrated.divider_x -eq 400) 'verified self title replaces legacy cache with both points and the measured divider'
    $script:failLog = $true
    $script:copied = 'Wrong'
    $failure='';try{Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir | Out-Null}catch{$failure=$_.Exception.Message}
    Assert-True ($failure -like 'WECOMDRIVE|UI_CHANGED|*' -and $failure -notmatch 'private-diagnostic-error') 'log failure must preserve the calibration rejection'
    $script:copied = 'Self'
    $ok=Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir
    Assert-True ($ok.input_y -eq 720) 'log failure must not block verified calibration'
    $script:failLog = $false
    function Test-WeComLiveSession($Main,$SessionPython,$SessionPid,$SessionScope,$SessionDigest) {
        $answer=$script:answers.Dequeue()
        if ($answer -eq 'wrong') { Throw-DriverError 'TARGET_NOT_FOUND' 'wrong id' }
        return $answer -eq 'match'
    }
    function Test-WeComTitleWindowUnchanged { return $script:unchanged }
    function Initialize-WeComSearchFocusWin32 {}
    function Initialize-WeComForegroundInput {}
    function Enter-WeComTextComposer { $script:clicked++; return $true }
    function Test-WeComTextComposerFocus { return $script:focused }
    $cfg=@{SelfName='Self'; ArtifactDir=$dir; ReuseCache=$true; SessionPid=4321; SessionPython='fixture'; SessionScope='scope'; SessionDigest='self'}
    foreach ($case in 'wrong','changed','focus','layout','match','unavailable') {
        Set-Content -LiteralPath $point.cache_path -Encoding UTF8 -Value $legacy
        $script:unchanged=$case -ne 'layout'
        $script:focused=$case -ne 'focus'
        $script:answers=[Collections.Queue]::new()
        $script:answers.Enqueue($(if ($case -in 'wrong','unavailable') { $case } else { 'match' }))
        $script:answers.Enqueue($(if ($case -eq 'changed') { 'wrong' } else { 'match' }))
        $script:copies=0; $script:clicked=0; $script:modelCalls=0
        $failure='';try{$result=Invoke-WeComCalibration @cfg}catch{$failure=$_.Exception.Message}
        if ($case -in 'match','unavailable') {
            Assert-True (-not $failure -and $result.input_y -eq 720 -and (Get-WeComCachedPoints -Hwnd 101)) "cold config must save validated points: $case $failure"
            Assert-True ($script:copies -eq [int]($case -eq 'unavailable')) 'only an unavailable read may use title fallback'
            if ($case -eq 'match') { Assert-True ($script:clicked -eq 1 -and $script:answers.Count -eq 0) 'matched session needs an input focus check and a fresh ID before save' }
        } else {
            Assert-True ($failure -like 'WECOMDRIVE|*' -and $script:copies -eq 0 -and
                (Get-Content -LiteralPath $point.cache_path -Encoding UTF8) -ceq $legacy) "unsafe evidence must not replace cache or downgrade to title: $case"
            if ($case -eq 'wrong') { Assert-True ($script:modelCalls -eq 0) 'wrong ID must stop before sending a screenshot' }
        }
    }
    $layouts = @(
        @{width=1920;height=1080;dpi=96;divider=320;inputY=1000},
        @{width=2560;height=1440;dpi=144;divider=480;inputY=1280},
        @{width=3840;height=2160;dpi=192;divider=660;inputY=1800},
        @{width=1000;height=800;dpi=96;divider=400;inputY=560}
    )
    foreach ($layout in $layouts) {
        $script:width=$layout.width; $script:height=$layout.height
        [WeComWin32]::Dpi=$layout.dpi
        $bmp=[Drawing.Bitmap]::new($layout.width,$layout.height)
        try { $bmp.Save($script:shot,[Drawing.Imaging.ImageFormat]::Png) } finally { $bmp.Dispose() }
        $script:modelContent=@{divider_x=$layout.divider;title_x=$layout.divider+40;title_y=38;
            input_x=$layout.divider+200;input_y=$layout.inputY} | ConvertTo-Json -Compress
        $result=Invoke-WeComCalibration -SelfName 'Self' -ArtifactDir $dir
        Assert-True ($result.input_y -eq $layout.inputY) ("legitimate wide window or raised composer must calibrate: " + ($layout | ConvertTo-Json -Compress))
    }
} finally {
    $env:LOCALAPPDATA=$oldLocal;$env:AID_WECOM_SERVER_URL=$oldUrl;$env:AID_WECOM_SERVER_TOKEN=$oldToken
    $env:AIDWORK_RUNTIME_SERVER=$oldRuntimeUrl;$env:AIDWORK_RUNTIME_DEVICE_TOKEN=$oldRuntimeToken
    Remove-Item -LiteralPath $dir -Recurse -Force
}
Write-Output 'PS_TITLE_POINT_AND_CLICK_OK'
