param(
    [string]$DatabasePath,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot 'inventory')
)

$ErrorActionPreference = 'Stop'
if (-not $DatabasePath) {
    $sharedPaths = Get-ItemProperty 'HKCU:\Software\Image-Line\Shared\Paths' -ErrorAction SilentlyContinue
    $sharedData = $sharedPaths.'Shared data'
    if (-not $sharedData) {
        $sharedData = Join-Path ([Environment]::GetFolderPath('MyDocuments')) 'Image-Line'
    }
    $DatabasePath = Join-Path $sharedData 'FL Studio\Presets\Plugin database'
}
$installedPath = Join-Path $DatabasePath 'Installed'
if (-not (Test-Path -LiteralPath $installedPath -PathType Container)) {
    throw "FL Studio plugin database not found: $installedPath"
}

$flPaths = Get-ItemProperty 'HKCU:\Software\Image-Line\Shared\Paths' -ErrorAction SilentlyContinue
$flInstallPath = $flPaths.'Install path'
function Expand-PluginPath([string]$Value) {
    $expanded = $Value.Replace('%FLPluginDBPath%', $DatabasePath)
    if ($flInstallPath) { $expanded = $expanded.Replace('%FLPath%', $flInstallPath) }
    return [Environment]::ExpandEnvironmentVariables($expanded)
}

$plugins = @(foreach ($role in @('Effects', 'Generators')) {
    foreach ($format in @('VST', 'VST3', 'CLAP')) {
        $formatPath = Join-Path $installedPath "$role\$format"
        if (-not (Test-Path -LiteralPath $formatPath -PathType Container)) { continue }
        foreach ($metadata in Get-ChildItem -LiteralPath $formatPath -Filter '*.nfo' -Recurse -File -Force) {
            $fields = @{}
            foreach ($line in Get-Content -LiteralPath $metadata.FullName) {
                if ($line -match '^([^=]+)=(.*)$') { $fields[$Matches[1]] = $Matches[2] }
            }
            $indices = @($fields.Keys | ForEach-Object {
                if ($_ -match '^ps_file_filename_(\d+)$') { [int]$Matches[1] }
            } | Sort-Object)
            foreach ($index in $indices) {
                $binaryPath = Expand-PluginPath $fields["ps_file_filename_$index"]
                $presetPath = if ($fields['ps_presetfilename']) {
                    Expand-PluginPath $fields['ps_presetfilename']
                } else { $null }
                $compatibility = @()
                if ($fields["ps_compatibility_$index"]) {
                    $compatibility = @($fields["ps_compatibility_$index"].Split(',') | Where-Object { $_ })
                }
                [pscustomobject][ordered]@{
                    name = $fields['ps_name']
                    plugin_name = $fields["ps_file_name_$index"]
                    vendor = $fields["ps_file_vendorname_$index"]
                    format = $(if ($format -eq 'VST') { 'VST2' } else { $format })
                    role = $role
                    bits = $fields["ps_file_bitsize_$index"]
                    architecture = $fields["ps_file_arch_$index"]
                    plugin_id = $fields["ps_file_guid_$index"]
                    plugin_id_namespace = $(if ($format -eq 'VST3') { 'FL VST3 GUID' } else { "FL $format metadata" })
                    category = $fields["ps_file_category_$index"]
                    binary_path = $binaryPath
                    binary_exists = (Test-Path -LiteralPath $binaryPath)
                    preset_path = $presetPath
                    preset_exists = [bool]($presetPath -and (Test-Path -LiteralPath $presetPath -PathType Leaf))
                    compatibility_ids = $compatibility
                    scan_flags = $fields["ps_file_scanflags_$index"]
                    source_metadata = $metadata.FullName
                    au_state_conversion = 'untested'
                    automation_conversion = 'untested'
                }
            }
        }
    }
})
$plugins = @($plugins | Sort-Object vendor, name, format, binary_path, plugin_id -Unique)

$scanRoots = @(
    (Join-Path $env:ProgramFiles 'Common Files\VST3'),
    (Join-Path $env:ProgramFiles 'Common Files\VST2'),
    (Join-Path $env:ProgramFiles 'VstPlugins'),
    (Join-Path $env:ProgramFiles 'Common Files\CLAP')
)
$logPath = Join-Path (Split-Path $DatabasePath -Parent | Split-Path -Parent) 'Support\Logs'
$latestLog = Get-ChildItem -LiteralPath $logPath -Filter 'PluginManager*.log' -File -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if ($latestLog) {
    foreach ($line in Get-Content -LiteralPath $latestLog.FullName) {
        if ($line -match '\[(?:VST3|VST|CLAP)\] (.+?)(?:\s*)$') {
            $candidate = $Matches[1].Trim()
            if (Test-Path -LiteralPath $candidate -PathType Container) { $scanRoots += $candidate }
        }
    }
}
$scanRoots = @($scanRoots | Where-Object { Test-Path -LiteralPath $_ -PathType Container } |
    ForEach-Object { $_.TrimEnd('\', '/') } | Sort-Object -Unique)
$unlisted = @(foreach ($root in $scanRoots) {
    Get-ChildItem -LiteralPath $root -Recurse -ErrorAction Stop | Where-Object {
        $_.Extension -in @('.vst3', '.dll', '.clap') -and
        $_.FullName -notmatch '\.vst3[\\/]' -and
        $_.FullName -notin $plugins.binary_path
    } | ForEach-Object {
        [pscustomobject]@{
            path = $_.FullName
            status = 'File found without a matching FL database entry; may be a helper library, not a plugin.'
        }
    }
})
$nativeCount = @(foreach ($role in @('Effects', 'Generators')) {
    $nativePath = Join-Path $installedPath "$role\Fruity"
    if (Test-Path -LiteralPath $nativePath) {
        Get-ChildItem -LiteralPath $nativePath -Filter '*.nfo' -File -Recurse -Force
    }
}).Count

New-Item -ItemType Directory -Path $OutputDirectory -Force | Out-Null
$report = [ordered]@{
    schema_version = 1
    platform = 'Windows'
    generated_at = (Get-Date).ToString('o')
    database_path = $DatabasePath
    target_count = $plugins.Count
    target_files_present = @($plugins | Where-Object binary_exists).Count
    native_database_entries_excluded = $nativeCount
    inspected_binary_roots = $scanRoots
    limitations = @(
        'Inventory reads existing FL Studio metadata and checks file presence; plugins are not loaded or rescanned.',
        'Windows IDs and compatibility IDs are copied from FL Studio; they do not establish AU compatibility.',
        'AU component identifiers, preset conversion, and automation mapping require source Mac projects and validation.',
        'Only database entries and the listed binary folders are inspected; other custom folders may contain more plugins.'
    )
    plugins = $plugins
    files_without_database_entries = @($unlisted | Sort-Object path -Unique)
}
$report | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath (Join-Path $OutputDirectory 'windows-plugins.json') -Encoding UTF8
$plugins | Select-Object name, vendor, format, role, bits, plugin_id, plugin_id_namespace, binary_exists, binary_path,
    preset_exists, preset_path, au_state_conversion, automation_conversion,
    @{Name='compatibility_ids'; Expression={ $_.compatibility_ids -join ';' }}, source_metadata |
    Export-Csv -LiteralPath (Join-Path $OutputDirectory 'windows-plugins.csv') -NoTypeInformation -Encoding UTF8

$lines = @(
    '# Windows plugin targets for FL Studio projects',
    '',
    "Generated: $($report.generated_at)",
    '',
    "Found **$($plugins.Count) VST/CLAP target entries**, with **$($report.target_files_present) target files present**. Excluded $nativeCount FL native database entries and duplicate New/favorite listings.",
    '',
    'This is a destination inventory. AU preset transfer and automation conversion have not been tested for any entry. Plugin file presence does not confirm that a plugin loads or is activated.',
    '',
    '| Vendor | Plugin | Format | Role | File present |',
    '| --- | --- | --- | --- | --- |'
)
foreach ($plugin in $plugins) {
    $vendorCell = ([string]$plugin.vendor).Replace('|', '\|')
    $nameCell = ([string]$plugin.name).Replace('|', '\|')
    $presentCell = if ($plugin.binary_exists) { 'Yes' } else { 'No' }
    $lines += "| $vendorCell | $nameCell | $($plugin.format) | $($plugin.role) | $presentCell |"
}
$lines += @('', '## Scope and next step', '')
$lines += $report.limitations | ForEach-Object { "- $_" }
$lines += @('', 'The JSON and CSV include plugin IDs, paths, and metadata sources for future matching. No AU identifiers or conversion support have been inferred from product names.')
if ($unlisted.Count) {
    $lines += @('', '## Files without database entries', '')
    $lines += $unlisted | ForEach-Object { '- `' + $_.path + '`' }
}
$lines | Set-Content -LiteralPath (Join-Path $OutputDirectory 'windows-plugins.md') -Encoding UTF8
$plugins | Group-Object vendor | Select-Object Name,Count | Format-Table -AutoSize
Write-Output "Targets: $($plugins.Count); files present: $($report.target_files_present); unlisted files: $($unlisted.Count)"
Write-Output "Inventory saved to $OutputDirectory"
