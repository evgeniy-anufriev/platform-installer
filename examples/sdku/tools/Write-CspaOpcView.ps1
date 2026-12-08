# Called by ConvertTo-OpcView after reading the SDKU objects and objectTypes sheets.
param($Bindings,$Target,$Reference,$Inventory,$Types,[string]$Root,$Connection,$Aliases,[switch]$Replace)
$ErrorActionPreference = 'Stop'
if (!$Root) { $Root = 'ak.demo' }
$Root = ($Root.Split('.') | ForEach-Object { Browse-Name $_ 'Prefix' }) -join '.'
$report = [IO.Path]::ChangeExtension($Target,'.bindings.csv')
$inputs = @($src,(Resolve-Path -LiteralPath $Bindings).ProviderPath)
if ($Reference) { $inputs += (Resolve-Path -LiteralPath $Reference).ProviderPath }
if ($report -eq $Target -or $inputs -contains $report -or $inputs -contains $Target) { throw 'Output collides with an input.' }
if (!$Replace -and ([IO.File]::Exists($Target) -or [IO.File]::Exists($report))) { throw 'Output exists. Use -Force.' }

# Index the exact spelling and OPC type, retaining competing definitions.
$schema = @{}
function Add-Attribute($family,$relative,$dataType) {
    if (!$schema.ContainsKey($family)) { $schema[$family] = @{} }
    if (!$schema[$family].ContainsKey($relative)) {
        $schema[$family][$relative] = [Collections.Generic.HashSet[string]]::new()
    }
    [void]$schema[$family][$relative].Add("$relative`t$dataType")
}
if ($Types.Count) {
    $evidence = 'objectTypes'
    foreach ($family in $Types.Keys) {
        foreach ($a in $Types[$family]) { if (!$a.Folder) { Add-Attribute $family $a.Path $a.DataType } }
    }
} else {
    $evidence = 'reference type'
    foreach ($line in [IO.File]::ReadLines($inputs[-1])) {
        $f = $line.Split([char]9)
        if ($f.Length -ne 8 -or $f[4] -cne 'T' -or !$f[7]) { continue }
        $signal = ($f[5] -split ':')[-1] -split '\.',2
        if ($signal.Count -ne 2) { continue }
        $id = $signal[0]
        if ($id -match '(?:^|_)(ZDV|MNA|SKR|SOU)_[^_]+$') { $family = $Matches[1] }
        elseif ($id.TrimEnd('_') -match '^[^_]+_(NPS_RP|NPS|RP|LU|MT)$') {
            $family = $Matches[1] -replace '^NPS_RP$','RP'
        } else { continue }
        Add-Attribute $family $signal[1] $f[7]
    }
}

# Station identity, equipment identifiers and parent links come from the SDKU inventory.
# A line may be named LU1 in SDKU and lu_nps1nps2 in OPC. Read its endpoints from its label.
$stations = @{}; $lines = @{}; $mains = @{}; $equipment = @{}; $linearValves = @{}
function Index-Object($table,$key,$obj) {
    if ($table.ContainsKey($key)) { $table[$key] = $null } else { $table[$key] = $obj }
}
foreach ($obj in $Inventory.Values) {
    $id = $obj.Name.TrimEnd('_')
    if ($obj.Type -in 'NPS','RP' -and $id -match '^[^_]+_+(?:NPS_RP|NPS|RP)$') {
        Index-Object $stations ($obj.Type+'_'+($id -split '_')[0]) $obj
    } elseif ($obj.Type -eq 'MT') {
        Index-Object $mains ('mn_'+($id -split '_')[0]) $obj
    } elseif ($obj.Type -eq 'LU') {
        Index-Object $lines ('lu_'+($id -split '_')[0]) $obj
        $label = $obj.Label -replace '\u041d\u041f\u0421','NPS' -replace '\u0420\u041f','RP'
        $ends = [regex]::Matches($label,'(?i)(?:NPS|RP)\s*\d+')
        if ($ends.Count -eq 2) {
            $key = 'lu_'+(($ends[0].Value+$ends[1].Value) -replace '\s','')
            if ($key -ne ('lu_'+($id -split '_')[0])) { Index-Object $lines $key $obj }
        }
    }
    if ($obj.Parent -and $id -match '_(ZDV|MNA|SOU|SKR)_([^_]+)$') {
        $family = $Matches[1]; $number = $Matches[2]
        if ($family -ne $obj.Type) { continue }
        Index-Object $equipment ($obj.Parent+'|'+$family+'|'+$number) $obj
        $parent = $Inventory[$obj.Parent]
        if ($family -eq 'ZDV' -and $parent -and $parent.Type -eq 'KP' -and $parent.Name.TrimEnd('_') -match '_KP_([^_]+)$') {
            Index-Object $linearValves ($Matches[1]+'|'+$number) $obj
        }
    }
}

function Resolve-Address($p,$row) {
    $obj = $null; $tail = ''; $issue = ''
    if ($p -match '^(?<station>(?:nps|rp)_[^.]+)\.(?:(?<kind>sw|mna)_(?<num>[^.]+)\.)?(?<tail>.+)$') {
        $obj = $stations[$Matches.station]; $tail = $Matches.tail
        if ($obj -and $Matches.kind) {
            $family = if ($Matches.kind -eq 'sw') { 'ZDV' } else { 'MNA' }
            $obj = $equipment[$obj.Name+'|'+$family+'|'+$Matches.num]
        }
    } elseif ($p -match '^mn_[^.]+\.kp_(?<kp>[^.]+)\.sw_(?<sw>[^.]+)\.(?<tail>.+)$') {
        $tail = $Matches.tail
        $obj = $linearValves[$Matches.kp+'|'+$Matches.sw]
        # A KP and valve number can recur on another line. In that case the source
        # object may disambiguate only when its SDKU parent and equipment number agree.
        if (!$obj -and $Inventory.ContainsKey($row.object)) {
            $candidate = $Inventory[$row.object]; $parent = $Inventory[$candidate.Parent]
            if ($parent -and $parent.Type -eq 'KP' -and $candidate.Type -eq 'ZDV' -and
                $parent.Name.TrimEnd('_').EndsWith('_KP_'+$Matches.kp) -and $candidate.Name.EndsWith('_ZDV_'+$Matches.sw)) { $obj=$candidate }
        }
    } elseif ($p -match '^cspa\.mn_[^.]+\.internal\.(?:[^.]+\.)?(?<id>_[^.]+)\.(?<tail>.+)$') {
        $tail = $Matches.tail
        $technicalId = $Matches.id
        $objects = @($Inventory.Values | Where-Object { $_.Name -eq $technicalId })
        if ($objects.Count -eq 1) { $obj=$objects[0] }
    } elseif ($p -match '^cspa\.(?<mn>mn_[^.]+)\.(?:(?<lu>lu_[^.]+)\.)?(?<tail>.+)$') {
        $tail = $Matches.tail
        $obj = if ($Matches.lu) { $lines[$Matches.lu] } else { $mains[$Matches.mn] }
    } elseif ($p -match '^(?<kind>sou|skr)\.(?<lu>lu_[^.]+)\.(?<tail>.+)$') {
        $family=$Matches.kind; $line=$lines[$Matches.lu]; $tail=$Matches.tail
        if ($line -and $row.object -match ('(?i)_'+$family+'_([^_]+)$')) {
            $obj=$equipment[$line.Name+'|'+$family+'|'+$Matches[1]]
        }
        # A line can expose a subsystem alarm directly, with no separate SOU/SKR object.
        if (!$obj -and $line -and $tail -eq 'alarmleak') {
            $obj=$line; $tail='Alm.AlmAllStop.AlarmLeak'+$family.ToUpperInvariant()
        }
    } else { return @{Reason='unsupported address layout'} }
    if (!$obj -and $Aliases.ContainsKey($row.object)) { $obj=$Inventory[[string]$Aliases[$row.object]] }
    if (!$obj) { return @{Reason='missing or ambiguous SDKU object'} }
    if ($row.object -match '_ZDV_([^_]+)$' -and !$obj.Name.EndsWith('_ZDV_'+$Matches[1])) { $issue='valve number differs from client object' }
    if ($row.object -match '_KIP_(PCONN?OUT|PCONNIN)$' -and
        (($Matches[1].EndsWith('OUT') -and $tail.EndsWith('in')) -or ($Matches[1].EndsWith('IN') -and $tail.EndsWith('out')))) { $issue='pressure side differs from client object' }

    $attributes = $schema[$obj.Type]
    $choices = switch ($tail) {
        'counttocspa'   { 'TI.CountToCSPA' }
        'countfromcspa' { 'TR.CountFromCSPA'; 'TI.CountFromCSPA' }
        'pconnin'       { 'TI.PconnIn' }
        'pconnout'      { 'TI.PconnOut' }
        'status'        { 'State.Status' }
        'remont'        { 'Remont.Status' }
        'off'           { 'State.Off' }
        'pin'           { 'TI.Pin' }
        'pout'          { 'TI.Pout' }
        default         { $tail }
    }
    $clientAttr = $row.parameter.TrimStart('.')
    # For abbreviated display paths, accept an original relative attribute only
    # when it has the same suffix and is explicitly present on the server type.
    $suffix = $tail -replace '^cspa\.',''
    if (('.'+$clientAttr).EndsWith('.'+$suffix,[StringComparison]::OrdinalIgnoreCase)) { $choices = @($choices)+$clientAttr }
    $found = [Collections.Generic.HashSet[string]]::new()
    foreach ($choice in $choices) {
        if ($attributes -and $attributes.ContainsKey($choice)) { $found.UnionWith($attributes[$choice]) }
    }
    if ($found.Count -ne 1) {
        $reason = if ($found.Count) { 'ambiguous SDKU attribute' } else { 'unconfirmed SDKU attribute or data type' }
        return @{Reason=$reason; Object=$obj.Name; Note=$issue}
    }
    $pair = (@($found)[0]).Split([char]9)
    return @{Object=$obj.Name; Signal=$obj.Name+'.'+$pair[0]; Type=$pair[1]; Note=$issue}
}

$items = [Collections.Specialized.OrderedDictionary]::new()
$audit = [Collections.Generic.List[object]]::new()
$lineNumber = 1
$bindingsRows = @(Import-Csv -LiteralPath $Bindings -Delimiter ([char]9) -Encoding UTF8)
foreach ($key in 'object','parameter','active','driver','reference','direction','connection') {
    if (!$bindingsRows.Count -or $key -notin $bindingsRows[0].PSObject.Properties.Name) { throw "Missing addressAttrs column: $key" }
}
foreach ($row in $bindingsRows) {
    $lineNumber++
    if (!$row.reference -and !$row.object) { continue }
    $a = [pscustomobject]@{row=$lineNumber; object=$row.object; parameter=$row.parameter; active=$row.active;
        direction=$row.direction; connection=$row.connection; reference=$row.reference; normalizedReference=''; path=''; sdkuObject=''; signal=''; dataType=''; status=''; note=''}
    $audit.Add($a)
    if ($row.connection -ne $Connection) { $a.status='other connection'; continue }
    if ($row.reference -notmatch '^ns=2;s=([^,]+)(,.*)?$') { $a.status='unsupported NodeId'; continue }
    $suffix=$Matches[2]
    $a.path = (($Matches[1].Split('.') | ForEach-Object { Browse-Name $_ "bindings row $lineNumber" }) -join '.')
    $a.normalizedReference='ns=2;s='+$a.path+$suffix
    if ($row.active -eq 'false') { $a.status='inactive'; continue }
    if ($row.active -ne 'true' -or $row.direction -notin 'Input','Output','Both') { throw "Invalid active/direction in row $lineNumber" }
    if (!$a.path.StartsWith($Root+'.',[StringComparison]::Ordinal)) { $a.status='outside prefix'; continue }
    $result=Resolve-Address $a.path.Substring($Root.Length+1) $row
    $a.sdkuObject=$result.Object; $a.note=$result.Note
    if ($result.Reason) { $a.status=$result.Reason; continue }
    $a.signal=$result.Signal; $a.dataType=$result.Type; $a.status=$evidence
    $direction = switch ($row.direction) { 'Input' {'Output'} 'Output' {'Input'} 'Both' {'Both'} }
    if ($items.Contains($a.path)) {
        $prev=$items[$a.path]
        if ($prev.Signal -cne $a.signal -or $prev.Type -cne $a.dataType) { throw "Conflicting server signals at $($a.path)" }
        if ($prev.Direction -ne $direction) { $prev.Direction='Both' }
    } else { $items.Add($a.path,@{Signal=$a.signal;Type=$a.dataType;Direction=$direction}) }
}
if (!$audit.Count) { throw 'No bindings. Expected a UTF-8 tab-separated addressAttrs export.' }
$outputRows = [Collections.Generic.List[string]]::new()
$folders = [Collections.Generic.HashSet[string]]::new()
foreach ($path in $items.Keys) {
    $segments=$path.Split('.'); $branch=''
    for ($i=0; $i -lt $segments.Count-1; $i++) {
        $name=$segments[$i]; $next=if ($branch) { "$branch.$name" } else { $name }
        if ($items.Contains($next)) { throw "OPC path is both tag and folder: $next" }
        if ($folders.Add($next)) { $outputRows.Add((@($branch,$name,$name,'Node','F','','None','') -join "`t")) }
        $branch=$next
    }
    $tag=$items[$path]; $name=$segments[-1]
    $outputRows.Add((@($branch,$name,$name,'Node','T',$tag.Signal,$tag.Direction,$tag.Type) -join "`t"))
}
$audit | Export-Csv -LiteralPath $report -Delimiter ';' -Encoding UTF8 -NoTypeInformation
$temp = Join-Path ([IO.Path]::GetDirectoryName($Target)) ([IO.Path]::GetRandomFileName())
try {
    [IO.File]::WriteAllLines($temp,$outputRows,[Text.UTF8Encoding]::new($false))
    if ($Replace -and [IO.File]::Exists($Target)) { [IO.File]::Replace($temp,$Target,[NullString]::Value) }
    else { [IO.File]::Move($temp,$Target) }
} finally { if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) } }
Write-Output "Wrote $Target ($($items.Count) tags, $($folders.Count) folders). $($audit.Count) bindings accounted for in $report."
$pending = @($audit | Where-Object { !$_.signal -and $_.status -notin 'inactive','other connection' }).Count
if ($pending) { Write-Warning "$pending bindings could not be resolved. See the status column in $report." }
