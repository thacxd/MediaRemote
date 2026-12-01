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

function Request([string]$Path, [string]$Method = 'GET', [hashtable]$Headers = @{}) {
    $request = [System.Net.Http.HttpRequestMessage]::new(
        [System.Net.Http.HttpMethod]::new($Method), "http://127.0.0.1:8765$Path"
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
    '{"allowed_ips":["127.0.0.1"]}' | Set-Content -LiteralPath (Join-Path $dir 'config.json') -Encoding utf8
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
using System.Text;
public static class MediaRemoteSmoke {
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr FindWindow(string className, string title);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern IntPtr GetDlgItem(IntPtr hwnd, int id);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr hwnd, int msg, UIntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern IntPtr SendMessage(IntPtr hwnd, int msg, UIntPtr w, string text);
    [DllImport("user32.dll")]
    public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
}
'@
    $window = [MediaRemoteSmoke]::FindWindow('LocalMediaRemoteTray', 'MediaRemote Settings')
    [uint32]$owner = 0
    [void][MediaRemoteSmoke]::GetWindowThreadProcessId($window, [ref]$owner)
    Assert ($owner -eq $app.Id) 'Could not find the matching tray window.'

    for ($i = 0; $i -lt 2; $i++) {
        [void][MediaRemoteSmoke]::PostMessage($window, 0x111, [UIntPtr]::new([uint32]100), [IntPtr]::Zero)
        for ($j = 0; $j -lt 30 -and ![MediaRemoteSmoke]::IsWindowVisible($window); $j++) {
            Start-Sleep -Milliseconds 50
        }
        Assert ([MediaRemoteSmoke]::IsWindowVisible($window)) 'Settings did not open.'
        $editor = [MediaRemoteSmoke]::GetDlgItem($window, 105)
        Assert ($editor -ne [IntPtr]::Zero) 'The allowlist editor is missing.'
        $entries = if ($i -eq 0) { "127.0.0.1`r`n192.168.33.7" } else { '192.168.33.7' }
        [void][MediaRemoteSmoke]::SendMessage($editor, 0x000C, [UIntPtr]::Zero, $entries)
        [void][MediaRemoteSmoke]::PostMessage($window, 0x111, [UIntPtr]::new([uint32]104), [IntPtr]::Zero)
        $expectedCount = 2 - $i
        for ($j = 0; $j -lt 30; $j++) {
            $config = Get-Content -LiteralPath (Join-Path $dir 'config.json') -Raw | ConvertFrom-Json
            if ($config.allowed_ips.Count -eq $expectedCount -and $config.allowed_ips -contains '192.168.33.7') { break }
            Start-Sleep -Milliseconds 50
        }
        Assert ($config.allowed_ips.Count -eq $expectedCount -and $config.allowed_ips -contains '192.168.33.7') 'Apply did not update config.json.'
        [void][MediaRemoteSmoke]::PostMessage($window, 0x0010, [UIntPtr]::Zero, [IntPtr]::Zero)
        for ($j = 0; $j -lt 30 -and [MediaRemoteSmoke]::IsWindowVisible($window); $j++) {
            Start-Sleep -Milliseconds 50
        }
        Assert (![MediaRemoteSmoke]::IsWindowVisible($window)) 'Settings did not close.'
        if ($i -eq 0) {
            Assert ((Request '/').Status -eq 200) 'The server stopped after Settings closed.'
        } else {
            $denied = try { (Request '/').Status -eq 403 } catch [System.Net.Http.HttpRequestException] { $true }
            Assert $denied 'The removed IP address still has access.'
        }
    }
    [void][MediaRemoteSmoke]::PostMessage($window, 0x111, [UIntPtr]::new([uint32]101), [IntPtr]::Zero)
    Assert ($app.WaitForExit(5000) -and $app.ExitCode -eq 0) 'Exit did not shut down the app cleanly.'
    Write-Output "Packaged HTTP and Windows Settings checks passed. Media $($media.Status), sources $($sessions.Status), audio $($audio.Status)."
} finally {
    if ($client) { $client.Dispose() }
    if ($app -and !$app.HasExited) { Stop-Process -Id $app.Id -Force }
    foreach ($file in 'MediaRemote.exe', 'config.json') {
        $path = Join-Path $dir $file
        if (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    }
    Remove-Item -LiteralPath $dir
}
