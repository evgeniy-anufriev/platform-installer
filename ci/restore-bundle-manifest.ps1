#requires -Version 5.1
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

# Windows PowerShell lacks System.Formats.Tar. Expose one bounded entry stream
# at a time so nested Docker archives never need a second copy on disk.
if (-not ('System.Formats.Tar.TarReader' -as [type]) -and -not ('BundleTarStream' -as [type])) {
    Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;

public sealed class BundleTarStream : Stream {
    readonly Stream source;
    readonly byte[] header = new byte[512];
    readonly UTF8Encoding utf8 = new UTF8Encoding(false, true);
    long remaining, length;
    public string Name { get; private set; }
    public string EntryType { get; private set; }
    public Stream DataStream { get { return this; } }
    public BundleTarStream(Stream input) { source = input; }

    void Fill(byte[] buffer, int count) {
        int offset = 0;
        while (offset < count) {
            int n = source.Read(buffer, offset, count - offset);
            if (n == 0) throw new EndOfStreamException("Truncated TAR");
            offset += n;
        }
    }

    string Field(int offset, int count) {
        int end = Array.IndexOf(header, (byte)0, offset, count);
        return utf8.GetString(header, offset, end < 0 ? count : end - offset);
    }

    public BundleTarStream GetNextEntry() {
        string longName = null;
        long? paxSize = null;
        for (;;) {
            if (remaining != 0) throw new InvalidDataException("Incomplete TAR entry");
            Fill(header, (int)((512 - length % 512) % 512));
            Fill(header, 512);
            int sum = 0;
            for (int i = 0; i < 512; i++) sum += header[i];
            if (sum == 0) return null;
            for (int i = 148; i < 156; i++) sum += 32 - header[i];
            if (sum != Convert.ToInt32(Field(148, 8).Trim(), 8))
                throw new InvalidDataException("Invalid TAR checksum");
            char kind = (char)header[156];
            length = Convert.ToInt64(Field(124, 12).Trim(), 8);
            if (kind == 'x' || kind == 'L') {
                if (length < 0 || length > 1048576) throw new InvalidDataException("Invalid TAR metadata");
                byte[] meta = new byte[(int)length];
                Fill(meta, meta.Length);
                if (kind == 'L') longName = utf8.GetString(meta).TrimEnd('\0');
                else {
                    for (int pos = 0; pos < meta.Length;) {
                        int space = Array.IndexOf(meta, (byte)32, pos);
                        if (space < 0) throw new InvalidDataException("Invalid PAX header");
                        int size = int.Parse(utf8.GetString(meta, pos, space - pos));
                        if (size <= space - pos + 2 || size > meta.Length - pos || meta[pos+size-1] != 10)
                            throw new InvalidDataException("Invalid PAX record");
                        string value = utf8.GetString(meta, space+1, pos+size-space-2);
                        if (value.StartsWith("path=")) longName = value.Substring(5);
                        if (value.StartsWith("size=")) paxSize = long.Parse(value.Substring(5));
                        pos += size;
                    }
                }
                continue;
            }
            length = paxSize ?? length;
            if (length < 0 || (kind != '0' && kind != '\0' && kind != '5') || (kind == '5' && length != 0))
                throw new InvalidDataException("Unsupported TAR entry");
            string prefix = Field(257, 6) == "ustar" ? Field(345, 155) : "";
            Name = longName ?? (prefix.Length == 0 ? "" : prefix + "/") + Field(0, 100);
            EntryType = kind == '5' ? "Directory" : "RegularFile";
            remaining = length;
            return this;
        }
    }

    public override int Read(byte[] buffer, int offset, int count) {
        if (remaining == 0 || count == 0) return 0;
        int n = source.Read(buffer, offset, (int)Math.Min(remaining, count));
        if (n == 0) throw new EndOfStreamException("Truncated TAR entry");
        remaining -= n;
        return n;
    }
    public override long Length { get { return length; } }
    public override long Position { get { return length - remaining; } set { throw new NotSupportedException(); } }
    public override bool CanRead { get { return true; } }
    public override bool CanWrite { get { return false; } }
    public override bool CanSeek { get { return false; } }
    public override void Flush() {}
    public override long Seek(long offset, SeekOrigin origin) { throw new NotSupportedException(); }
    public override void SetLength(long value) { throw new NotSupportedException(); }
    public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
}
'@
}

function New-BundleTarReader([IO.Stream]$Stream) {
    if ('System.Formats.Tar.TarReader' -as [type]) {
        return [System.Formats.Tar.TarReader]::new($Stream, $true)
    }
    return [BundleTarStream]::new($Stream)
}

function Get-Digest([IO.Stream]$Stream) {
    $sha = [Security.Cryptography.SHA256]::Create()
    try { 'sha256:' + [BitConverter]::ToString($sha.ComputeHash($Stream)).Replace('-', '').ToLowerInvariant() }
    finally { $sha.Dispose() }
}

function Read-Bytes([IO.Stream]$Stream, [long]$Length) {
    if ($Length -gt 8MB) { throw 'JSON metadata exceeds 8 MiB' }
    $bytes = [byte[]]::new($Length)
    $offset = 0
    while ($offset -lt $Length) {
        $count = $Stream.Read($bytes, $offset, $bytes.Length - $offset)
        if (!$count) { throw 'Truncated metadata' }
        $offset += $count
    }
    return ,$bytes
}

function Get-ImageReference([string]$Name) {
    if ($Name -cnotmatch '^[a-z0-9][a-z0-9._:/-]*(?::[A-Za-z0-9_][A-Za-z0-9_.-]*)?$') {
        throw "Invalid Docker tag: $Name"
    }
    $parts = $Name -split '/', 2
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
    $reader = New-BundleTarReader $data
    $digests = [Collections.Generic.Dictionary[string,string]]::new($ordinal)
    $configs = [Collections.Generic.Dictionary[string,object]]::new($ordinal)
    $entries = $null
    try {
        while ($null -ne ($entry = $reader.GetNextEntry())) {
            if ($entry.EntryType -eq 'Directory') { continue }
            $name = $entry.Name
            if ($entry.EntryType -notin 'RegularFile','V7RegularFile' -or $digests.ContainsKey($name) -or
                $name -match '\\|(^|/)(\.{1,2}|)(/|$)') { throw "Invalid Docker TAR entry in $Path" }
            $body = $entry.DataStream
            if ($null -eq $body) { $body = [IO.Stream]::Null }
            if ($entry.Length -le 8MB -and $name -cmatch '(\.json$|^blobs/sha256/[0-9a-f]{64}$)') {
                $bytes = Read-Bytes $body $entry.Length
                $digests[$name] = Get-Digest ([IO.MemoryStream]::new($bytes))
                if ($name -ceq 'manifest.json') {
                    $json = $utf8.GetString($bytes)
                    if (!$json.TrimStart().StartsWith('[')) { throw "Invalid manifest in $Path" }
                    $entries = (ConvertFrom-Json -InputObject ('{"items":' + $json + '}')).items
                } elseif ($bytes.Length -and $bytes[0] -eq 123) {
                    $config = ConvertFrom-Json -InputObject $utf8.GetString($bytes)
                    if ($config.rootfs) { $configs[$name] = $config }
                }
            } else {
                $digests[$name] = Get-Digest $body
            }
        }
        $data.CopyTo([IO.Stream]::Null)
        $raw.CopyTo([IO.Stream]::Null)
        $archiveHash = 'sha256:' + [BitConverter]::ToString($hash.Hash).Replace('-', '').ToLowerInvariant()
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
        $relative = $file.FullName.Substring($source.FullName.TrimEnd('\','/').Length + 1).Replace('\','/')
        $stream = $file.OpenRead()
        try { Read-Component $relative $stream $stream.Length } finally { $stream.Dispose() }
    }
} else {
    $destination = $source.FullName + '.manifest.yaml'
    $stream = $source.OpenRead()
    $gzip = [IO.Compression.GZipStream]::new($stream, [IO.Compression.CompressionMode]::Decompress)
    $tar = New-BundleTarReader $gzip
    try {
        while ($null -ne ($member = $tar.GetNextEntry())) {
            if ($member.EntryType -eq 'Directory') { continue }
            if ($member.EntryType -notin 'RegularFile','V7RegularFile' -or
                $member.Name -cnotmatch '^execution-bundle/(.+)$') { throw "Invalid entry: $($member.Name)" }
            $body = $member.DataStream
            if ($null -eq $body) { $body = [IO.Stream]::Null }
            Read-Component $Matches[1] $body $member.Length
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
