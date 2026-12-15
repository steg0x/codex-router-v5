param(
    [string]$CodexHome = (Join-Path $env:USERPROFILE ".codex"),
    [switch]$PolicyOnly,
    [switch]$NoTelemetry,
    [switch]$NoGuards
)

$ErrorActionPreference = "Stop"
$repoDir = $PSScriptRoot
$utf8NoBom = [System.Text.UTF8Encoding]::new($false)

function Set-TomlKeyInBlock {
    param(
        [string]$BlockText,
        [string]$Key,
        [string]$Line
    )
    $pattern = '(?m)^\s*' + [regex]::Escape($Key) + '\s*=.*$'
    if ([regex]::IsMatch($BlockText, $pattern)) {
        return [regex]::Replace($BlockText, $pattern, $Line)
    }
    $trimmed = $BlockText.TrimEnd("`r", "`n")
    if ([string]::IsNullOrWhiteSpace($trimmed)) {
        return $Line + "`r`n"
    }
    return $trimmed + "`r`n" + $Line + "`r`n"
}

function Set-TomlSectionKeys {
    param(
        [string]$TomlText,
        [string]$SectionName,
        [hashtable]$KeyLines
    )
    $pattern = '(?ms)^(\[' + [regex]::Escape($SectionName) + '\]\s*\r?\n)(.*?)(?=^\[|\z)'
    $m = [regex]::Match($TomlText, $pattern)
    if ($m.Success) {
        $header = $m.Groups[1].Value
        $body = $m.Groups[2].Value
        foreach ($k in $KeyLines.Keys) {
            $body = Set-TomlKeyInBlock -BlockText $body -Key $k -Line $KeyLines[$k]
        }
        $replacement = $header + $body.TrimEnd("`r", "`n") + "`r`n`r`n"
        return $TomlText.Remove($m.Index, $m.Length).Insert($m.Index, $replacement)
    }
    $newSection = "`r`n[" + $SectionName + "]`r`n"
    foreach ($k in $KeyLines.Keys) {
        $newSection += $KeyLines[$k] + "`r`n"
    }
    return $TomlText.TrimEnd("`r", "`n") + "`r`n" + $newSection
}

function Remove-TomlSectionKey {
    param(
        [string]$TomlText,
        [string]$SectionName,
        [string]$Key
    )
    $pattern = '(?ms)^(\[' + [regex]::Escape($SectionName) + '\]\s*\r?\n)(.*?)(?=^\[|\z)'
    $m = [regex]::Match($TomlText, $pattern)
    if (-not $m.Success) { return $TomlText }
    $header = $m.Groups[1].Value
    $body = [regex]::Replace($m.Groups[2].Value, '(?m)^\s*' + [regex]::Escape($Key) + '\s*=.*(?:\r?\n|$)', '')
    $trimmedBody = $body.TrimEnd("`r", "`n")
    $replacement = if ([string]::IsNullOrWhiteSpace($trimmedBody)) {
        $header + "`r`n"
    } else {
        $header + $trimmedBody + "`r`n`r`n"
    }
    return $TomlText.Remove($m.Index, $m.Length).Insert($m.Index, $replacement)
}

function Update-CodexHooksJson {
    param(
        [string]$HooksJsonPath,
        [string]$StopCommand,
        [bool]$InstallTelemetry,
        [string]$PreToolCommand,
        [string]$PromptCommand,
        [bool]$InstallGuards
    )
    $pyCmd = (Get-Command python -ErrorAction SilentlyContinue).Source
    if (-not $pyCmd) { $pyCmd = (Get-Command python3 -ErrorAction SilentlyContinue).Source }
    if ($pyCmd) {
        $env:ROUTER_HOOKS_JSON = $HooksJsonPath
        $env:ROUTER_STOP_CMD = $StopCommand
        $env:ROUTER_PRE_CMD = $PreToolCommand
        $env:ROUTER_PROMPT_CMD = $PromptCommand
        $env:ROUTER_INSTALL_TELEMETRY = if ($InstallTelemetry) { "1" } else { "0" }
        $env:ROUTER_INSTALL_GUARDS = if ($InstallGuards) { "1" } else { "0" }
        $pyScript = @'
import json, os
from pathlib import Path

path = Path(os.environ["ROUTER_HOOKS_JSON"])
stop_cmd = os.environ.get("ROUTER_STOP_CMD", "")
pre_cmd = os.environ.get("ROUTER_PRE_CMD", "")
prompt_cmd = os.environ.get("ROUTER_PROMPT_CMD", "")
install_tel = os.environ["ROUTER_INSTALL_TELEMETRY"] == "1"
install_guards = os.environ["ROUTER_INSTALL_GUARDS"] == "1"

if path.is_file():
    raw = path.read_text(encoding="utf-8").strip()
    data = json.loads(raw) if raw else {}
else:
    data = {}

if not isinstance(data, dict):
    data = {}
hooks = data.get("hooks")
if not isinstance(hooks, dict):
    hooks = {}
    data["hooks"] = hooks

def clean_event_entries(event_name: str, marker_substr: str) -> list:
    entries = hooks.get(event_name)
    if not isinstance(entries, list):
        return []
    cleaned = []
    for group in entries:
        if not isinstance(group, dict):
            continue
        inner = group.get("hooks")
        if isinstance(inner, list):
            filtered = [h for h in inner if not (isinstance(h, dict) and marker_substr in str(h.get("command", "")))]
            if filtered:
                new_group = dict(group)
                new_group["hooks"] = filtered
                cleaned.append(new_group)
        else:
            cleaned.append(group)
    return cleaned

cleaned_stop = clean_event_entries("Stop", "router_v5_stop_telemetry.py")
if install_tel and stop_cmd:
    cleaned_stop.append({"hooks": [{"type": "command", "command": stop_cmd, "timeout": 10}]})
if cleaned_stop:
    hooks["Stop"] = cleaned_stop
elif "Stop" in hooks:
    del hooks["Stop"]

cleaned_pre = clean_event_entries("PreToolUse", "router_v5_pre_tool_guard.py")
if install_guards and pre_cmd:
    cleaned_pre.append({"hooks": [{"type": "command", "command": pre_cmd, "timeout": 10}], "matcher": "*"})
if cleaned_pre:
    hooks["PreToolUse"] = cleaned_pre
elif "PreToolUse" in hooks:
    del hooks["PreToolUse"]

cleaned_prompt = clean_event_entries("UserPromptSubmit", "router_v5_prompt_guard.py")
if install_guards and prompt_cmd:
    cleaned_prompt.append({"hooks": [{"type": "command", "command": prompt_cmd, "timeout": 10}]})
if cleaned_prompt:
    hooks["UserPromptSubmit"] = cleaned_prompt
elif "UserPromptSubmit" in hooks:
    del hooks["UserPromptSubmit"]

if hooks or path.is_file():
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
'@
        $pyScript | & $pyCmd -
        if ($LASTEXITCODE -ne 0) { throw "Failed to update hooks.json via Python" }
        return
    }
    if (-not $InstallTelemetry -and -not $InstallGuards) { return }
    throw "Python is required to register Router V5.3 hooks (or re-run with -NoTelemetry -NoGuards)."
}

# 1. Ensure Codex directories exist
if (-not (Test-Path $CodexHome)) {
    New-Item -ItemType Directory -Force -Path $CodexHome | Out-Null
}
$agentsDir = Join-Path $CodexHome "agents"
if (-not (Test-Path $agentsDir)) {
    New-Item -ItemType Directory -Force -Path $agentsDir | Out-Null
}
$hooksDir = Join-Path $CodexHome "hooks"
if (-not (Test-Path $hooksDir)) {
    New-Item -ItemType Directory -Force -Path $hooksDir | Out-Null
}

# 2. Install subagent definitions (all .toml agents in config\agents)
$copiedAgents = @()
foreach ($agentFile in (Get-ChildItem (Join-Path $repoDir "config\agents") -Filter "*.toml")) {
    Copy-Item $agentFile.FullName (Join-Path $agentsDir $agentFile.Name) -Force
    $copiedAgents += $agentFile.Name
}
$legacyRouterToml = Join-Path $agentsDir "router.toml"
if (Test-Path $legacyRouterToml) {
    Remove-Item $legacyRouterToml -Force
}

# 3. Install or remove Router V5.3 hooks (PreToolUse, UserPromptSubmit, Stop)
$hooksJsonPath = Join-Path $CodexHome "hooks.json"
$pythonExe = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $pythonExe) { $pythonExe = "python" }

$stopTarget = Join-Path $hooksDir "router_v5_stop_telemetry.py"
$preTarget = Join-Path $hooksDir "router_v5_pre_tool_guard.py"
$promptTarget = Join-Path $hooksDir "router_v5_prompt_guard.py"

$stopCmd = ""
$hookStatus = "disabilitato (-NoTelemetry)"
if (-not $NoTelemetry) {
    $stopSrc = Join-Path $repoDir "config\hooks\router_v5_stop_telemetry.py"
    if (-not (Test-Path $stopSrc)) { throw "Stop hook script not found: $stopSrc" }
    Copy-Item $stopSrc $stopTarget -Force
    $stopCmd = "$pythonExe `"$stopTarget`""
    $hookStatus = "attivo (Stop hook a 0 token -> state_5.sqlite)"
} else {
    if (Test-Path $stopTarget) { Remove-Item $stopTarget -Force }
}

$preCmd = ""
$promptCmd = ""
$guardsStatus = "disabilitati (-NoGuards)"
if (-not $NoGuards) {
    $preSrc = Join-Path $repoDir "config\hooks\router_v5_pre_tool_guard.py"
    $promptSrc = Join-Path $repoDir "config\hooks\router_v5_prompt_guard.py"
    if (-not (Test-Path $preSrc)) { throw "PreToolUse guard script not found: $preSrc" }
    if (-not (Test-Path $promptSrc)) { throw "UserPromptSubmit guard script not found: $promptSrc" }
    Copy-Item $preSrc $preTarget -Force
    Copy-Item $promptSrc $promptTarget -Force
    $preCmd = "$pythonExe `"$preTarget`""
    $promptCmd = "$pythonExe `"$promptTarget`""
    $guardsStatus = "attivi (PreToolUse circuit breaker + UserPromptSubmit bloat alert)"
} else {
    if (Test-Path $preTarget) { Remove-Item $preTarget -Force }
    if (Test-Path $promptTarget) { Remove-Item $promptTarget -Force }
}

Update-CodexHooksJson `
    -HooksJsonPath $hooksJsonPath `
    -StopCommand $stopCmd `
    -InstallTelemetry (-not $NoTelemetry) `
    -PreToolCommand $preCmd `
    -PromptCommand $promptCmd `
    -InstallGuards (-not $NoGuards)

# 4. Render and install AGENTS.md routing policy block
$policySrc = Join-Path $repoDir "config\openai-delegation-v5.md"
if (-not (Test-Path $policySrc)) {
    throw "Policy template not found: $policySrc"
}
$policyText = [System.IO.File]::ReadAllText($policySrc, $utf8NoBom)
$liveStateDir = (Join-Path $CodexHome "router_v5_live") + "\"
$hooksDirWin = $hooksDir + "\"
$policyText = $policyText.Replace("{{ROUTER_DIR}}", $repoDir).Replace("{{CODEX_HOME}}/router_v5_live/", $liveStateDir).Replace("{{CODEX_HOME}}/hooks/", $hooksDirWin).Replace("{{CODEX_HOME}}", $CodexHome)

if ($NoTelemetry) {
    $policyText = [regex]::Replace($policyText, '(?m)^- \*\*Zero-Token Objective Telemetry\*\*:.*(?:\r?\n)?', '')
    $policyText = $policyText.TrimEnd("`r", "`n") + "`r`n- **Do NOT run shell commands to log routing telemetry.**"
}
if ($NoGuards) {
    $policyText = [regex]::Replace($policyText, '(?m)^- \*\*Session Bloat Alert\*\*:.*(?:\r?\n)?', '')
}

$policyText = $policyText.TrimEnd("`r", "`n")
$block = "<!-- CODEX-TOKEN-MINIMAL START -->`r`n$policyText`r`n<!-- CODEX-TOKEN-MINIMAL END -->"

$agentsMdPath = Join-Path $CodexHome "AGENTS.md"
if (Test-Path $agentsMdPath) {
    $existingAgentsMd = [System.IO.File]::ReadAllText($agentsMdPath, $utf8NoBom)
} else {
    $existingAgentsMd = ""
}

$markerPattern = '(?ms)<!-- CODEX-TOKEN-MINIMAL START -->.*?<!-- CODEX-TOKEN-MINIMAL END -->'
if ([regex]::IsMatch($existingAgentsMd, $markerPattern)) {
    $newAgentsMd = [regex]::Replace($existingAgentsMd, $markerPattern, [System.Text.RegularExpressions.MatchEvaluator]{ param($match) $block })
} elseif ([string]::IsNullOrWhiteSpace($existingAgentsMd)) {
    $newAgentsMd = $block
} else {
    $newAgentsMd = $existingAgentsMd.TrimEnd("`r", "`n") + "`r`n`r`n" + $block
}
[System.IO.File]::WriteAllText($agentsMdPath, $newAgentsMd.TrimEnd("`r", "`n") + "`r`n", $utf8NoBom)

# 5. Idempotently patch config.toml (unless -PolicyOnly)
$configPatched = $false
if (-not $PolicyOnly) {
    $configPath = Join-Path $CodexHome "config.toml"
    $existingConfig = ""
    if (Test-Path $configPath) {
        Copy-Item $configPath ($configPath + ".bak") -Force
        $existingConfig = [System.IO.File]::ReadAllText($configPath, $utf8NoBom)
    }

    $sectionMatch = [regex]::Match($existingConfig, '(?m)^\[')
    if ($sectionMatch.Success) {
        $preamble = $existingConfig.Substring(0, $sectionMatch.Index)
        $rest = $existingConfig.Substring($sectionMatch.Index)
    } else {
        $preamble = $existingConfig
        $rest = ""
    }

    $preamble = Set-TomlKeyInBlock -BlockText $preamble -Key "model_provider" -Line 'model_provider = "openai"'
    $preamble = Set-TomlKeyInBlock -BlockText $preamble -Key "model" -Line 'model = "gpt-6.1-terra"'
    $preamble = Set-TomlKeyInBlock -BlockText $preamble -Key "model_reasoning_effort" -Line 'model_reasoning_effort = "medium"'

    $combined = $preamble.TrimEnd("`r", "`n") + "`r`n`r`n" + $rest.TrimStart("`r", "`n")
    if ([string]::IsNullOrWhiteSpace($rest)) {
        $combined = $preamble.TrimEnd("`r", "`n") + "`r`n"
    }

    $combined = Remove-TomlSectionKey -TomlText $combined -SectionName "features" -Key "multi_agent"
    $combined = Set-TomlSectionKeys -TomlText $combined -SectionName "features" -KeyLines @{
        "codex_hooks" = "codex_hooks = true"
    }
    $combined = Set-TomlSectionKeys -TomlText $combined -SectionName "agents" -KeyLines @{
        "max_concurrent_threads_per_session" = "max_concurrent_threads_per_session = 3"
        "max_depth" = "max_depth = 1"
        "job_max_runtime_seconds" = "job_max_runtime_seconds = 900"
        "default_subagent_model" = 'default_subagent_model = "gpt-6-luna"'
        "default_subagent_reasoning_effort" = 'default_subagent_reasoning_effort = "medium"'
    }

    [System.IO.File]::WriteAllText($configPath, $combined.TrimStart("`r", "`n").TrimEnd("`r", "`n") + "`r`n", $utf8NoBom)
    $configPatched = $true
}

Write-Host ""
Write-Host "Codex Router V5.3 installato con successo!" -ForegroundColor Green
Write-Host "  Codex Home   : $CodexHome" -ForegroundColor Cyan
Write-Host "  Sub-agenti   : $($copiedAgents -join ', ')" -ForegroundColor Cyan
Write-Host "  Telemetria   : $hookStatus" -ForegroundColor Cyan
Write-Host "  Guardrail    : $guardsStatus" -ForegroundColor Cyan
Write-Host "  AGENTS.md    : aggiornato" -ForegroundColor Cyan
Write-Host "  config.toml  : $(if ($configPatched) { 'aggiornato (backup .bak salvato se preesistente)' } else { 'saltato (-PolicyOnly)' })" -ForegroundColor Cyan
Write-Host ""
Write-Host "Prossimo passo: riavvia Codex e apri una NUOVA chat (consigliato: permessi 'Accesso completo')." -ForegroundColor Yellow
