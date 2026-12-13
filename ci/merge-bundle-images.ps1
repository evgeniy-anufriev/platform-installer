#requires -Version 5.1
<#
.SYNOPSIS
Transfer the packed image index between builder-generated bundle manifests.
.EXAMPLE
.\ci\merge-bundle-images.ps1 -OldManifest .\old\manifest.yaml -NewManifest .\execution-bundle\manifest.yaml
.DESCRIPTION
Use the unchanged offline-images.tar.gz from the old bundle. Only its length
is checked when present. No Docker, YAML module or archive extraction needed.
Work on an unpacked copy, never on a published cache. The backup is placed
outside the bundle. Existing packed image entries are replaced, not appended.
#>
[CmdletBinding(SupportsShouldProcess)]
param(
    [Parameter(Mandatory)][string]$OldManifest,
    [Parameter(Mandatory)][string]$NewManifest
)
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$prefix = 'runtime/artifacts/offline-images/'
$ordinal = [StringComparer]::Ordinal

function Read-BundleIndex([string]$Text) {
    # PyYAML writes top-level keys without indentation, and list items with "- ".
    $sections = [ordered]@{}
    foreach ($block in ($Text.Replace("`r`n", "`n") -csplit '(?m)(?=^[A-Za-z][A-Za-z0-9]*:)')) {
        if (!$block) { continue }
        if ($block -cnotmatch '^([A-Za-z][A-Za-z0-9]*):' -or $sections.Contains($Matches[1])) {
            throw 'Unexpected or duplicate YAML key. Use a builder-generated manifest.'
        }
        $sections.Add($Matches[1], $block.TrimEnd("`n"))
    }
    if ($sections['kind'] -cne 'kind: ExecutionRuntimeBundle' -or
        $sections['apiVersion'] -cne 'apiVersion: platform.installer/execution-bundle/v1alpha1' -or
        $sections['components'] -cnotmatch '^components:\n- path: ') {
        throw 'Expected an ExecutionRuntimeBundle v1alpha1 manifest from the bundle builder.'
    }
    $files = [Collections.Generic.SortedDictionary[string,string]]::new($ordinal)
    foreach ($entry in ($sections['components'].Substring("components:`n".Length) -csplit '(?m)(?=^- path: )')) {
        if (!$entry) { continue }
        $lines = $entry.TrimEnd("`n").Split("`n")
        if ($lines.Count -ne 3 -or $lines[0] -cnotmatch '^- path: (.+)$') {
            throw 'Unsupported component layout.'
        }
        $name = $Matches[1]
        if ($name.StartsWith("'") -and $name.EndsWith("'")) {
            $name = $name.Substring(1, $name.Length - 2).Replace("''", "'")
        } elseif ($name.StartsWith('"')) { $name = ConvertFrom-Json -InputObject $name }
        if ($entry -cnotmatch '(?m)^  size: [0-9]+$' -or
            $entry -cnotmatch '(?m)^  sha256: sha256:[0-9a-f]{64}$' -or
            $name -ceq 'offline-images.tar.gz') { throw "Invalid component: $name" }
        $files.Add($name, $entry.TrimEnd("`n"))
    }
    return @{Sections=$sections; Files=$files}
}

$source = Get-Item -LiteralPath $OldManifest
$target = Get-Item -LiteralPath $NewManifest
if ($source.FullName -eq $target.FullName -or $source.PSIsContainer -or $target.PSIsContainer -or
    ($target.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
    throw 'Specify two different manifest files. The destination must be a regular file.'
}
$original = [IO.File]::ReadAllText($target.FullName, $utf8)
$old = Read-BundleIndex ([IO.File]::ReadAllText($source.FullName, $utf8))
$new = Read-BundleIndex $original
$archive = [string]$old.Sections['imageArchive']
$images = [string]$old.Sections['containerImages']
if ($archive -cnotmatch '(?m)^  path: offline-images\.tar\.gz$' -or
    $archive -cnotmatch '(?m)^  sha256: sha256:[0-9a-f]{64}$' -or
    $archive -cnotmatch '(?m)^  size: ([1-9][0-9]*)$') {
    throw 'Old manifest must describe a packed offline-images.tar.gz.'
}
$expectedSize = [long]$Matches[1]
$archivePath = Join-Path $target.DirectoryName 'offline-images.tar.gz'
if (Test-Path -LiteralPath $archivePath) {
    $file = Get-Item -LiteralPath $archivePath
    if ($file.PSIsContainer -or ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
        $file.Length -ne $expectedSize) { throw "Archive must be a regular file of $expectedSize bytes." }
} else {
    Write-Warning "Place the unchanged archive ($expectedSize bytes) at $archivePath before use."
}
if (Test-Path -LiteralPath (Join-Path $target.DirectoryName 'runtime/artifacts/offline-images')) {
    throw 'Destination contains unpacked images. Use a clean base bundle.'
}
$refs = [Collections.Generic.HashSet[string]]::new($ordinal)
$entries = [regex]::Matches($images, '(?m)^- [^\n]+(?:\n +[^\n]+)*')
if (!$entries.Count) { throw 'Empty containerImages in old manifest.' }
foreach ($entry in $entries) {
    $links = [regex]::Matches($entry.Value, '(?m)^(?:- |  )archiveRef: (runtime/artifacts/offline-images/[A-Za-z0-9_.-]+\.tar)$')
    if ($links.Count -ne 1 -or $entry.Value -cnotmatch '(?m)^(?:- |  )imageId: sha256:[0-9a-f]{64}$' -or
        $entry.Value -cnotmatch '(?m)^(?:- |  )reference: \S') { throw 'Invalid packed image record.' }
    $ref = $links[0].Groups[1].Value
    if (!$old.Files.ContainsKey($ref)) { throw "Missing image component: $ref" }
    [void]$refs.Add($ref)
}
foreach ($name in $old.Files.Keys) {
    if ($name.StartsWith($prefix, [StringComparison]::Ordinal) -and !$refs.Contains($name)) {
        throw "Unreferenced old image component: $name"
    }
}
if ([string]$new.Sections['artifactSources'] -cmatch 'runtime/artifacts/offline-images/') {
    throw 'Destination artifactSources conflict with packed images.'
}
foreach ($name in @($new.Files.Keys)) {
    if ($name.StartsWith($prefix, [StringComparison]::Ordinal)) { [void]$new.Files.Remove($name) }
}
foreach ($ref in $refs) { $new.Files.Add($ref, $old.Files[$ref]) }
$new.Sections['components'] = "components:`n" + ($new.Files.Values -join "`n")
$new.Sections['containerImages'] = $images
$new.Sections['imageArchive'] = $archive
$result = ($new.Sections.Values -join "`n") + "`n"
if ($original.Contains("`r`n")) { $result = $result.Replace("`n", "`r`n") }
if ($result -ceq $original) { Write-Host 'Image index already up to date.'; return }
if (!$PSCmdlet.ShouldProcess($target.FullName, "Import $($entries.Count) images from $($refs.Count) TAR files")) { return }
$id = [guid]::NewGuid().ToString('N')
$backup = $target.DirectoryName + ".manifest.$id.bak"
$temp = $target.FullName + ".$id.tmp"
try {
    [IO.File]::WriteAllText($temp, $result, $utf8)
    if ([IO.File]::ReadAllText($target.FullName, $utf8) -cne $original) { throw 'Destination changed during merge.' }
    [IO.File]::Replace($temp, $target.FullName, $backup)
} finally {
    if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
}
Write-Host "Backup: $backup"
Write-Host "Updated $($target.FullName): $($entries.Count) images, $($refs.Count) TAR files."
