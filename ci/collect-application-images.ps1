#requires -Version 5.1
<#
.SYNOPSIS
Build images.txt for the GitLab build-offline-bundle job.
.EXAMPLE
./ci/collect-application-images.ps1 -Packages examples/sdku/application-packages,examples/szi/application-packages -Output images.txt
.EXAMPLE
./ci/collect-application-images.ps1 -Full -Output inventory.txt
#>
[CmdletBinding()]
param(
    [Parameter(Position = 0)]
    [string[]]$Packages,
    [Alias('o')]
    [string]$Output = 'images.txt',
    [switch]$Full
)

$ErrorActionPreference = 'Stop'

function Get-PackageImage {
    param([string]$Source)

    $text = Get-Content -LiteralPath $Source -Raw -Encoding UTF8
    if ($text -and $text.TrimStart().StartsWith('{')) {
        return ($text | ConvertFrom-Json).platform_application_definition.defaults.image
    }

    # Follow the block mappings in role defaults, ignoring image keys in nested settings.
    $parents = [System.Collections.Stack]::new()
    foreach ($line in $text -split '\r?\n') {
        if ($line -match '^\s*(#.*)?$') { continue }
        $indent = $line.Length - $line.TrimStart().Length
        while ($parents.Count -and $parents.Peek().Indent -ge $indent) {
            [void]$parents.Pop()
        }
        if ($line -cnotmatch '^ *["'']?([a-zA-Z0-9_-]+)["'']?\s*:\s*(.*)$') { continue }
        $key = $Matches[1]
        $value = $Matches[2] -replace '\s+#.*$', ''
        if ($parents.Count) { $key = $parents.Peek().Path + '.' + $key }
        if ($key -ceq 'platform_application_definition.defaults.image') {
            if ($value -cmatch '^([''"]?)([^''"\s#]+)\1\s*$') { return $Matches[2] }
            throw "Expected a literal image reference in $Source"
        }
        $parents.Push(@{Indent = $indent; Path = $key})
    }
}

if (-not $Packages) {
    $examples = Join-Path (Split-Path -Parent $PSScriptRoot) 'examples'
    $Packages = Get-ChildItem -LiteralPath $examples -Directory | ForEach-Object {
        $directory = Join-Path $_.FullName 'application-packages'
        if (Test-Path -LiteralPath $directory -PathType Container) { $directory }
    }
}

$registries = 'evoscada-docker.artifacts.tn.tngrp.ru', 'evoscada-docker.artifact.stn.tngrp.ru'
$images = [System.Collections.Generic.SortedSet[string]]::new([StringComparer]::Ordinal)
$comments = [System.Collections.Generic.SortedSet[string]]::new([StringComparer]::Ordinal)
foreach ($root in $Packages) {
    $directory = (Get-Item -LiteralPath $root).FullName
    $pattern = Join-Path ([WildcardPattern]::Escape($directory)) '*/*/application.yml'
    $manifests = Get-ChildItem -Path $pattern -File
    if (-not $manifests) { throw "No application packages found in $root" }
    foreach ($manifest in $manifests) {
        $name = $manifest.Directory.Parent.Name
        $source = Join-Path $manifest.Directory.FullName "roles/application_$name/defaults/main.yml"
        $image = Get-PackageImage -Source $source
        if ($image -isnot [string] -or $image -notmatch '^\S+$') {
            throw "Missing or invalid platform_application_definition.defaults.image in $source"
        }
        if (-not $Full) {
            if ($image.StartsWith('example.invalid/')) {
                [void]$comments.Add("# Placeholder: $image")
                Write-Warning "Skipping placeholder $image"
                continue
            }
            $parts = $image -split '/', 2
            if ($parts.Count -eq 2) {
                if ($parts[0] -cin $registries) {
                    $image = $parts[1]
                } elseif ($parts[0] -match '[.:]|^localhost$') {
                    throw "Unexpected registry in $source. Use -Full for inventory."
                }
            }
            if ($image -cnotmatch '^[a-z0-9][a-z0-9._/-]*:[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$') {
                throw "Expected repository:tag in $source"
            }
        }
        [void]$images.Add($image)
    }
}
if (-not $images.Count) { throw 'No application images found' }
$destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
$lines = @($images) + @($comments)
[IO.File]::WriteAllText($destination, ($lines -join "`n") + "`n", [Text.UTF8Encoding]::new($false))
Write-Output "${destination}: $($images.Count) unique images"
