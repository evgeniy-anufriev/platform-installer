#requires -Version 7.3
<#
.SYNOPSIS
Rebuild the offline image index of an execution bundle from its Docker-save archives.
.EXAMPLE
./ci/restore-bundle-manifest.ps1 -Bundle ./execution-bundle
.EXAMPLE
./ci/restore-bundle-manifest.ps1 -Bundle ./offline/execution-runtime-bundle.tar.gz -Output ./manifest.yaml
.EXAMPLE
./ci/restore-bundle-manifest.ps1 -Bundle ./execution-bundle -BaseManifest ./original/manifest.yaml
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)]
    [string]$Bundle,
    [string]$Output,
    [string]$BaseManifest
)

$ErrorActionPreference = 'Stop'
$utf8 = [Text.UTF8Encoding]::new($false, $true)
$ordinal = [StringComparer]::Ordinal
$components = [Collections.Generic.SortedDictionary[string,object]]::new($ordinal)
$images = [Collections.Generic.SortedDictionary[string,object]]::new($ordinal)
$imagePattern = '^runtime/artifacts/offline-images/[^/\\]+\.(tar|tar\.gz|tgz)$'

function Get-Digest([IO.Stream]$Stream) {
    'sha256:' + [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($Stream)).ToLowerInvariant()
}

function Read-Bytes([IO.Stream]$Stream, [long]$Length) {
    if ($Length -gt 8MB) { throw 'JSON metadata exceeds 8 MiB' }
    $bytes = [byte[]]::new($Length)
    if ($Length) { $Stream.ReadExactly($bytes, 0, $bytes.Length) }
    return ,$bytes
}

function Get-ImageReference([string]$Name) {
    if ($Name -cnotmatch '^[a-z0-9][a-z0-9._:/-]*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?$') {
        throw "Invalid Docker tag: $Name"
    }
    $parts = $Name.Split('/', 2)
    if ($parts.Count -eq 1) { $Name = "docker.io/library/$Name" }
    elseif ($parts[0] -notmatch '[.:]|^localhost$') { $Name = "docker.io/$Name" }
    if ($Name.Split('/')[-1] -notmatch ':') { $Name += ':latest' }
    return $Name
}

function Read-ImageArchive([IO.Stream]$Source, [string]$Path) {
    # Hash the original TAR bytes while reading the entries, including any padding.
    $hash = [Security.Cryptography.SHA256]::Create()
    $raw = [Security.Cryptography.CryptoStream]::new($Source, $hash, 'Read', $true)
    $data = $raw
    if ($Path -cmatch '\.(tar\.gz|tgz)$') {
        $data = [IO.Compression.GZipStream]::new($raw, [IO.Compression.CompressionMode]::Decompress, $true)
    }
    $reader = [System.Formats.Tar.TarReader]::new($data, $true)
    $digests = [Collections.Generic.Dictionary[string,string]]::new($ordinal)
    $configs = [Collections.Generic.Dictionary[string,object]]::new($ordinal)
    $entries = $null
    try {
        while ($null -ne ($entry = $reader.GetNextEntry())) {
            if ($entry.EntryType -eq 'Directory') { continue }
            $name = $entry.Name
            if ($entry.EntryType -notin 'RegularFile','V7RegularFile' -or $digests.ContainsKey($name) -or
                $name -match '\\|(^|/)(\.{1,2}|)(/|$)') { throw "Invalid Docker TAR entry in $Path" }
            $body = $entry.DataStream ?? [IO.Stream]::Null
            if ($entry.Length -le 8MB -and $name -cmatch '(\.json$|^blobs/sha256/[0-9a-f]{64}$)') {
                $bytes = Read-Bytes $body $entry.Length
                $digests[$name] = Get-Digest ([IO.MemoryStream]::new($bytes))
                if ($name -ceq 'manifest.json') {
                    $entries = ConvertFrom-Json -InputObject $utf8.GetString($bytes) -AsHashtable -NoEnumerate
                } elseif ($bytes.Length -and $bytes[0] -eq 123) {
                    $config = ConvertFrom-Json -InputObject $utf8.GetString($bytes) -AsHashtable
                    if ($config.rootfs) { $configs[$name] = $config }
                }
            } else {
                $digests[$name] = Get-Digest $body
            }
        }
        $data.CopyTo([IO.Stream]::Null)
        $raw.CopyTo([IO.Stream]::Null)
        $archiveHash = 'sha256:' + [Convert]::ToHexString($hash.Hash).ToLowerInvariant()
    } finally {
        $reader.Dispose()
        if ($data -ne $raw) { $data.Dispose() }
        $raw.Dispose()
        $hash.Dispose()
    }
    if ($entries -isnot [array] -or !$entries.Count) { throw "Missing Docker manifest in $Path" }
    foreach ($entry in $entries) {
        $config = $configs[$entry.Config]
        if (!$config -or $config.os -cne 'linux' -or $config.architecture -cnotin 'amd64','arm64' -or
            $entry.RepoTags -isnot [array] -or !$entry.RepoTags.Count -or
            $entry.Layers.Count -ne $config.rootfs.diff_ids.Count) { throw "Invalid image metadata in $Path" }
        for ($i = 0; $i -lt $entry.Layers.Count; $i++) {
            $layer = $entry.Layers[$i]
            if (!$digests.ContainsKey($layer) -or $digests[$layer] -cne $config.rootfs.diff_ids[$i]) {
                throw "Layer checksum mismatch in $Path"
            }
        }
        $platform = [ordered]@{os='linux'; architecture=$config.architecture}
        if ($config.variant) { $platform.variant = $config.variant }
        foreach ($tag in $entry.RepoTags) {
            $ref = Get-ImageReference $tag
            $key = "$ref|$($config.architecture)|$($config.variant)"
            if ($images.ContainsKey($key)) { throw "Ambiguous image: $ref" }
            $images[$key] = [ordered]@{
                reference=$ref; platform=$platform; imageId=$digests[$entry.Config]; archiveRef=$Path
            }
            Write-Host "  $ref"
        }
    }
    return $archiveHash
}

function Read-Component([string]$Path, [IO.Stream]$Stream, [long]$Size) {
    if ($Path -match '\\|(^|/)(\.{1,2}|)(/|$)' -or $components.ContainsKey($Path)) {
        throw "Duplicate or unsafe path: $Path"
    }
    if ($Path -ceq 'manifest.yaml') {
        if ($null -ne $script:original) { throw 'Duplicate bundle manifest' }
        $script:original = $utf8.GetString((Read-Bytes $Stream $Size))
        return
    }
    if ($Path -cmatch $imagePattern) {
        Write-Host ("Reading {0} ({1:N2} GiB)" -f $Path, ($Size / 1GB))
        $digest = Read-ImageArchive $Stream $Path
    } else {
        $digest = Get-Digest $Stream
    }
    $components[$Path] = [ordered]@{path=$Path; sha256=$digest; size=$Size}
}

$original = $null
$source = Get-Item -LiteralPath $Bundle -Force
if ($source.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Bundle link is not allowed' }
if ($source.PSIsContainer) {
    if (Test-Path -LiteralPath (Join-Path $source.FullName 'offline-images')) {
        throw 'Move offline-images into runtime/artifacts/ before running this script.'
    }
    $destination = Join-Path $source.FullName 'manifest.yaml'
    foreach ($file in Get-ChildItem -LiteralPath $source.FullName -Recurse -Force) {
        if ($file.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw "Link in bundle: $file" }
        if ($file.PSIsContainer) { continue }
        $relative = [IO.Path]::GetRelativePath($source.FullName, $file.FullName).Replace('\','/')
        $stream = $file.OpenRead()
        try { Read-Component $relative $stream $stream.Length } finally { $stream.Dispose() }
    }
} else {
    $destination = $source.FullName + '.manifest.yaml'
    $stream = $source.OpenRead()
    $gzip = [IO.Compression.GZipStream]::new($stream, [IO.Compression.CompressionMode]::Decompress)
    $tar = [System.Formats.Tar.TarReader]::new($gzip)
    try {
        while ($null -ne ($member = $tar.GetNextEntry())) {
            if ($member.EntryType -eq 'Directory') { continue }
            if ($member.EntryType -notin 'RegularFile','V7RegularFile' -or
                $member.Name -cnotmatch '^execution-bundle/(.+)$') { throw "Invalid entry: $($member.Name)" }
            Read-Component $Matches[1] ($member.DataStream ?? [IO.Stream]::Null) $member.Length
        }
        $gzip.CopyTo([IO.Stream]::Null)
    } finally { $tar.Dispose(); $gzip.Dispose(); $stream.Dispose() }
}
if (!$images.Count) { throw 'No Docker archives found in runtime/artifacts/offline-images/' }
if ($BaseManifest) { $original = [IO.File]::ReadAllText((Resolve-Path -LiteralPath $BaseManifest).Path, $utf8) }
if (!$original) { throw 'Provide -BaseManifest from the same GitLab build' }

# The builder writes a fixed YAML header, then components and optional containerImages.
$text = $original.Replace("`r`n", "`n")
$sections = $text -csplit '(?m)^components:\n'
if ($sections.Count -ne 2 -or $sections[0] -cnotmatch '(?m)^kind: ExecutionRuntimeBundle$' -or
    $sections[0] -cnotmatch '(?m)^apiVersion: platform.installer/execution-bundle/v1alpha1$') {
    throw 'Expected a manifest generated by build_execution_runtime_bundle.py'
}
$body = ($sections[1] -csplit '(?m)^containerImages:')[0].TrimEnd()
$known = [Collections.Generic.HashSet[string]]::new($ordinal)
foreach ($block in ($body -csplit '(?m)(?=^- path: )')) {
    if (!$block) { continue }
    if ($block.TrimEnd() -cnotmatch '^- path: (.+)\n  sha256: (sha256:[0-9a-f]{64})\n  size: ([0-9]+)$') {
        throw 'Unsupported component record in base manifest'
    }
    $name = $Matches[1]
    if ($name.StartsWith("'") -and $name.EndsWith("'")) {
        $name = $name.Substring(1, $name.Length - 2).Replace("''", "'")
    }
    $item = $components[$name]
    if (!$known.Add($name) -or !$item -or $item.sha256 -cne $Matches[2] -or $item.size -ne [long]$Matches[3]) {
        throw "Missing, duplicate or modified component: $name"
    }
}
$lines = [Collections.Generic.List[string]]::new()
$lines.Add($sections[0] + 'components:')
foreach ($item in $components.Values) {
    if (!$known.Contains($item.path) -and $item.path -cnotmatch $imagePattern) {
        throw "Unlisted component: $($item.path)"
    }
    $pathValue = $item.path
    if ($pathValue -match '[:#\s]') { $pathValue = "'" + $pathValue.Replace("'", "''") + "'" }
    $lines.Add("- path: $pathValue")
    $lines.Add("  sha256: $($item.sha256)")
    $lines.Add("  size: $($item.size)")
}
$lines.Add('containerImages:')
foreach ($item in $images.Values) { $lines.Add('- ' + (ConvertTo-Json $item -Compress -Depth 5)) }
if ($Output) { $destination = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output) }
$temp = $destination + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
try {
    [IO.File]::WriteAllLines($temp, $lines, $utf8)
    if ($source.PSIsContainer -and !$Output -and [IO.File]::Exists($destination)) {
        $backup = $source.FullName + '.manifest.' + [guid]::NewGuid().ToString('N') + '.bak'
        [IO.File]::Replace($temp, $destination, $backup)
        Write-Host "Backup: $backup"
    } else {
        [IO.File]::Move($temp, $destination)
    }
} finally {
    if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
}
Write-Host "Manifest: $destination ($($images.Count) image references)"
