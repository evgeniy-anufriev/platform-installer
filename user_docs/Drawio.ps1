# Переходы из интерактивного справочника. Слева — ID фигур, справа — код статьи.
# Суффикс -sN указывает на заголовок N внутри статьи. Порядок задают исходные файлы XML.
$script:ImportDiagramTargets = @{
    '00-01' = 'n0=09-01 n1=09-06 n2=09-15 n3=09-16 n4=09-17'
    '00-09' = 'panel0=00-09-s1 panel1=00-09-s2 panel2=00-09-s3 panel3=00-09-s4 panel4=00-09-s5 panel5=00-09-s6'
    '00-10' = 'panel0=00-10-s1 panel1=00-10-s2 panel2=00-10-s3 panel3=00-10-s5 panel4=00-10-s6 panel5=00-10-s8'
    '01-01' = 'c10=00-05 c17=09-01 c24=09-03 c31=03-01 c38=09-11 c45=01-05 c52=09-17 c59=12-04 c66=04-04'
    '01-02' = 'c6=00-05 c13=01-03 c20=12-04 c27=04-04'
    '01-03' = 'c10=09-01 c17=09-03 c24=01-05 c31=00-05 c38=03-01 c45=09-17 c69=12-04'
    '01-04' = 'c11=09-01 c18=09-03 c25=09-12 c32=09-06 c39=09-08 c46=09-18 c53=03-01 c60=09-09 c67=01-05'
    '01-04c' = 'n0=09-03 n1=09-05 n2=09-08 n3=09-06 n4=09-09 n5=12-02 n6=09-13 n7=09-18'
    '01-05' = 'c11=09-03 c18=09-13 c25=09-17 c32=09-14 c39=09-15 c46=09-16 c53=12-04 c60=05-01 c67=09-12'
    '01-05c' = 'n0=09-13 n1=09-14 n2=09-15 n3=12-03 n4=10-09 n5=09-16 n6=09-17 n7=05-05'
    '01-06a' = 'h0,v4=09-01 h1,v5=09-03 h2,v6=09-08 h3,v7=09-13'
    '01-06b' = 'h0,v4=09-03 h1,v5=09-08 h2,v6=09-13 h3,v7=12-04'
    '02-01' = 'ui=09-01 api=09-02 app=09-03 file=12-02 edit=09-06 start=09-08 role=05-01 ctl=09-16 proto=09-13'
    '02-02' = 'node0=02-02-s1 v10,v11,v12=02-02-s1 node1=02-02-s2 v20,v21,v22=02-02-s2 node2=02-02-s3 v30,v31,v32=02-02-s3 node3=02-02-s4 v40,v41,v42=02-02-s4'
    '02-03' = 'layer0=09-01 v10,v11,v12=02-03-s1 layer1=09-06 v19,v20,v21=02-03-s1 layer2=09-15 v28,v29,v30=02-03-s1 layer3=05-01 v37,v38,v39=02-03-s1'
    '02-04' = 'node0=02-04-s1 v10,v11,v12=02-04-s1 node1=02-04-s2 v20,v21,v22=02-04-s2 node2=02-04-s3 v30,v31,v32=02-04-s3 node3=02-04-s4 v40,v41,v42=02-04-s4'
    '03-01' = 'node0=03-01-s1 v10,v11,v12=03-01-s1 node1=03-01-s2 v20,v21,v22=03-01-s2 node2=03-01-s3 v30,v31,v32=03-01-s3 node3=03-01-s4 v40,v41,v42=03-01-s4'
    '03-02' = 'h0,v4=09-01 h1,v5=09-03 h2,v6=01-05 h3,v7=12-04'
    '03-03' = 'node0=03-03-s1 v10,v11,v12=03-03-s1 node1=03-03-s2 v20,v21,v22=03-03-s2 node2=03-03-s3 v30,v31,v32=03-03-s3 node3=03-03-s4 v40,v41,v42=03-03-s4'
    '03-04' = 'node0=03-04-s1 v10,v11,v12=03-04-s1 node1=03-04-s2 v20,v21,v22=03-04-s2 node2=03-04-s3 v30,v31,v32=03-04-s3 node3=03-04-s4 v40,v41,v42=03-04-s4'
    '03-05' = 'node0=03-05-s1 v10,v11,v12=03-05-s1 node1=03-05-s2 v20,v21,v22=03-05-s2 node2=03-05-s3 v30,v31,v32=03-05-s3 node3=03-05-s4 v40,v41,v42=03-05-s4'
    '04-01' = 'node0=04-01-s1 v10,v11,v12=04-01-s1 node1=04-01-s2 v20,v21,v22=04-01-s2 node2=04-01-s3 v30,v31,v32=04-01-s3 node3=04-01-s4 v40,v41,v42=04-01-s4'
    '04-02' = 'node0=04-02-s1 v10,v11,v12=04-02-s1 node1=04-02-s2 v20,v21,v22=04-02-s2 node2=04-02-s3 v30,v31,v32=04-02-s3 node3=04-02-s4 v40,v41,v42=04-02-s4'
    '04-03' = 'node0=04-03-s1 v10,v11,v12=04-03-s1 node1=04-03-s2 v20,v21,v22=04-03-s2 node2=04-03-s3 v30,v31,v32=04-03-s3 node3=04-03-s4 v40,v41,v42=04-03-s4'
    '04-03c' = 'n0=05-06 n1=04-03-s3 n2=05-02 n3=09-19 n4=09-19 n5=04-04'
    '04-04' = 'node0=04-04-s1 v10,v11,v12=04-04-s1 node1=04-04-s2 v20,v21,v22=04-04-s2 node2=04-04-s3 v30,v31,v32=04-04-s3 node3=04-04-s4 v40,v41,v42=04-04-s4'
    '04-05' = 'node0=04-05-s1 v10,v11,v12=04-05-s1 node1=04-05-s2 v20,v21,v22=04-05-s2 node2=04-05-s3 v30,v31,v32=04-05-s3 node3=04-05-s4 v40,v41,v42=04-05-s4'
    '04-06' = 'node0=04-06-s1 v10,v11,v12=04-06-s1 node1=04-06-s2 v20,v21,v22=04-06-s2 node2=04-06-s3 v30,v31,v32=04-06-s3 node3=04-06-s4 v40,v41,v42=04-06-s4'
    '05-01' = 'input=05-01-s1 gen=05-01-s2 reg=05-01-s2 apply=05-01-s3 files=05-01-s2 verify=05-01-s4 testa=05-01-s4 window=05-01-s4 testb=05-01-s4'
    '05-02' = 'node0=05-02-s1 v10,v11,v12=05-02-s1 node1=05-02-s2 v20,v21,v22=05-02-s2 node2=05-02-s3 v30,v31,v32=05-02-s3 node3=05-02-s4 v40,v41,v42=05-02-s4'
    '05-03' = 'panel0=05-03-s1 panel1=05-03-s2 panel2=05-03-s3 panel3=05-03-s4 panel4=05-03-s4 panel5=05-03-s5'
    '05-04' = 'node0=05-04-s1 v10,v11,v12=05-04-s1 node1=05-04-s2 v20,v21,v22=05-04-s2 node2=05-04-s3 v30,v31,v32=05-04-s3 node3=05-04-s4 v40,v41,v42=05-04-s4'
    '05-05' = 'node0=05-05-s1 v10,v11,v12=05-05-s1 node1=05-05-s2 v20,v21,v22=05-05-s2 node2=05-05-s3 v30,v31,v32=05-05-s3 node3=05-05-s4 v40,v41,v42=05-05-s4'
    '05-05b' = 'a=13-01 b=04-02 port=09-16 cfg=12-04 check=05-05-s5'
    '05-06' = 'node0=05-06-s1 v10,v11,v12=05-06-s1 node1=05-06-s2 v20,v21,v22=05-06-s2 node2=05-06-s3 v30,v31,v32=05-06-s3 node3=05-06-s4 v40,v41,v42=05-06-s4'
    '05-07' = 'panel0=05-07-s2 panel1=05-07-s3 panel2=05-07-s4 panel3=05-07-s5 panel4=05-07-s7 panel5=05-07-s8'
    '05-08' = 'panel0=05-08-s2 panel1=05-08-s3 panel2=05-08-s4 panel3=05-08-s6 panel4=05-08-s8 panel5=05-08-s10'
    '05-09' = 'panel0=05-09-s2 panel1=05-09-s3 panel2=05-09-s4 panel3=05-09-s5 panel4=05-09-s6 panel5=05-09-s7'
    '05-10' = 'panel0=05-10-s1 panel1=05-10-s2 panel2=05-10-s3 panel3=05-10-s4 panel4=05-10-s5 panel5=05-10-s6'
    '06-01' = 'node0=06-01-s1 v10,v11,v12=06-01-s1 node1=06-01-s2 v20,v21,v22=06-01-s2 node2=06-01-s3 v30,v31,v32=06-01-s3 node3=06-01-s4 v40,v41,v42=06-01-s4'
    '06-02' = 'node0=06-02-s1 v10,v11,v12=06-02-s1 node1=06-02-s2 v20,v21,v22=06-02-s2 node2=06-02-s3 v30,v31,v32=06-02-s3 node3=06-02-s4 v40,v41,v42=06-02-s4'
    '06-03' = 'node0=06-03-s1 v10,v11,v12=06-03-s1 node1=06-03-s2 v20,v21,v22=06-03-s2 node2=06-03-s3 v30,v31,v32=06-03-s3 node3=06-03-s4 v40,v41,v42=06-03-s4'
    '06-04' = 'panel0=06-04-s1 panel1=06-04-s2 panel2=06-04-s4 panel3=06-04-s5 panel4=06-04-s5 panel5=06-04-s6'
    '08-01' = 'n0=09-04 n1=09-10 n2=09-05 n3=04-02'
    '08-02' = 'n0=09-19 n1=09-06 n2=09-14 n3=09-15'
    '08-03' = 'n0=09-08 n1=09-16 n2=09-18 n3=11-03'
    '08-04' = 'panel0=08-04-s1 panel1=08-04-s2 panel2=08-04-s3 panel3=08-04-s4 panel4=08-04-s5 panel5=08-04-s6'
    '09-01' = 'n0=09-01-s4 n1=09-02 n2=09-03 n3=09-05'
    '09-02' = 'n0=09-02-s4 n1=09-02-s4 n2=09-02-s4 n3=09-03'
    '09-03' = 'n0=09-03-s4 n1=09-04 n2=09-06 n3=09-03-s4'
    '09-04' = 'n0=09-03 n1=09-04-s4 n2=09-04-s4 n3=09-06'
    '09-05' = 'n0=09-03 n1=09-05-s4 n2=09-06 n3=09-06'
    '09-06' = 'n0=09-03 n1=09-05 n2=09-06-s4 n3=09-06-s4 n4=09-06-s4'
    '09-07' = 'n0=09-09 n1=09-13 n2=09-07-s4 n3=09-03'
    '09-08' = 'n0=09-03 n1=09-08-s4 n2=09-08-s4 n3=09-09'
    '09-09' = 'n0=09-08 n1=09-09-s4 n2=09-09-s4 n3=09-13 n4=09-15'
    '09-10' = 'n0=09-03 n1=09-10-s4 n2=09-10-s4 n3=09-10-s4 n4=09-10-s4'
    '09-11' = 'n0=09-03 n1=09-11-s4 n2=09-11-s4 n3=09-06 n4=09-04'
    '09-12' = 'n0=09-12-s4 n1=09-08 n2=09-09 n3=09-13 n4=09-13'
    '09-13' = 'n0=09-09 n1=09-13-s4 n2=09-13-s4 n3=09-13-s4 n4=09-16'
    '09-14' = 'n0=09-13 n1=09-13 n2=09-14-s4 n3=09-14-s4 n4=09-14-s4 n5=09-14-s4'
    '09-15' = 'n0=09-15-s4 n1=09-15-s4 n2=09-15-s4 n3=09-15-s4 n4=09-13'
    '09-16' = 'n0=09-16-s4 n1=09-16-s4 n2=09-16-s4 n3=09-16-s4 n4=09-16-s4 n5=09-16-s4'
    '09-17' = 'n0=09-16 n1=09-17-s4 n2=09-09 n3=09-13'
    '09-18' = 'n0=09-03 n1=09-18-s4 n2=09-18-s4 n3=09-09 n4=09-13 n5=09-18-s4'
    '09-19' = 'n0=09-06 n1=09-19-s4 n2=09-19-s4 n3=09-19-s4 n4=09-19-s4'
    '10-01' = 'n0=09-03 n1=09-04 n2=09-04 n3=09-06'
    '10-02' = 'n0=09-01 n1=09-02 n2=09-03 n3=09-05 n4=09-06 n5=09-06'
    '10-03' = 'n0=09-03 n1=09-05 n2=09-06 n3=09-03 n4=09-05'
    '10-03b' = 'n0=09-06 n1=09-06 n2=09-06 n3=09-06 n4=09-05'
    '10-04' = 'n0=09-02 n1=09-03 n2=09-09 n3=09-13 n4=09-13'
    '10-04b' = 'n0=09-14 n1=09-14 n2=09-07 n3=09-03'
    '10-05' = 'n0=09-03 n1=09-10 n2=09-10 n3=09-10 n4=09-10'
    '10-06' = 'n0=09-03 n1=09-03 n2=09-11 n3=09-11'
    '10-06b' = 'n0=09-06 n1=09-04 n2=09-06'
    '10-07' = 'n0=09-06 n1=09-19 n2=09-19 n3=09-19 n4=09-19'
    '10-08' = 'n0=09-01 n1=09-02 n2=09-03 n3=09-03 n4=09-08 n5=09-08'
    '10-08b' = 'n0=09-09 n1=09-09 n2=09-13 n3=09-15 n4=09-15'
    '10-09' = 'n0=09-03 n1=09-03 n2=09-08 n3=09-03 n4=09-08'
    '10-09b' = 'n0=09-08 n1=09-08 n2=09-09 n3=09-13'
    '10-10' = 'n0=09-13 n1=09-13 n2=09-13 n3=09-16 n4=09-16'
    '10-10b' = 'n0=09-16 n1=09-16 n2=09-16 n3=09-16'
    '10-11' = 'n0=09-03 n1=09-18 n2=09-18 n3=09-09 n4=09-13 n5=09-18'
    '10-11b' = 'send=10-11-s1 desktop=10-11-s2 browser=10-11-s2 react=10-11-s2 lines=10-11-s2 progress=10-11-s3 view=10-11-s2 gap=10-11-s3 read=10-11-s3 resume=10-11-s4 special=10-11-s4 v51,v52=10-11-s5'
    '10-12' = 'n0=09-03 n1=09-08 n2=09-09 n3=09-13 n4=09-17'
    '10-13' = 'n0=09-12 n1=09-08 n2=09-09 n3=09-13 n4=09-13'
    '10-13b' = 'n0=09-09 n1=09-13 n2=09-13 n3=09-13'
    '10-14' = 'n0=09-01 n1=09-06 n2=09-06 n3=09-03'
    '10-14b' = 'n0=09-14 n1=09-14 n2=09-14'
    '10-15' = 'n0=09-05 n1=09-05 n2=09-03 n3=09-05'
    '10-16' = 'panel0=10-16-s1 panel1=10-16-s2 panel2=10-16-s3 panel3=10-16-s3 panel4=10-16-s4'
    '11-01' = 'n0=09-03 n1=09-03 n2=09-03'
    '11-02' = 'n0=09-05 n1=09-05 n2=09-05 n3=09-05'
    '11-03' = 'n0=09-08 n1=09-08 n2=09-08'
    '11-04' = 'n0=09-10 n1=09-10 n2=09-10 n3=09-10'
    '11-05' = 'n0=09-11 n1=09-11 n2=09-11'
    '11-06' = 'waiting=11-06-s1 connection=11-06-s4 starting=11-06-s3 failed=11-06-s2 running=11-06-s3 passed=11-06-s2 cancel=11-06-s5 cancelled=11-06-s5 lost=11-06-s3 stopped=11-06-s2 invalid=11-06-s1'
    '11-07' = 'n0=09-13 n1=09-13 n2=09-13'
    '13-01' = 'n0=09-05 n1=09-06 n2=09-14 n3=09-15 n4=09-16 n5=12-04'
    '15-02' = 'panel0=15-02-s1 panel1=15-02-s1 panel2=15-02-s2 panel3=15-02-s3 panel4=15-02-s4'
}

function Get-ImportFileHash {
    param($Record,$File)
    if ($Record.linked -and $Record.linked[$File.Name]) { return $Record.linked[$File.Name] }
    return $File.Hash
}

function Find-ImportDiagramTargets {
    param($Pages,$Catalog,$State,$Space,$Client,$Request,$Logger)
    $wanted=@{}
    $existing=@{}
    $publish=@{}
    foreach ($page in $Pages) {
        $rec=$State.pages[$page.Code]
        if ($rec.phase -ne 'done' -or $rec.update) { continue }
        foreach ($file in $page.Files) {
            if (!$file.Diagram) { continue }
            $key=[IO.Path]::GetFileNameWithoutExtension($file.Name)
            foreach ($entry in $script:ImportDiagramTargets[$key].Split(' ')) {
                $target=($entry.Split('=')[1] -split '-s',2)[0]
                if ($State.pages[$target].phase -ne 'done') { $wanted[$target]=$true }
            }
        }
    }
    # Проверяем только прямые переходы исходных схем. Найденные чужие страницы
    # не становятся управляемыми страницами импортёра.
    $titles=@{}
    foreach ($item in $Catalog) { $titles[$item.Code]=$item.Title }
    foreach ($item in $Catalog) {
        $code=$item.Code
        if (!$wanted[$code]) { continue }
        if (!$State.pages[$code]) {
            $path='content?spaceKey='+[uri]::EscapeDataString($Space)+'&title='+[uri]::EscapeDataString($item.Title)+'&type=page&status=current&expand=space,ancestors&limit=2'
            $list=& $Request $Client 'GET' $path $null
            if ($null -eq $list.results) { throw "Нет ответа при поиске статьи $code." }
            if ($list.results.Count) {
                $row=$list.results[0]
                $parents=@($row.ancestors)
                if ($list.results.Count -eq 1 -and $row.type -eq 'page' -and $row.status -eq 'current' -and
                    $row.title -ceq $item.Title -and $row.space.key -ceq $Space -and $row.id -match '^[1-9][0-9]*$' -and
                    $parents.Count -ge 2 -and $parents[-2].id -eq $State.pages.root.id -and
                    (($State.pages[$item.Parent] -and $parents[-1].id -eq $State.pages[$item.Parent].id) -or
                     (!$State.pages[$item.Parent] -and $parents[-1].title -ceq $titles[$item.Parent]))) {
                    $existing[$code]=@{id=[string]$row.id}
                    & $Logger "Найдена статья $code в том же дереве. Добавлю только ссылку."
                } else {
                    & $Logger "[TARGET_CONFLICT $code] Не удалось подтвердить место статьи. Ссылка не добавлена."
                }
                continue
            }
        }
        $publish[$code]=$true
        $publish[$item.Parent]=$true
        $publish['root']=$true
    }
    return @{Existing=$existing;Publish=$publish}
}

function Set-CompactDiagramSize {
    param([xml]$Document)
    # Масштаб применяется к исходной геометрии, а просмотрщик открывает файл при 100%.
    # Доли на границах блоков (entryX, exitY и т. п.) и радиус в процентах не меняются.
    $culture=[Globalization.CultureInfo]::InvariantCulture
    $dimensions='//mxGraphModel/@pageWidth | //mxGraphModel/@pageHeight | //mxPoint/@x | //mxPoint/@y | '+
        '//mxGeometry[not(@relative="1")]/@x | //mxGeometry[not(@relative="1")]/@y | //mxGeometry/@width | //mxGeometry/@height'
    foreach ($attr in $Document.SelectNodes($dimensions)) {
        $attr.Value=([double]::Parse($attr.Value,$culture)*0.6).ToString('0.######',$culture)
    }
    foreach ($style in $Document.SelectNodes('//mxCell/@style')) {
        $style.Value=[regex]::Replace($style.Value,'(?<!\w)(fontSize|strokeWidth|endSize|startSize)=([0-9.]+)(?=;|$)',{
            param($m)
            $size=[double]::Parse($m.Groups[2].Value,$culture)*0.6
            return $m.Groups[1].Value+'='+$size.ToString('0.######',$culture)
        })
    }
}

function New-LinkedDiagram {
    param($File,$Page,$PageMap,[string]$Server,[string]$View,[switch]$OriginalSize)
    $key=[IO.Path]::GetFileNameWithoutExtension($File.Name)
    $mapping=$script:ImportDiagramTargets[$key]
    if (!$mapping) { throw "Для схемы $key нет карты переходов." }
    $links=@{}
    $missing=@{}
    $count=0
    $headings=[regex]::Matches($Page.Body,'<h2>(.*?)</h2>')
    $rendered=[regex]::Matches($View,'(?i)<h2\b[^>]*\bid="([^"]+)"')
    foreach ($entry in $mapping.Split(' ')) {
        $ids,$target=$entry.Split('=')
        $article,$section=$target -split '-s',2
        $id=[string]$PageMap[$article].id
        if (!$id) { $missing[$article]=$true; continue }
        if ($id -notmatch '^[1-9][0-9]*$') { throw "Некорректный ID статьи $article." }
        $url=$Server+'/pages/viewpage.action?pageId='+$id
        if ($section) {
            $index=[int]$section-1
            if ($article -ne $Page.Code -or $index -lt 0 -or $index -ge $headings.Count) {
                throw "Не найден заголовок $target для $key."
            }
            # При обновлении берём ID из HTML Confluence. До первой публикации
            # используем стандартный адрес заголовка в Confluence Data Center.
            if ($rendered.Count -eq $headings.Count) {
                $anchor=[Net.WebUtility]::HtmlDecode($rendered[$index].Groups[1].Value)
            } else {
                $heading=[Net.WebUtility]::HtmlDecode($headings[$index].Groups[1].Value)
                $anchor=($Page.Title+'-'+$heading) -replace '\s',''
            }
            $url+='#'+[Uri]::EscapeDataString($anchor)
        }
        foreach ($cellId in $ids.Split(',')) { $links[$cellId]=$url }
        $count++
    }
    $bytes=$File.Bytes
    if ($count -or !$OriginalSize) {
        # В draw.io ссылка относится к UserObject. У группы и её подписей
        # одинаковый переход, поэтому клик по тексту тоже работает.
        $doc=New-Object System.Xml.XmlDocument
        $doc.XmlResolver=$null
        $doc.LoadXml([Text.Encoding]::UTF8.GetString($bytes))
        if (!$OriginalSize) { Set-CompactDiagramSize $doc }
        $cells=@($doc.SelectNodes('/mxfile/diagram/mxGraphModel/root/mxCell[@vertex="1"]'))
        $unmatched=@{}+$links
        foreach ($cell in $cells) {
            $cellId=$cell.GetAttribute('id')
            $parent=$cell.GetAttribute('parent')
            $href=$links[$cellId]
            if ($href) { $unmatched.Remove($cellId) } else { $href=$links[$parent] }
            if (!$href) { continue }
            $obj=$doc.CreateElement('UserObject')
            $obj.SetAttribute('id',$cellId)
            $obj.SetAttribute('label',$cell.GetAttribute('value'))
            $obj.SetAttribute('link',$href)
            $cell.RemoveAttribute('id')
            $cell.RemoveAttribute('value')
            [void]$cell.ParentNode.ReplaceChild($obj,$cell)
            [void]$obj.AppendChild($cell)
        }
        if ($unmatched.Count) { throw "В файле $key не найдены блоки переходов." }
        $bytes=[Text.Encoding]::UTF8.GetBytes($doc.OuterXml)
    }
    return [pscustomobject]@{
        Name=$File.Name; Mime=$File.Mime; Bytes=$bytes; Hash=(Get-DocumentHash $bytes)
        LinkCount=$count; Missing=(($missing.Keys | Sort-Object) -join ', ')
    }
}

function Set-ImportDiagramOptions {
    param([string]$Value,$Versions,[switch]$OriginalSize)
    # Меняем только параметры макроса. Остальную разметку возвращаем без пересборки XML.
    $pattern='(?s)<ac:structured-macro\b(?=[^>]*\bac:name="drawio")[^>]*>.*?</ac:structured-macro>'
    return [regex]::Replace($Value,$pattern,{
        param($macro)
        $text=$macro.Value
        $name=[regex]::Match($text,'<ac:parameter\b[^>]*ac:name="diagramName"[^>]*>([^<]+)</ac:parameter>').Groups[1].Value
        if (!$name -or !$Versions[$name]) { throw 'Не удалось определить вложение макроса draw.io.' }
        $zoom=if ($OriginalSize) { '0.6' } else { '1' }
        $options=[ordered]@{revision=[string]$Versions[$name]; zoom=$zoom; simple='0'; fitWindow='false'; viewerToolbar='true'}
        foreach ($param in $options.Keys) {
            $rx='(<ac:parameter\b[^>]*ac:name="'+$param+'"[^>]*>)[^<]*(</ac:parameter>)'
            $valueText=$options[$param]
            if ([regex]::IsMatch($text,$rx)) {
                $text=[regex]::Replace($text,$rx,{param($m) $m.Groups[1].Value+$valueText+$m.Groups[2].Value})
            } else {
                $text=$text.Replace('</ac:structured-macro>','<ac:parameter ac:name="'+$param+'">'+$valueText+'</ac:parameter></ac:structured-macro>')
            }
        }
        return $text
    })
}


function Get-CheckedDiagramAttachment {
    param($List,$File,$Id,$Client,$Request)
    if ($List._links.next) { throw "Неполный список вложений на странице $Id." }
    $items=@($List.results | Where-Object { $_.title -ceq $File.Name })
    if ($items.Count -ne 1 -or $items[0].id -notmatch '^[1-9][0-9]*$' -or
        $items[0].version.number -notmatch '^[1-9][0-9]*$' -or !$items[0]._links.download) {
        throw "Не удалось проверить вложение $($File.Name) на странице $Id."
    }
    $data=& $Request $Client 'DOWNLOAD' $Id $items[0]._links.download
    if ($data -isnot [byte[]]) { throw "Не удалось скачать $($File.Name)." }
    return @{Id=[string]$items[0].id; Version=[int]$items[0].version.number; Hash=(Get-DocumentHash $data)}
}

function Test-ImportArticleBody {
    param($Page,[string]$Body,$Renamed)
    # Сравниваем с исходной статьёй без параметров просмотра draw.io.
    # Название файла и место схемы в тексте должны сохраниться.
    $doc=Read-ImportFragment $Body
    $source=Read-ImportFragment $Page.Body
    $files=@{}
    foreach ($file in $Page.Files) {
        if ($file.Diagram) { $files[$file.Name]=$file.Path }
    }
    foreach ($macro in @($doc.GetElementsByTagName('ac:structured-macro'))) {
        if ($macro.GetAttribute('ac:name') -cne 'drawio') { continue }
        $names=@($macro.GetElementsByTagName('ac:parameter') | Where-Object { $_.GetAttribute('ac:name') -ceq 'diagramName' })
        if ($names.Count -ne 1) { return $false }
        $fileName=[string]$names[0].InnerText
        if (!$files.ContainsKey($fileName)) { return $false }
        $marker=$doc.CreateComment('DRAWIO:'+$files[$fileName])
        [void]$macro.ParentNode.ReplaceChild($marker,$macro)
        $files.Remove($fileName)
    }
    if ($files.Count) { return $false }
    $currentKey=Get-ImportStorageKey $doc.DocumentElement.InnerXml
    if ($currentKey -ceq (Get-ImportStorageKey $source.DocumentElement.InnerXml)) { return $true }
    if (!$Renamed.Count) { return $false }
    $updated=Read-ImportFragment (Get-CurrentImportLinks $Page.Body $Renamed)
    return $currentKey -ceq (Get-ImportStorageKey $updated.DocumentElement.InnerXml)
}

function Update-ImportDiagrams {
    param($State,$ParentId,$Space,$Client,$Request,$Pages,$Server,$Journal,$Logger,$ConfirmAction,$Existing,$Renamed,$ParentTitles)
    $published=@($Pages | Where-Object { $State.pages[$_.Code].phase -eq 'done' })
    if (!$published.Count) { throw 'В журнале нет завершённого переноса для выбранных схем. Сначала завершите импорт в прежней папке.' }
    & $Logger ("[draw.io] Страниц со схемами в журнале — {0}. Обновятся только схемы из исходного комплекта и их параметры." -f $published.Count)
    $batch=($Pages.Count -gt 1)
    $skipped=@()
    $destinations=@{}+$State.pages
    foreach ($target in $Existing.Keys) { $destinations[$target]=$Existing[$target] }
    $approved=$false
    $changed=0
    $filesUpdated=0
    :pageLoop foreach ($page in $published) {
        $code=$page.Code
        $rec=$State.pages[$code]
        if ($rec.id -notmatch '^[1-9][0-9]*$') { throw "Не найден ID страницы $code." }
        $ancestor=$ParentId
        if ($page.Parent) { $ancestor=$State.pages[$page.Parent].id }
        $path='content/'+$rec.id
        # HTML нужен только для переходов на заголовки внутри статьи.
        $get=$path+'?expand=space,ancestors,version,body.storage'
        $read=$get
        foreach ($file in $page.Files) {
            if ($file.Diagram -and $script:ImportDiagramTargets[[IO.Path]::GetFileNameWithoutExtension($file.Name)] -match '-s[0-9]') {
                $read+=',body.view'
                break
            }
        }
        $row=& $Request $Client 'GET' $read $null
        Confirm-ImportedLocation $row $page $ancestor $Space $rec.id
        $page.Title=[string]$row.title
        foreach ($parent in $row.ancestors) {
            $oldTitle=$ParentTitles[[string]$parent.id]
            if ($oldTitle -and $parent.title -and $parent.title -cne $oldTitle) {
                $Renamed[$oldTitle]=[string]$parent.title
            }
        }
        $body=[string]$row.body.storage.value
        if (!$body -or $row.version.number -notmatch '^[1-9][0-9]*$') { throw "[NO_STORAGE $code] Сервер не вернул текст или версию страницы." }
        $bodyHash=Get-DocumentHash $body
        $nextVersion=[int]$rec.version+1
        $applied=($rec.update -and $row.version.number -eq $nextVersion -and (Get-ImportStorageKey $body) -eq $rec.update.key)
        $refresh=(!$applied -and ($row.version.number -ne $rec.version -or $bodyHash -ne $rec.hash))
        if ($refresh) {
            $versionsText="v$($rec.version) -> v$($row.version.number)"
            if ($rec.update -or [int]$row.version.number -lt [int]$rec.version -or
                ($bodyHash -ne $rec.hash -and !(Test-ImportArticleBody $page $body $Renamed))) {
                $message="[PAGE_CHANGED $code $versionsText] Страница отличается от журнала. Не удалось подтвердить совпадение статьи. Запись пропущена."
                if (!$batch) { throw $message }
                & $Logger $message
                $skipped+=$code
                continue
            }
            & $Logger "[PAGE_OK $code $versionsText] Текст и ссылки совпадают. Проверяю вложения."
            $nextVersion=[int]$row.version.number+1
        }
        $attPath=$path+'/child/attachment'
        $listPath=$attPath+'?expand=version&limit=100'
        $list=& $Request $Client 'GET' $listPath $null
        $writes=@()
        $versions=@{}
        $previous=@{}
        $hashes=@{}
        $linkCount=0
        # Прерванное обновление старой версии завершаем с теми же байтами и параметрами.
        $originalSize=($rec.update -and !$rec.update.compact)
        foreach ($file in $page.Files) {
            if (!$file.Diagram) { continue }
            $oldHash=Get-ImportFileHash $rec $file
            $current=Get-CheckedDiagramAttachment $list $file $rec.id $Client $Request
            $payload=New-LinkedDiagram $file $page $destinations $Server $row.body.view.value -OriginalSize:$originalSize
            $name=$file.Name
            $hashes[$name]=$payload.Hash
            $linkCount+=$payload.LinkCount
            if ($payload.Missing) { & $Logger "Для $name не хватает страниц $($payload.Missing). После их публикации повторите пункт 10." }
            $change=($payload.Hash -ne $oldHash)
            $next=$current.Version+[int]$change
            if ($rec.update) {
                $next=[int]$rec.update.versions.$name
                if (!$next -or $rec.update.hashes.$name -ne $payload.Hash) { throw "Изменились адреса переходов для $name. Запись остановлена." }
            }
            $previous[$name]=$next-[int]$change
            $versions[$name]=$next
            if ($current.Version -eq $next -and $current.Hash -eq $payload.Hash) { continue }
            if ($applied -or !$change -or $current.Version -ne $previous[$name] -or $current.Hash -ne $oldHash) {
                $message="[DIAGRAM_CHANGED $code] Схема $name отличается от сохранённой. Запись пропущена."
                if (!$batch) { throw $message }
                & $Logger $message
                $skipped+=$code
                continue pageLoop
            }
            $writes+=@{Id=$current.Id; File=$payload}
        }
        if (!$applied) {
            Confirm-ImportedBody $page $body $previous
            $newBody=Set-ImportDiagramOptions $body $versions -OriginalSize:$originalSize
            Confirm-ImportedBody $page $newBody $versions
            if ($newBody -ceq $body -and !$rec.update -and !$writes.Count) {
                if ($refresh) {
                    $rec.version=[int]$row.version.number
                    $rec.hash=$bodyHash
                    Save-ImportState $Journal $State
                    & $Logger "[JOURNAL $code] Обновлён только локальный журнал."
                }
                if ($published.Count -eq 1) { & $Logger "Страница $code уже обновлена. Переходов — $linkCount." }
                continue
            }
            $key=Get-ImportStorageKey $newBody
            if ($rec.update -and $rec.update.key -ne $key) { throw "Изменилась разметка страницы $code." }
            & $Logger ("{0} · переходов — {1}, новых версий схем — {2}, масштаб — 60%." -f $page.Title,$linkCount,$writes.Count)
            if (!$approved) {
                if (!(& $ConfirmAction 'links')) { & $Logger 'Отменено до записи.'; return }
                $approved=$true
            }
            # Сохраняем ожидаемые версии до POST и PUT. После обрыва сверяем, что сервер уже принял.
            $rec.version=[int]$row.version.number
            $rec.hash=$bodyHash
            $rec.update=@{key=$key; versions=$versions; hashes=$hashes; compact=(!$originalSize)}
            Save-ImportState $Journal $State
            foreach ($write in $writes) {
                $null=& $Request $Client 'UPLOAD' ($attPath+'/'+$write.Id+'/data') $write.File
                $list=& $Request $Client 'GET' $listPath $null
                $fresh=Get-CheckedDiagramAttachment $list $write.File $rec.id $Client $Request
                if ($fresh.Id -ne $write.Id -or $fresh.Version -ne $versions[$write.File.Name] -or $fresh.Hash -ne $write.File.Hash) {
                    throw "Сервер не подтвердил новую версию $($write.File.Name)."
                }
                $filesUpdated++
            }
            $update=@{id=$rec.id;type='page';title=$page.Title;version=@{number=$nextVersion;minorEdit=$true}
                body=@{storage=@{representation='storage';value=$newBody}}}
            $null=& $Request $Client 'PUT' $path $update
            $row=& $Request $Client 'GET' $get $null
            Confirm-ImportedLocation $row $page $ancestor $Space $rec.id
            $body=[string]$row.body.storage.value
        }
        if ($row.id -ne $rec.id -or $row.version.number -ne $nextVersion -or (Get-ImportStorageKey $body) -ne $rec.update.key) {
            throw "Не удалось подтвердить обновление $code. Проверьте страницу и сохраните журнал."
        }
        Confirm-ImportedBody $page $body $versions
        $rec.version=$nextVersion
        $rec.hash=Get-DocumentHash $body
        $rec.linked=$hashes
        $rec.Remove('update')
        Save-ImportState $Journal $State
        $changed++
        & $Logger "Готово — $Server/pages/viewpage.action?pageId=$($rec.id)"
        if ($originalSize) { & $Logger "Завершена прежняя запись $code. Для уменьшения схемы повторите пункт 10." }
    }
    & $Logger "Обновлено страниц — $changed. Загружено новых версий схем — $filesUpdated."
    if ($skipped.Count) { & $Logger ("[SKIPPED] Пропущены страницы — "+($skipped -join ', ')) }
}
