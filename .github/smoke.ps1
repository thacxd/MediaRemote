param([Parameter(Mandatory)][string]$Executable)

$ErrorActionPreference = 'Stop'
$executablePath = (Resolve-Path -LiteralPath $Executable).Path
$dir = Join-Path ([System.IO.Path]::GetTempPath()) "media-remote-smoke-$([guid]::NewGuid())"
New-Item -ItemType Directory -Path $dir | Out-Null
$app = $null
$client = $null

function Assert($Condition, [string]$Message) {
    if (!$Condition) { throw $Message }
}

function Request([string]$Path, [string]$Method = 'GET', [hashtable]$Headers = @{}, [string]$Address = '127.0.0.1') {
    $request = [System.Net.Http.HttpRequestMessage]::new(
        [System.Net.Http.HttpMethod]::new($Method), "http://${Address}:8765$Path"
    )
    try {
        foreach ($key in $Headers.Keys) {
            [void]$request.Headers.TryAddWithoutValidation($key, $Headers[$key])
        }
        $response = $client.Send($request)
        try {
            [pscustomobject]@{
                Status = [int]$response.StatusCode
                Body = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                Csp = $response.Headers.ToString()
            }
        } finally { $response.Dispose() }
    } finally { $request.Dispose() }
}

try {
    $staged = Join-Path $dir 'MediaRemote.exe'
    Copy-Item -LiteralPath $executablePath -Destination $staged
    $handler = [System.Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $client = [System.Net.Http.HttpClient]::new($handler)
    $client.Timeout = [TimeSpan]::FromSeconds(5)
    $app = Start-Process -FilePath $staged -PassThru -WindowStyle Hidden
    $page = $null
    for ($i = 0; $i -lt 30; $i++) {
        if ($app.HasExited) { throw "MediaRemote exited with code $($app.ExitCode)." }
        try { $page = Request '/' } catch [System.Net.Http.HttpRequestException], [System.OperationCanceledException] {}
        if ($page) { break }
        Start-Sleep -Milliseconds 100
    }

    Assert ($page.Status -eq 200 -and $page.Body -match 'id="artwork"') 'The remote page did not load.'
    $nonce = [regex]::Match($page.Body, '<script nonce="([a-f0-9]{32})">').Groups[1].Value
    Assert ($nonce -and $page.Csp.Contains("script-src 'nonce-$nonce'")) 'The page and CSP nonce do not match.'
    Assert ((Request '/' 'GET' @{Host = 'untrusted.invalid'}).Status -eq 403) 'Unexpected Host was accepted.'
    Assert ((Request '/select-source' 'POST').Status -eq 403) 'Command without an origin was accepted.'
    $headers = @{
        'Origin' = 'http://127.0.0.1:8765'
        'X-Media-Remote' = '1'
        'X-Media-Client' = 'a' * 32
    }
    Assert ((Request '/select-source' 'POST' $headers).Status -eq 204) 'Source selection did not clear the client.'
    Assert ((Request '/volume/101' 'POST' $headers).Status -eq 400) 'Out-of-range volume was accepted.'
    $lan = Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred |
        Where-Object { $_.IPAddress -notlike '127.*' } |
        Select-Object -First 1 -ExpandProperty IPAddress
    if ($lan) {
        $lanHeaders = $headers.Clone()
        $lanHeaders['Origin'] = "http://${lan}:8765"
        Assert ((Request '/' -Address $lan).Status -eq 200) 'The remote did not load at the LAN address.'
        Assert ((Request '/select-source' 'POST' $lanHeaders $lan).Status -eq 204) 'The LAN command failed.'
    }

    $resume = @{'X-Media-Client' = $headers['X-Media-Client']; 'X-Media-Resume' = '1'}
    $stale = Request '/now-playing' 'GET' $resume
    Assert ($stale.Status -eq 200 -and ($stale.Body | ConvertFrom-Json).resumePending -eq $false) 'The browser could not clear stale pause state.'
    $resumePost = $headers.Clone()
    $resumePost['X-Media-Resume'] = '1'
    Assert ((Request '/play' 'POST' $resumePost).Status -eq 409) 'A stale resume tried to control the current player.'

    $media = Request '/now-playing'
    Assert ($media.Status -in 200, 503) 'Unexpected now-playing status.'
    if ($media.Status -eq 200) { $null = $media.Body | ConvertFrom-Json }
    $sessions = Request '/sessions'
    Assert ($sessions.Status -in 200, 503) 'Unexpected media sessions status.'
    if ($sessions.Status -eq 200) { Assert ($sessions.Body.StartsWith('[')) 'Expected a JSON source list.' }
    $audio = Request '/audio'
    Assert ($audio.Status -in 200, 503) 'Unexpected audio status.'
    if ($audio.Status -eq 200) {
        $state = $audio.Body | ConvertFrom-Json
        Assert ($state.volume -in (0..100) -and $state.muted -is [bool]) 'Unexpected audio response.'
        Assert ((Request '/volume').Status -eq 200) 'The legacy volume endpoint did not load.'
        $volume = Request "/volume/$($state.volume)" 'POST' $headers
        Assert ($volume.Status -eq 200 -and ($volume.Body | ConvertFrom-Json).volume -eq $state.volume) 'The audio endpoint could not set the current level.'
    }

    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class MediaRemoteSmoke {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string className, string title);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hwnd, int msg, UIntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr SendMessage(IntPtr hwnd, int msg, UIntPtr w, IntPtr l);
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
}
'@
    $window = [MediaRemoteSmoke]::FindWindow('LocalMediaRemoteTray', 'MediaRemote')
    [uint32]$owner = 0
    [void][MediaRemoteSmoke]::GetWindowThreadProcessId($window, [ref]$owner)
    Assert ($owner -eq $app.Id) 'Could not find the matching tray window.'

    # Simulate a double-click on the notification icon (WM_APP + 1, WM_LBUTTONDBLCLK).
    [void][MediaRemoteSmoke]::SendMessage($window, 0x8001, [UIntPtr]::new([uint32]1), [IntPtr]::new(0x0203))
    Assert (![MediaRemoteSmoke]::IsWindowVisible($window)) 'Double-clicking the tray icon opened a window.'
    [void][MediaRemoteSmoke]::PostMessage($window, 0x111, [UIntPtr]::new([uint32]101), [IntPtr]::Zero)
    Assert ($app.WaitForExit(5000) -and $app.ExitCode -eq 0) 'Exit did not shut down the app cleanly.'
    Assert (!(Test-Path -LiteralPath (Join-Path $dir 'config.json'))) 'Unexpected config file created.'
    Write-Output "Packaged HTTP and tray checks passed. Media $($media.Status), sources $($sessions.Status), audio $($audio.Status)."
} finally {
    if ($client) { $client.Dispose() }
    if ($app -and !$app.HasExited) { Stop-Process -Id $app.Id -Force }
    foreach ($file in 'MediaRemote.exe', 'config.json') {
        $path = Join-Path $dir $file
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    }
    Remove-Item -LiteralPath $dir
}
