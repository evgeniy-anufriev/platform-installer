#requires -Version 5.1
<#
.SYNOPSIS
  Builds OPC UA view.csv from the objects and objectTypes XLSX sheets.
.EXAMPLE
  .\ConvertTo-OpcView.ps1 -Workbook .\model.xlsx -Output .\view.csv
.EXAMPLE
  .\ConvertTo-OpcView.ps1 .\model.xlsx .\view.csv -TypeMap @{FLOAT='Float'} -Force
.EXAMPLE
  .\ConvertTo-OpcView.ps1 .\model.xlsx .\view.csv -Prefix 'ak.demo'
.DESCRIPTION
  The signal address joins the instance name and relative attribute path with dots.
  -Prefix creates folders above all objects (ak.demo creates ak and then demo).
  The browse path combines the prefix, the parent chain and the attribute path.
  Blank operations and UPSERT are accepted. Prepare a current snapshot for other
  operations. The category column does not control signal direction.
  -Direction sets the direction for all tags (default: Output).
  -TypeMap overrides the mapping from valueAttrType to the eighth field.
  Unknown types and invalid references stop conversion.
  Output: UTF-8 without BOM, eight TAB-separated fields and no header.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory,Position=0)][string]$Workbook,
    [Parameter(Position=1)][string]$Output = 'view.csv',
    [ValidateSet('Output','Input','Both')][string]$Direction = 'Output',
    [hashtable]$TypeMap = @{},
    [switch]$Force,
    [string]$Prefix = ''
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.IO.Compression.FileSystem
$src = (Resolve-Path -LiteralPath $Workbook).ProviderPath
$dst = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Output)
if ($src -eq $dst) { throw 'Input and output must be different files.' }
if ([IO.File]::Exists($dst) -and !$Force) { throw "File already exists: $dst. Use -Force to replace it." }

function Read-XmlPart($path) {
    $entry = $zip.GetEntry($path)
    if (!$entry) { throw "Missing XLSX part: $path" }
    $stream = $entry.Open()
    try {
        $xml = [xml]::new()
        $xml.XmlResolver = $null
        $reader = [Xml.XmlReader]::Create($stream, [Xml.XmlReaderSettings]::new())
        try { $xml.Load($reader) } finally { $reader.Dispose() }
        return ,$xml
    } finally { $stream.Dispose() }
}
function Part-Path($target) {
    ([uri]::new([uri]'http://xlsx/xl/workbook.xml', [string]$target)).AbsolutePath.TrimStart('/')
}
function Text-Runs($node) {
    ($node.SelectNodes("./*[local-name()='t'] | ./*[local-name()='r']/*[local-name()='t']") |
        ForEach-Object { $_.InnerText }) -join ''
}
function Sheet-Rows($name) {
    $sheet = $book.SelectSingleNode("//*[local-name()='sheet' and @name='$name']")
    if (!$sheet) { throw "Missing workbook sheet: $name" }
    $id = $sheet.GetAttribute('id','http://schemas.openxmlformats.org/officeDocument/2006/relationships')
    $part = Read-XmlPart (Part-Path $targets[$id])
    foreach ($row in $part.SelectNodes("//*[local-name()='sheetData']/*[local-name()='row']")) {
        $cells = @{}
        foreach ($c in $row.SelectNodes("./*[local-name()='c']")) {
            $col = 0
            foreach ($ch in ([regex]::Match($c.r,'^[A-Z]+').Value).ToCharArray()) {
                $col = 26 * $col + ([int]$ch - 64)
            }
            $v = $c.SelectSingleNode("./*[local-name()='v']")
            $s = if ($c.t -eq 'inlineStr') { Text-Runs $c.is }
                 elseif ($c.t -eq 's') { $strings[[int]$v.InnerText] }
                 elseif ($c.t -eq 'e') { throw "Excel cell error: $name!$($c.r)" }
                 elseif ($v) { $v.InnerText }
                 elseif ($c.f) { throw "The formula has no cached value: $name!$($c.r)" }
            if ($null -ne $s -and $s -ne '') { $cells[$col] = [string]$s }
        }
        if ($cells.Count) { [pscustomobject]@{ Number=[int]$row.r; Cells=$cells } }
    }
}
function Check-Name([string]$value,$where) {
    if ([string]::IsNullOrWhiteSpace($value) -or $value -match '[.\t\r\n]') {
        throw "Empty name or path separator in '$value' ($where)"
    }
}
function Check-Operation($value,$where) {
    if ($value -and $value -ne 'UPSERT') { throw "Unsupported operation '$value' ($where)" }
}
$zip = [IO.Compression.ZipFile]::OpenRead($src)
try {
    $book = Read-XmlPart 'xl/workbook.xml'
    $rels = Read-XmlPart 'xl/_rels/workbook.xml.rels'
    $targets = @{}
    $strings = @()
    foreach ($rel in $rels.DocumentElement.ChildNodes) {
        $targets[$rel.Id] = $rel.Target
        if ($rel.Type -like '*/sharedStrings') {
            $table = Read-XmlPart (Part-Path $rel.Target)
            $strings = @(foreach ($si in $table.DocumentElement.ChildNodes) { Text-Runs $si })
        }
    }
    $objects = @(Sheet-Rows 'objects')
    $definitions = @(Sheet-Rows 'objectTypes')
} finally { $zip.Dispose() }
if (!$objects.Count -or !$definitions.Count) { throw 'The objects or objectTypes sheet is empty.' }
$headers = @{}
foreach ($key in $objects[0].Cells.Keys) { $headers[$objects[0].Cells[$key]] = $key }
foreach ($field in 'parent','name','label','type') {
    if (!$headers.ContainsKey($field)) { throw "Missing objects column: $field" }
}

$levels = @()
$opColumn = 0
$headerEnd = 0
foreach ($row in $definitions) {
    $c = $row.Cells
    $triples = @($c.Keys | Where-Object { $c[$_] -eq 'name' -and $c[($_+1)] -eq 'label' -and $c[($_+2)] -eq 'valueAttrType' })
    if (!$triples.Count) { break }
    if ($triples.Count -ne 1) { throw "Ambiguous objectTypes headers at row $($row.Number)" }
    $levels += $triples[0]
    foreach ($key in $c.Keys) { if ($c[$key] -eq 'OPERATION') { $opColumn = $key } }
    $headerEnd = $row.Number
}
if ($levels.Count -lt 2) { throw 'The objectTypes sheet requires separate header rows for the type and its children.' }
$map = @{
    BOOL = 'Boolean'; BOOLEAN = 'Boolean'
    INT = 'Int32'; INT32 = 'Int32'; LONG = 'Int64'
    FLOAT = 'Double'; DOUBLE = 'Double'
    STRING = 'String'; TIME = 'Time'; BYTES = 'ByteString'
}
# DYN_* uses the element type in the CSV. This does not encode array rank.
foreach ($kind in 'BOOL','INT','LONG','FLOAT','DOUBLE','STRING','TIME','BYTES') {
    $map["DYN_$kind"] = $map[$kind]
}
foreach ($key in $TypeMap.Keys) { $map[$key] = $TypeMap[$key] }
$types = [Collections.Generic.Dictionary[string,object]]::new()
$stack = @{}
foreach ($row in $definitions) {
    if ($row.Number -le $headerEnd) { continue }
    $c = $row.Cells
    Check-Operation $c[$opColumn] "objectTypes:$($row.Number)"
    for ($d=0; $d -lt $levels.Count; $d++) {
        $col = $levels[$d]
        $name = $c[$col]; $label = $c[($col+1)]; $kind = $c[($col+2)]
        if (!$name -and !$kind -and !$label) { continue }
        Check-Name $name "objectTypes:$($row.Number)"
        if (!$kind) { throw "Missing valueAttrType for $name at objectTypes:$($row.Number)" }
        if ($d -eq 0) {
            if ($kind -ne 'FOLDER') { throw "The root of type $name must be FOLDER" }
            $current = [Collections.Generic.List[object]]::new()
            $types.Add($name,$current)
            $stack.Clear()
            $stack[0] = @{Path=''; Folder=$true}
            continue
        }
        $parent = $stack[($d-1)]
        if (!$parent -or !$parent.Folder) { throw "Missing FOLDER parent at objectTypes:$($row.Number)" }
        $path = if ($parent.Path) { "$($parent.Path).$name" } else { $name }
        $folder = $kind -eq 'FOLDER'
        if (!$folder -and !$map[$kind]) { throw "Unknown type '$kind' at objectTypes:$($row.Number). Use -TypeMap." }
        foreach ($deep in @($stack.Keys)) { if ($deep -ge $d) { $stack.Remove($deep) } }
        $stack[$d] = @{Path=$path; Folder=$folder}
        $current.Add(@{Name=$name; Label=$label; Path=$path; Parent=$parent.Path; Folder=$folder; DataType=$map[$kind]})
    }
}

$index = [Collections.Generic.Dictionary[string,object]]::new()
$order = [Collections.Generic.List[string]]::new()
foreach ($row in $objects | Select-Object -Skip 1) {
    $c = $row.Cells
    if ($headers.ContainsKey('OPERATION')) { Check-Operation $c[$headers['OPERATION']] "objects:$($row.Number)" }
    $name=$c[$headers['name']]; $type=$c[$headers['type']]
    Check-Name $name "objects:$($row.Number)"
    if (!$type -or !$types.ContainsKey($type)) { throw "Missing type '$type' for '$name' (objects:$($row.Number))" }
    $index.Add($name,@{Name=$name; Parent=$c[$headers['parent']]; Label=$c[$headers['label']]; Type=$type})
    $order.Add($name)
}
if (!$order.Count) { throw 'The objects sheet has no objects.' }

function Write-Node($parent,$name,$label,$flag,$signal,$directionField,$dataType) {
    $path = if ($parent) { "$parent.$name" } else { $name }
    if (!$paths.Add($path)) { throw "Duplicate browse path: $path" }
    $fields = @($parent,$name,$label,'Node',$flag,$signal,$directionField,$dataType)
    foreach ($field in $fields) { if ($field -match '[\r\n\t]') { throw "Invalid field separator for $path" } }
    $writer.WriteLine(($fields -join "`t"))
}
$paths = [Collections.Generic.HashSet[string]]::new()
$emitted = [Collections.Generic.Dictionary[string,string]]::new()
$temp = Join-Path ([IO.Path]::GetDirectoryName($dst)) ([IO.Path]::GetRandomFileName())
try {
    $writer = [IO.StreamWriter]::new($temp,$false,[Text.UTF8Encoding]::new($false))
    try {
        $rootPath = ''
        if ($Prefix.Length) {
            foreach ($segment in $Prefix.Split([char]'.')) {
                Check-Name $segment 'Prefix'
                Write-Node $rootPath $segment $segment 'F' '' 'None' ''
                $rootPath = if ($rootPath) { "$rootPath.$segment" } else { $segment }
            }
        }
        foreach ($start in $order) {
            $chain = [Collections.Generic.Stack[string]]::new()
            $visited = [Collections.Generic.HashSet[string]]::new()
            $id = $start
            while ($id -and !$emitted.ContainsKey($id)) {
                if (!$visited.Add($id)) { throw "Parent cycle at '$id'" }
                if (!$index.ContainsKey($id)) { throw "Missing parent '$id' for '$($chain.Peek())'" }
                $chain.Push($id)
                $id = $index[$id].Parent
            }
            while ($chain.Count) {
                $obj = $index[$chain.Pop()]
                $parent = if ($obj.Parent) { $emitted[$obj.Parent] } else { $rootPath }
                Write-Node $parent $obj.Name $obj.Label 'F' '' 'None' ''
                $base = if ($parent) { "$parent.$($obj.Name)" } else { $obj.Name }
                $emitted.Add($obj.Name,$base)
                foreach ($attr in $types[$obj.Type]) {
                    $branch = if ($attr.Parent) { "$base.$($attr.Parent)" } else { $base }
                    if ($attr.Folder) { Write-Node $branch $attr.Name $attr.Label 'F' '' 'None' '' }
                    else { Write-Node $branch $attr.Name $attr.Label 'T' "$($obj.Name).$($attr.Path)" $Direction $attr.DataType }
                }
            }
        }
    } finally { $writer.Dispose() }
    if ($Force -and [IO.File]::Exists($dst)) { [IO.File]::Replace($temp,$dst,[NullString]::Value) }
    else { [IO.File]::Move($temp,$dst) }
} finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
Write-Output "Wrote $dst. Objects: $($emitted.Count), rows: $($paths.Count)."
