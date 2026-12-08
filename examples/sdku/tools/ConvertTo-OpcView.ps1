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
.EXAMPLE
  .\ConvertTo-OpcView.ps1 .\sdku.xlsx .\view.csv -AddressWorkbook .\cspa.xlsx -ObjectMap @{CSPA_NPS1='PUMP_STATION_A'}
.EXAMPLE
  .\ConvertTo-OpcView.ps1 .\sdku.xlsx .\view.csv -CspaBindings .\addressAttrs.tsv -Prefix 'ak.demo'
.DESCRIPTION
  The signal address joins the instance name and relative attribute path with dots.
  -Prefix creates folders above all objects (ak.demo creates ak and then demo).
  OPC names are lowercase without trailing underscores. Model generation uses
  built-in equipment and signal naming rules. Only explicit address options
  enable addressAttrs overrides. The original SDKU signal keeps its spelling.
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
    [string]$Prefix = '',
    [string]$AddressWorkbook,
    [hashtable]$ObjectMap = @{},
    [string]$CspaBindings,
    [string]$ReferenceView,
    [string]$CspaConnection = 'OPCUA_CSPA',
    [switch]$StandardSignals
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
function Browse-Name([string]$value,$where) {
    $segment = $value.Trim().TrimEnd('_').ToLowerInvariant()
    Check-Name $segment $where
    return $segment
}
function Object-Segments($obj) {
    $code = $obj.Name.TrimEnd('_')
    if ($obj.Type -eq 'LU' -and $lineEnds.ContainsKey($obj.Name)) {
        return 'lu_'+($lineEnds[$obj.Name] -join '')
    }
    $typeName = Browse-Name $obj.Type $obj.Name
    $opcType = switch ($typeName) { 'zdv' { 'sw' } 'mt' { 'mn' } default { $typeName } }
    if ($obj.Parent -and $index[$obj.Parent].Type -eq 'KP' -and $code -match '^([^_]+)_(?:LU|KP)_([^_]+)_') {
        $encodedParent = $Matches[1]+'_KP_'+$Matches[2]
        if ($encodedParent -ne $obj.Parent.TrimEnd('_')) {
            # Keep both the declared parent and original ID when location fields disagree.
            Write-Warning "Location in '$code' differs from parent '$($obj.Parent)'. Keeping its full ID in the OPC name."
            return Browse-Name ("${opcType}_${code}") $obj.Name
        }
    }
    # The equipment suffix is local to objects.parent. Keep the entire ID,
    # including zero padding, hyphens and composite suffixes.
    if (($obj.Parent -or $code.StartsWith($obj.Type+'_',[StringComparison]::OrdinalIgnoreCase)) -and
        $code -match ('(?:^|_)'+[regex]::Escape($obj.Type)+'_([^_].*)$')) {
        return Browse-Name ("${opcType}_"+$Matches[1]) $obj.Name
    }
    # Encoded station names: NPS1__NPS, NPS1_NPS___, RP1_NPS_RP__.
    # A suffix after the station fields names equipment within the station.
    if (($obj.Name.Contains('__') -or $obj.Name.EndsWith('_') -or $code.EndsWith('_'+$obj.Type,[StringComparison]::OrdinalIgnoreCase)) -and
        $code -match '^([^_]+)_+([^_]+)(?:_([^_]+))?(?:__+(.+))?$') {
        $station = $Matches[1]
        $family = if ($Matches[3]) { $Matches[3] } else { $Matches[2] }
        $equipment = $Matches[4]
        if ($family -eq 'MT') { $family = 'mn' }
        Browse-Name ("${family}_${station}") $obj.Name
        if ($equipment) { Browse-Name ($equipment -replace '^ZDV_','sw_') $obj.Name }
    } else {
        $name = Browse-Name $code $obj.Name
        "${opcType}_${name}"
    }
}
function Read-Workbook($file,[switch]$AddressOnly) {
    $zip = [IO.Compression.ZipFile]::OpenRead($file)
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
        $sheets = @{}
        if (!$AddressOnly) {
            $sheets.Objects = @(Sheet-Rows 'objects')
            if ($book.SelectSingleNode("//*[local-name()='sheet' and @name='objectTypes']")) {
                $sheets.Definitions = @(Sheet-Rows 'objectTypes')
            }
        }
        if ($AddressOnly -or ($ObjectMap.Count -and !$CspaBindings -and !$AddressWorkbook -and $book.SelectSingleNode("//*[local-name()='sheet' and @name='addressAttrs']"))) {
            $sheets.Addresses = @(Sheet-Rows 'addressAttrs')
        }
        return $sheets
    } finally { $zip.Dispose() }
}
$model = Read-Workbook $src
$objects = $model.Objects
$definitions = $model.Definitions
$addresses = $model.Addresses
if ($AddressWorkbook) {
    $addressFile = (Resolve-Path -LiteralPath $AddressWorkbook).ProviderPath
    if ($addressFile -eq $dst) { throw 'Address workbook and output must be different files.' }
    $addresses = (Read-Workbook $addressFile -AddressOnly).Addresses
}
$mapped = [Collections.Generic.Dictionary[string,object]]::new()
foreach ($row in $addresses) {
    $address = [string]$row.Cells[5]
    if ($address -notmatch '^\s*ns=\d+;s=') { continue }
    # Everything after the first comma is driver configuration, outside the NodeId.
    $id = ($address -replace '^\s*ns=\d+;s=', '').Split(',')[0]
    $where = "addressAttrs:E$($row.Number)"
    $path = @($id.Split('.') | ForEach-Object { Browse-Name $_ $where }) -join '.'
    $object = [string]$row.Cells[1]
    if ($ObjectMap.ContainsKey($object)) {
        $object = [string]$ObjectMap[$object]
    }
    $attribute = ([string]$row.Cells[2]).TrimStart('.')
    Check-Name $object $where
    if (!$attribute) { throw "Missing attribute at $where" }
    $signal = "$object.$attribute"
    if (!$mapped.ContainsKey($signal)) { $mapped.Add($signal,[Collections.Generic.List[string]]::new()) }
    if (!$mapped[$signal].Contains($path)) { $mapped[$signal].Add($path) }
}
if (!$objects.Count) { throw 'Missing SDKU objects.' }
if (!$definitions.Count -and !$StandardSignals -and !($CspaBindings -and $ReferenceView)) {
    throw 'Missing objectTypes. Supply the SDKU model with its types, or use -StandardSignals for a preview from objects alone.'
}
if ($StandardSignals -and $CspaBindings) { throw 'Use -StandardSignals with the SDKU model alone.' }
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
if ($definitions.Count -and $levels.Count -lt 2) { throw 'The objectTypes sheet requires separate header rows for the type and its children.' }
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
            $stack[0] = @{Path=''; BrowsePath=''; Folder=$true}
            continue
        }
        $parent = $stack[($d-1)]
        if (!$parent -or !$parent.Folder) { throw "Missing FOLDER parent at objectTypes:$($row.Number)" }
        $path = if ($parent.Path) { "$($parent.Path).$name" } else { $name }
        $folder = $kind -eq 'FOLDER'
        if (!$folder -and !$map[$kind]) { throw "Unknown type '$kind' at objectTypes:$($row.Number). Use -TypeMap." }
        foreach ($deep in @($stack.Keys)) { if ($deep -ge $d) { $stack.Remove($deep) } }
        $browse = Browse-Name $name "objectTypes:$($row.Number)"
        $browsePath = if ($parent.BrowsePath) { "$($parent.BrowsePath).$browse" } else { $browse }
        $parent.HasChildren = $true
        $node = @{Browse=$browse; Label=$label; Path=$path; Parent=$parent.Path; BrowsePath=$browsePath
                  BrowseParent=$parent.BrowsePath; Folder=$folder; HasChildren=$false; DataType=$map[$kind]}
        $stack[$d] = $node
        $current.Add($node)
    }
}

$index = [Collections.Generic.Dictionary[string,object]]::new()
$order = [Collections.Generic.List[string]]::new()
foreach ($row in $objects | Select-Object -Skip 1) {
    $c = $row.Cells
    if ($headers.ContainsKey('OPERATION')) { Check-Operation $c[$headers['OPERATION']] "objects:$($row.Number)" }
    $name=$c[$headers['name']]; $type=$c[$headers['type']]
    Check-Name $name "objects:$($row.Number)"
    if (!$type -or ($definitions.Count -and !$types.ContainsKey($type))) { throw "Missing type '$type' for '$name' (objects:$($row.Number))" }
    $index.Add($name,@{Name=$name; Parent=$c[$headers['parent']]; Label=$c[$headers['label']]; Type=$type})
    $order.Add($name)
}
if (!$order.Count) { throw 'The objects sheet has no objects.' }
foreach ($alias in $ObjectMap.Keys) {
    if (!$index.ContainsKey([string]$ObjectMap[$alias])) {
        throw "Unknown SDKU object '$($ObjectMap[$alias])' in -ObjectMap for '$alias'."
    }
}
if ($CspaBindings) {
    & (Join-Path $PSScriptRoot 'Write-CspaOpcView.ps1') -Bindings $CspaBindings -Target $dst -Reference $ReferenceView -Inventory $index -Types $types -Root $Prefix -Connection $CspaConnection -Aliases $ObjectMap -Replace:$Force
    return
}

# Objects-only previews use a bounded set of typed SDKU signals seen on these
# equipment classes. A supplied objectTypes sheet always defines the full schema.
if (!$definitions.Count) {
    Write-Warning 'No objectTypes: using standard example signals. Other classes are folders only. Verify these signals against the target model.'
    $standard = @{
        ZDV = 'State.Status:Int32 Remont.Status:Int32 TI.Pin:Double TI.Pout:Double Remont.StatusPin:Int32 Remont.StatusPout:Int32'
        MNA = 'State.Off:Boolean Remont.Status:Int32'
        NPS = 'TI.CountToCSPA:Int32 TR.CountFromCSPA:Int32 TI.PconnIn:Double TI.PconnOut:Double Remont.Status:Int32 Remont.StatusPin:Int32 Remont.StatusPout:Int32 Remont.StatusPconnIn:Int32 Remont.StatusPconnOut:Int32'
        RP = 'TR.CountFromCSPA:Int32 Remont.Status:Int32 State.Status:Int32'
        LU = 'Alm.AlmAllStop.AlarmLeakSOU:Boolean Alm.AlmAllStop.AlarmLeakSKR:Boolean CSPA.CondAlarm:Boolean'
    }
    foreach ($family in ($index.Values | ForEach-Object { $_.Type } | Sort-Object -Unique)) {
        $members = [Collections.Generic.List[object]]::new()
        $types.Add($family,$members)
        if (!$standard[$family]) { continue }
        $seen = @{}
        foreach ($spec in $standard[$family].Split(' ')) {
            $path,$kind = $spec.Split(':')
            $parentPath = ''
            foreach ($part in $path.Split('.')) {
                $full = if ($parentPath) { "$parentPath.$part" } else { $part }
                if (!$seen.ContainsKey($full)) {
                    $isFolder = $full -ne $path
                    $members.Add(@{Path=$full; Browse=$part.ToLowerInvariant(); Parent=$parentPath; BrowseParent=$parentPath.ToLowerInvariant()
                                  Label=$part; Folder=$isFolder; HasChildren=$isFolder; DataType=$kind})
                    $seen[$full]=$true
                }
                $parentPath=$full
            }
        }
    }
}

# Short OPC signal names are scoped to the equipment type. Unknown attributes
# keep their original folder hierarchy. All source signal IDs remain intact.
$shortNames = @{
    ZDV = @{'State.Status'='status'; 'TI.Pin'='pin'; 'TI.Pout'='pout'}
    MNA = @{'State.Off'='off'; 'Remont.Status'='remont'}
}
$stationNames = @{'TI.CountToCSPA'='counttocspa'; 'TR.CountFromCSPA'='countfromcspa'; 'TI.CountFromCSPA'='countfromcspa'
                  'TI.PconnIn'='pconnin'; 'TI.PconnOut'='pconnout'}
$shortNames.NPS=$stationNames; $shortNames.RP=$stationNames
foreach ($family in $types.Keys) {
    $aliases=$shortNames[$family]
    if (!$aliases) { continue }
    $members=$types[$family]
    $otherRepairFields = $family -eq 'MNA' -and @($members | Where-Object { $_.Path -like 'Remont.*' -and $_.Path -ne 'Remont.Status' }).Count -gt 0
    $hasTrCounter = $family -in 'NPS','RP' -and @($members | Where-Object { $_.Path -eq 'TR.CountFromCSPA' -and !$_.Folder }).Count -gt 0
    foreach ($member in $members) {
        if ($member.Folder -or !$aliases.ContainsKey($member.Path)) { continue }
        if ($otherRepairFields -and $member.Path -eq 'Remont.Status') { continue }
        if ($hasTrCounter -and $member.Path -eq 'TI.CountFromCSPA') { continue }
        $member.Browse=$aliases[$member.Path]; $member.BrowseParent=''
    }
}

# A non-branching chain of line endpoint pairs identifies a main. If the
# inventory already provides an MT parent, its identity takes precedence.
$lineEnds=@{}; $mainForLine=@{}
$outgoing=@{}; $incoming=@{}
foreach ($obj in $index.Values) {
    if ($obj.Type -ne 'LU') { continue }
    $label = $obj.Label -replace '\u041d\u041f\u0421','NPS' -replace '\u0420\u041f','RP'
    if ($obj.Name -match '^((?:NPS|RP)\d+(?:NPS|RP)\d+)_+LU_*$') { $label=$Matches[1] }
    $ends = [regex]::Matches($label,'(?i)(?:NPS|RP)\s*\d+')
    if ($ends.Count -ne 2) { continue }
    $a=($ends[0].Value -replace '\s','').ToLowerInvariant(); $b=($ends[1].Value -replace '\s','').ToLowerInvariant()
    $lineEnds[$obj.Name]=@($a,$b)
    if ($obj.Parent) { continue }
    if (!$outgoing.ContainsKey($a)) { $outgoing[$a]=@() }
    $outgoing[$a]+= $obj.Name
    if (!$incoming.ContainsKey($b)) { $incoming[$b]=@() }
    $incoming[$b]+= $obj.Name
}
foreach ($first in $outgoing.Keys) {
    if ($incoming.ContainsKey($first)) { continue }
    $station=$first; $chainLines=[Collections.Generic.List[string]]::new()
    while ($outgoing.ContainsKey($station) -and $outgoing[$station].Count -eq 1) {
        $line=$outgoing[$station][0]; $station=$lineEnds[$line][1]
        if ($incoming[$station].Count -ne 1) { break }
        $chainLines.Add($line)
    }
    if ($outgoing.ContainsKey($station) -or $incoming[$station].Count -ne 1) { continue }
    foreach ($line in $chainLines) { $mainForLine[$line]="mn_$first$station" }
}

function Write-Node($parent,$name,$label,$flag,$signal,$directionField,$dataType) {
    $path = if ($parent) { "$parent.$name" } else { $name }
    if (!$paths.Add($path)) { throw "Duplicate browse path: $path" }
    $fields = @($parent,$name,([string]$label).ToLowerInvariant(),'Node',$flag,$signal,$directionField,$dataType)
    foreach ($field in $fields) { if ($field -match '[\r\n\t]') { throw "Invalid field separator for $path" } }
    $writer.WriteLine(($fields -join "`t"))
}
function Ensure-Folder([string]$parent,$name,$label,[string]$owner) {
    $path = if ($parent) { "$parent.$name" } else { $name }
    if (!$folders.ContainsKey($path)) {
        Write-Node $parent $name $label 'F' '' 'None' ''
        $folders.Add($path,$owner)
    } elseif ($owner) {
        if ($folders[$path] -and $folders[$path] -cne $owner) { throw "Duplicate browse path: $path" }
        $folders[$path] = $owner
    }
    return $path
}
function Write-ModelObject($id) {
    $chain = [Collections.Generic.Stack[string]]::new()
    while ($id -and !$emitted.ContainsKey($id)) {
        $chain.Push($id)
        $id = $index[$id].Parent
    }
    $parent = if ($id) { $emitted[$id] } else { '' }
    if (!$id) {
        foreach ($segment in $prefixParts) { $parent = Ensure-Folder $parent $segment $segment '' }
    }
    while ($chain.Count) {
        $obj = $index[$chain.Pop()]
        if ($mainForLine.ContainsKey($obj.Name)) {
            $main=$mainForLine[$obj.Name]
            $parent=Ensure-Folder $parent $main $main ''
        } elseif ($obj.Type -eq 'KP' -and $obj.Parent) {
            $line=$index[$obj.Parent]
            if ($line.Type -eq 'LU' -and ($mainForLine.ContainsKey($line.Name) -or ($line.Parent -and $index[$line.Parent].Type -eq 'MT'))) {
                $parent=$parent.Substring(0,$parent.LastIndexOf('.'))
            }
        }
        $parts = @(Object-Segments $obj)
        if ($parts.Count -gt 1) {
            # A child can encode the same station that objects.parent already supplied.
            if (!$obj.Parent -or ($parent -split '\.')[-1] -cne $parts[0]) {
                $parent = Ensure-Folder $parent $parts[0] $parts[0] ''
            }
        }
        $parent = Ensure-Folder $parent $parts[-1] $obj.Label "object:$($obj.Name)"
        $emitted.Add($obj.Name,$parent)
    }
    return $parent
}
$prefixParts = if ($Prefix.Length) { foreach ($part in $Prefix.Split('.')) { Browse-Name $part 'Prefix' } }
$paths = [Collections.Generic.HashSet[string]]::new()
$folders = [Collections.Generic.Dictionary[string,string]]::new()
$emitted = [Collections.Generic.Dictionary[string,string]]::new()
$visitedObjects = [Collections.Generic.HashSet[string]]::new()
$usedMappings = [Collections.Generic.HashSet[string]]::new()
$temp = Join-Path ([IO.Path]::GetDirectoryName($dst)) ([IO.Path]::GetRandomFileName())
try {
    $writer = [IO.StreamWriter]::new($temp,$false,[Text.UTF8Encoding]::new($false))
    try {
        foreach ($start in $order) {
            $chain = [Collections.Generic.Stack[string]]::new()
            $visited = [Collections.Generic.HashSet[string]]::new()
            $id = $start
            while ($id -and !$visitedObjects.Contains($id)) {
                if (!$visited.Add($id)) { throw "Parent cycle at '$id'" }
                if (!$index.ContainsKey($id)) { throw "Missing parent '$id' for '$($chain.Peek())'" }
                $chain.Push($id)
                $id = $index[$id].Parent
            }
            while ($chain.Count) {
                $obj = $index[$chain.Pop()]
                [void]$visitedObjects.Add($obj.Name)
                $attrs = $types[$obj.Type]
                $needed = [Collections.Generic.HashSet[string]]::new()
                foreach ($attr in $attrs) {
                    if ($attr.HasChildren) { continue }
                    $signal = "$($obj.Name).$($attr.Path)"
                    if (!$attr.Folder -and $mapped.ContainsKey($signal)) {
                        [void]$usedMappings.Add($signal)
                        foreach ($path in $mapped[$signal]) {
                            $parts = $path.Split('.')
                            $branch = ''
                            for ($i=0; $i -lt $parts.Length-1; $i++) {
                                $branch = Ensure-Folder $branch $parts[$i] $parts[$i] ''
                            }
                            Write-Node $branch $parts[-1] $attr.Label 'T' $signal $Direction $attr.DataType
                        }
                        continue
                    }
                    # These OPC branches are shared between line objects. Build
                    # them from the model, independent of any client references.
                    if (!$attr.Folder -and $obj.Type -eq 'LU') {
                        $lu=@(Object-Segments $obj)[-1]
                        $route=@()
                        if ($attr.Path -match '^Alm\.AlmAllStop\.AlarmLeak(SOU|SKR)$') {
                            $route=@($Matches[1].ToLowerInvariant(),$lu,'alarmleak')
                        } elseif ($attr.Path -match '^(CSPA|Part)\.') {
                            $main=$mainForLine[$obj.Name]
                            if (!$main -and $obj.Parent -and $index[$obj.Parent].Type -eq 'MT') {
                                $main=@(Object-Segments $index[$obj.Parent])[-1]
                            }
                            if ($main) { $route=@('cspa',$main,$lu)+@($attr.BrowseParent.Split('.') | Where-Object { $_ })+@($attr.Browse) }
                        }
                        if ($route.Count) {
                            $branch=''
                            foreach ($segment in $prefixParts) { $branch=Ensure-Folder $branch $segment $segment '' }
                            for ($k=0; $k -lt $route.Count-1; $k++) { $branch=Ensure-Folder $branch $route[$k] $route[$k] '' }
                            Write-Node $branch $route[-1] $attr.Label 'T' $signal $Direction $attr.DataType
                            continue
                        }
                    }
                    $relative = $attr.Path
                    if (!$attr.BrowseParent) { [void]$needed.Add($relative); continue }
                    while ($needed.Add($relative) -and $relative.Contains('.')) {
                        $relative = $relative.Substring(0,$relative.LastIndexOf('.'))
                    }
                }
                if ($attrs.Count -and !$needed.Count) { continue }
                $base = Write-ModelObject $obj.Name
                foreach ($attr in $attrs) {
                    if (!$needed.Contains($attr.Path)) { continue }
                    $branch = if ($attr.BrowseParent) { "$base.$($attr.BrowseParent)" } else { $base }
                    $signal = "$($obj.Name).$($attr.Path)"
                    if ($attr.Folder) { [void](Ensure-Folder $branch $attr.Browse $attr.Label "attribute:$signal") }
                    else { Write-Node $branch $attr.Browse $attr.Label 'T' $signal $Direction $attr.DataType }
                }
            }
        }
    } finally { $writer.Dispose() }
    if ($Force -and [IO.File]::Exists($dst)) { [IO.File]::Replace($temp,$dst,[NullString]::Value) }
    else { [IO.File]::Move($temp,$dst) }
} finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
Write-Output "Wrote $dst. Objects: $($visitedObjects.Count), rows: $($paths.Count)."
if ($usedMappings.Count -lt $mapped.Count) {
    $unmatched = @($mapped.Keys | Where-Object { !$usedMappings.Contains($_) } | Sort-Object)
    Write-Warning ("No matching SDKU signal for {0} addressAttrs entries. Check object aliases (-ObjectMap) and attribute names. Examples: {1}" -f $unmatched.Count,(($unmatched | Select-Object -First 5) -join ', '))
}
