# wechat-uia.ps1 — read WeChat (Windows PC client) conversations through UI
# Automation, without installing Python packages and without sending keystrokes.
#
# Modes
#   status    : is a WeChat window reachable?  -> { ok, available, ... }
#   groups    : list the conversations in the session list -> { ok, groups: [names] }
#   messages  : select one conversation and read the visible message list
#   dump      : diagnostic tree summary (lists/lists items) for tuning
#
# The script never types, never presses keys and never drags the mouse; the only
# state change is selecting the requested conversation in the session list (the
# same as clicking it once), which the operator triggered by pressing 采集.
#
# Result is written as UTF-8 JSON to -OutFile so the caller does not depend on
# console code pages.

param(
  [ValidateSet('status', 'groups', 'messages', 'dump')]
  [string]$Mode = 'status',
  [string]$Group = '',
  [int]$Limit = 60,
  [string]$OutFile = '',
  [string]$WindowTitle = '微信'
)

$ErrorActionPreference = 'Stop'
$script:Result = @{ ok = $false }

function Write-Result {
  param($Payload)
  $json = $Payload | ConvertTo-Json -Depth 8 -Compress
  if ($OutFile) {
    $dir = Split-Path -Parent $OutFile
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [System.IO.File]::WriteAllText($OutFile, $json, (New-Object System.Text.UTF8Encoding($false)))
  } else {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    Write-Output $json
  }
}

function Fail {
  param([string]$Message)
  Write-Result @{ ok = $false; error = $Message; mode = $Mode }
  exit 0
}

try {
  Add-Type -AssemblyName UIAutomationClient, UIAutomationTypes
} catch {
  Fail "当前 PowerShell 缺少 UI Automation 组件：$($_.Exception.Message)"
}

$TrueCond = [System.Windows.Automation.Condition]::TrueCondition
$ErrorActionPreference = 'Stop'

function Get-ProcessName {
  param([int]$ProcessId)
  try { return (Get-Process -Id $ProcessId -ErrorAction Stop).ProcessName } catch { return '' }
}

function Find-WeChatWindow {
  $root = [System.Windows.Automation.AutomationElement]::RootElement
  $windows = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $TrueCond)
  $byTitle = $null
  foreach ($w in $windows) {
    $nm = ''
    $procName = ''
    try { $nm = $w.Current.Name } catch { continue }
    try { $procName = Get-ProcessName $w.Current.ProcessId } catch { }
    if ($procName -match '^(Weixin|WeChat)$') { return $w }
    # 只接受标题完全等于「微信」/「WeChat」的窗口，
    # 避免把标题里带「微信」二字的其它程序（编辑器、浏览器）当成微信。
    if ($null -eq $byTitle -and ($nm -eq $WindowTitle -or $nm -eq 'WeChat')) { $byTitle = $w }
  }
  if ($null -ne $byTitle) { return $byTitle }

  # Fallback: ask each Weixin/WeChat process for its main window handle.
  foreach ($p in @(Get-Process -Name Weixin, WeChat -ErrorAction SilentlyContinue)) {
    $handle = 0
    try { $handle = $p.MainWindowHandle } catch { }
    if ($handle -ne 0) {
      try { return ([System.Windows.Automation.AutomationElement]::FromHandle($handle)) } catch { }
    }
  }
  return $null
}

function Get-Elements {
  param($Element, $ControlType)
  $cond = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, $ControlType)
  return $Element.FindAll([System.Windows.Automation.TreeScope]::Descendants, $cond)
}

function Get-Rect {
  param($Element)
  try { return $Element.Current.BoundingRectangle } catch { return $null }
}

function Get-ElementRect-Safe {
  param($Element)
  try {
    $r = $Element.Current.BoundingRectangle
    if ($null -eq $r) { return $null }
    if ($r.Width -le 0 -or $r.Height -le 0) { return $null }
    return $r
  } catch { return $null }
}

function Get-TextTree {
  param($Element)
  $parts = New-Object System.Collections.ArrayList
  try {
    $texts = Get-Elements -Element $Element -ControlType ([System.Windows.Automation.ControlType]::Text)
    foreach ($t in $texts) {
      try {
        $v = $t.Current.Name
        if ($v) { [void]$parts.Add($v.Trim()) }
      } catch { }
    }
  } catch { }
  return ($parts -join "`n").Trim()
}

function Get-ItemText {
  param($Item)
  $name = ''
  try { $name = $Item.Current.Name } catch { }
  $name = "$name".Trim()
  if ($name) { return $name }
  return (Get-TextTree -Element $Item)
}

function Get-VisibleLists {
  param($Window)
  $lists = @()
  $all = Get-Elements -Element $Window -ControlType ([System.Windows.Automation.ControlType]::List)
  foreach ($l in $all) {
    $rect = Get-ElementRect-Safe $l
    if ($null -eq $rect) { continue }
    if ($rect.Width -lt 80 -or $rect.Height -lt 120) { continue }
    $items = Get-Elements -Element $l -ControlType ([System.Windows.Automation.ControlType]::ListItem)
    if ($items.Count -eq 0) {
      # 微信 4.x 有些版本把行元素暴露成 Pane/Group 而不是 ListItem。
      $named = @()
      $kids = $l.FindAll([System.Windows.Automation.TreeScope]::Children, $TrueCond)
      foreach ($k in $kids) {
        try { if ($k.Current.Name) { $named += $k } } catch { }
      }
      $items = $named
    }
    $lists += [pscustomobject]@{
      Element = $l
      Rect    = $rect
      Count   = $items.Count
      Items   = $items
    }
  }
  return $lists
}

function Select-SessionItem {
  param($Item)
  try {
    $pattern = $null
    if ($Item.TryGetCurrentPattern([System.Windows.Automation.SelectionItemPattern]::Pattern, [ref]$pattern)) {
      $pattern.Select()
      return $true
    }
  } catch { }
  try {
    $invoke = $null
    if ($Item.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$invoke)) {
      $invoke.Invoke()
      return $true
    }
  } catch { }
  try {
    $legacy = $null
    if ($Item.TryGetCurrentPattern([System.Windows.Automation.LegacyIAccessiblePattern]::Pattern, [ref]$legacy)) {
      $legacy.DoDefaultAction()
      return $true
    }
  } catch { }
  return $false
}

function Parse-DateTime {
  param([string]$Text)
  $now = Get-Date
  if (-not $Text) { return $now.ToString('yyyy-MM-ddTHH:mm:ss') }
  $m = [regex]::Match($Text, '(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})')
  $date = if ($m.Success) { '{0:yyyy-MM-dd}' -f (Get-Date -Year ([int]$m.Groups[1].Value) -Month ([int]$m.Groups[2].Value) -Day ([int]$m.Groups[3].Value)) } else { $now.ToString('yyyy-MM-dd') }
  $t = [regex]::Match($Text, '(\d{1,2}):(\d{2})(?::(\d{2}))?')
  if ($t.Success) {
    $sec = if ($t.Groups[3].Success) { $t.Groups[3].Value } else { '00' }
    return ('{0} {1}:{2}:{3}' -f $date, $t.Groups[1].Value.PadLeft(2, '0'), $t.Groups[2].Value, $sec)
  }
  return ('{0} 00:00:00' -f $date)
}

try {
  $win = Find-WeChatWindow
  if ($null -eq $win) {
    if ($Mode -eq 'status') {
      Write-Result @{ ok = $true; available = $false; running = $false; error = '未检测到微信窗口：请先打开并登录微信 PC 版。' }
      exit 0
    }
    Fail '未检测到微信窗口：请先打开并登录微信 PC 版。'
  }

  $winName = ''
  try { $winName = $win.Current.Name } catch { }
  $procName = Get-ProcessName $win.Current.ProcessId
  $lists = Get-VisibleLists -Window $win

  if ($Mode -eq 'status') {
    Write-Result @{
      ok        = $true
      available = ($lists.Count -gt 0)
      running   = $true
      window    = $winName
      process   = $procName
      lists     = $lists.Count
      detail    = $(if ($lists.Count -eq 0) { '微信窗口已找到，但没有读到会话列表控件；可在“手动导入”里粘贴消息。' } else { '' })
    }
    exit 0
  }

  if ($Mode -eq 'dump') {
    $summary = @()
    foreach ($l in $lists) {
      $names = @()
      $take = [Math]::Min($l.Items.Count, 12)
      for ($i = 0; $i -lt $take; $i++) {
        $names += (Get-ItemText $l.Items[$i])
      }
      $summary += [pscustomobject]@{
        x      = [int]$l.Rect.X
        y      = [int]$l.Rect.Y
        width  = [int]$l.Rect.Width
        height = [int]$l.Rect.Height
        items  = $l.Count
        sample = $names
      }
    }
    Write-Result @{ ok = $true; window = $winName; process = $procName; lists = $summary }
    exit 0
  }

  if ($lists.Count -eq 0) { Fail '没有在微信窗口里找到会话列表，可能微信版本不受支持。' }

  # Session list = leftmost list with items; message list = widest list to its right.
  $session = $lists | Sort-Object { $_.Rect.X } | Select-Object -First 1
  $right = $lists | Where-Object { $_.Rect.X -gt ($session.Rect.X + $session.Rect.Width - 80) } |
    Sort-Object { $_.Count } -Descending | Select-Object -First 1

  if ($Mode -eq 'groups') {
    $names = New-Object System.Collections.ArrayList
    foreach ($item in $session.Items) {
      $text = Get-ItemText $item
      if (-not $text) { continue }
      if ($text.Length -gt 60) { continue }
      if (-not $names.Contains($text)) { [void]$names.Add($text) }
    }
    Write-Result @{
      ok     = $true
      window = $winName
      groups = @($names)
      count  = $names.Count
    }
    exit 0
  }

  # ---- messages -----------------------------------------------------------
  if (-not $Group) { Fail '没有指定要采集的微信群。' }

  $target = $null
  foreach ($item in $session.Items) {
    $text = Get-ItemText $item
    if ($text -eq $Group) { $target = $item; break }
  }
  if ($null -eq $target) {
    foreach ($item in $session.Items) {
      $text = Get-ItemText $item
      if ($text -and $text.Contains($Group)) { $target = $item; break }
    }
  }
  if ($null -eq $target) {
    $available = @()
    foreach ($item in $session.Items) { $available += (Get-ItemText $item) }
    Write-Result @{
      ok        = $false
      error     = "会话列表里没有找到「$Group」。当前可见会话：" + (($available | Where-Object { $_ -and $_.Length -lt 60 }) -join '、')
      groups    = @($available)
      mode      = $Mode
    }
    exit 0
  }

  $selected = Select-SessionItem $target
  Start-Sleep -Milliseconds 800

  $lists = Get-VisibleLists -Window $win
  $session = $lists | Sort-Object { $_.Rect.X } | Select-Object -First 1
  $messageList = $lists | Where-Object { $_.Rect.X -gt ($session.Rect.X + $session.Rect.Width - 80) } |
    Sort-Object { $_.Count } -Descending | Select-Object -First 1

  $messages = @()
  if ($null -ne $messageList) {
    $items = $messageList.Items
    $start = [Math]::Max(0, $items.Count - $Limit)
    for ($i = $start; $i -lt $items.Count; $i++) {
      $item = $items[$i]
      $raw = Get-ItemText $item
      if (-not $raw) { continue }
      $lineTexts = $raw -split "`r?`n"
      $sender = ''
      $body = @()
      foreach ($line in $lineTexts) {
        $t = "$line".Trim()
        if (-not $t) { continue }
        if ($t -match '^\d{4}[-/年]\d{1,2}[-/月]\d{1,2}' -or $t -match '^\d{1,2}:\d{2}$' -or $t -match '^(昨天|今天|星期|上午|下午)\s*\d{0,2}:?\d{0,2}$') { continue }
        if (-not $sender -and $t.Length -le 24) {
          $sender = $t
          continue
        }
        $body += $t
      }
      if ($body.Count -eq 0) { continue }
      $messages += [pscustomobject]@{
        sender = $sender
        text   = ($body -join "`n")
        ts     = (Parse-DateTime $raw)
      }
    }
  }

  Write-Result @{
    ok        = $true
    window    = $winName
    group     = $Group
    selected  = $selected
    messages  = @($messages)
    count     = $messages.Count
    hint      = $(if ($messages.Count -eq 0) { '已选中会话，但没有读到消息文本（微信可能只暴露当前可见的少量消息）。' } else { '' })
  }
  exit 0
} catch {
  Fail "采集出错：$($_.Exception.Message)"
}
