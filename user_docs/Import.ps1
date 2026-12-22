#requires -Version 5.1
[CmdletBinding()]
param(
    [ValidateSet('menu','plan','check','pilot','publish','verify','test','page','section','step','links')]
    [string]$Mode='menu',
    [Alias('PageCode','SectionCode')]
    [string]$Code
)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$connection=$null
$secretValue=$null
$exitStatus=0

function Read-ImportSelection {
    param($Pages,[string]$Mode,[string]$Code)
    $sections=@($Pages | Where-Object { $_.parent -eq 'root' })
    $choices=if ($Mode -eq 'section') { $sections } else { $Pages }
    $interactive=!$Code
    $showSections=$interactive
    while ($true) {
        if ($showSections) {
            foreach ($section in $sections) { Write-Host $section.title }
            if ($Mode -eq 'page') {
                Write-Host 'Введите код статьи (03-04), код заглавной страницы раздела (03) или root для главной страницы.'
            } else {
                Write-Host 'Введите код раздела, например 03. Будут перенесены заглавная страница и все статьи раздела.'
            }
            Write-Host 'Для просмотра статей введите ?03, для возврата к списку разделов — ?.'
            $showSections=$false
        }
        if ($interactive) {
            $Code=([string](Read-Host 'Введите код или нажмите Enter для выхода')).Trim()
            if (!$Code) { return }
            if ($Code -eq '?') { $showSections=$true; continue }
            if ($Code -match '^\?([0-9]{2})$') {
                $sectionCode=$Matches[1]
                if ($sectionCode -notin $sections.code) { Write-Host 'Такого раздела нет.'; continue }
                foreach ($entry in $Pages) {
                    if ($entry.code -eq $sectionCode -or $entry.parent -eq $sectionCode) { Write-Host $entry.title }
                }
                continue
            }
        }
        $selected=@($choices | Where-Object { $_.code -eq $Code })
        if ($selected.Count -eq 1 -and $selected[0].title) { return $selected[0] }
        if (!$interactive) { throw 'Проверьте код страницы или раздела для выбранного режима.' }
        Write-Host 'Такого кода нет в выбранном режиме. Введите ? для просмотра разделов.'
    }
}

try {
    . (Join-Path $root 'Import-Core.ps1')
    . (Join-Path $root 'Transport.ps1')
    if ($Mode -eq 'menu') {
        Write-Host 'Platform Installer V2 · Confluence' -ForegroundColor Cyan
        Write-Host '1. Проверить комплект без сети'
        Write-Host '2. Проверить сервер и названия без записи'
        Write-Host '3. Опубликовать пробную страницу с двумя схемами'
        Write-Host '4. Перенести 116 страниц или продолжить перенос'
        Write-Host '5. Проверить результат на сервере без записи'
        Write-Host '6. Выполнить локальный тест импорта без сети'
        Write-Host '7. Перенести одну страницу по коду'
        Write-Host '8. Перенести раздел со всеми статьями'
        Write-Host '9. Переносить по одной странице с подтверждением каждого шага'
        Write-Host '10. Обновить переходы и масштаб схем на опубликованных страницах'
        $choice=Read-Host 'Введите номер или нажмите Enter для выхода'
        if (!$choice) { return }
        if ($choice -notmatch '^([1-9]|10)$') { throw 'Выберите режим от 1 до 10.' }
        $Mode=@('plan','check','pilot','publish','verify','test','page','section','step','links')[[int]$choice-1]
    }
    if ($Mode -in @('page','section')) {
        $manifest=[IO.File]::ReadAllText((Join-Path $root 'manifest.json')) | ConvertFrom-Json
        $selection=Read-ImportSelection -Pages $manifest.pages -Mode $Mode -Code $Code
        if (!$selection) { return }
        $Code=$selection.code
        Write-Host ('Вы выбрали «'+$selection.title+'».')
        Write-Host 'Программа также создаст недостающие родительские страницы, чтобы сохранить структуру документации.'
    } elseif ($Mode -eq 'links') {
        Write-Host 'Схемы уменьшатся до 60% от исходного размера. Для создания недостающих статей будет отдельное подтверждение.'
        if (!$Code) {
            $Code=([string](Read-Host 'Введите код статьи (00-01), pilot для пробы или ALL для всех перенесённых статей. Enter для выхода')).Trim()
            if (!$Code) { return }
        }
        if ($Code -notmatch '^(ALL|pilot|[0-9]{2}-[0-9]{2})$') { throw 'Нужен код статьи, pilot или ALL.' }
    } elseif ($Code) {
        throw 'Параметр -Code применим только в режимах page, section и links.'
    }
    if ($Mode -eq 'step') {
        Write-Host 'Программа пропустит уже перенесённые страницы. После остановки выберите пункт 9 для продолжения.'
    }
    if ($Mode -in @('page','section','step')) {
        Write-Host 'После переноса разделов выберите пункт 10 для обновления переходов в ранее загруженных схемах.'
    }
    if ($Mode -eq 'test') {
        . (Join-Path $root 'Test-Import.ps1')
        Invoke-ImportTests -Folder $root
        return
    }
    $options=Read-ImportSettings $root
    $preview=$options.PreviewRoot
    if ($preview -and ![IO.Path]::IsPathRooted($preview)) { $preview=Join-Path $root $preview }
    $server=''
    if ($Mode -ne 'plan') {
        $server=Get-ImportBaseUrl $options.BaseUrl $options.ParentId
        if (!$options.GitLabProject -and $Mode -in @('pilot','publish','verify','page','section','step','links')) {
            throw 'В settings.json заполните gitLabProject. Нужен адрес проекта в GitLab до части /-/tree/.'
        }
        Write-Host ("Сервер — {0}. Родитель — {1}." -f $server,$options.ParentId)
        if ($options.GitLabProject) { Write-Host ('Ссылки на код — '+$options.GitLabProject) }
        $secretValue=Read-Host 'Личный токен Confluence' -AsSecureString
        $connection=New-ImportClient $server $secretValue
    }
    if (!$options.GitLabProject) { Write-Host 'Перед публикацией укажите gitLabProject в settings.json.' }
    $params=@{
        Mode=$Mode
        Folder=$root
        WorkDir=$root
        Server=$server
        ParentId=$options.ParentId
        PreviewRoot=$preview
        Client=$connection
        Request={param($client,$method,$path,$payload) Invoke-ImportRequest $client $method $path $payload}
        Logger={param($line) Write-Host $line}
        ConfirmAction={
            param($op,$page)
            if ($op -eq 'targets') {
                $answer=Read-Host 'Введите PAGES для переноса перечисленных статей и их разделов. Enter — обновить схемы без создания страниц'
                return ($answer -ceq 'PAGES')
            }
            if ($op -eq 'step') {
                Write-Host ('Следующая страница — '+$page.Title)
                $answer=Read-Host 'Для переноса этой страницы введите +. Для остановки нажмите Enter'
                return ($answer -ceq '+')
            }
            $word=if ($op -eq 'pilot') { 'PILOT' } elseif ($op -eq 'links') { 'LINKS' } else { 'PUBLISH' }
            $answer=Read-Host "Для записи введите $word. Для отмены нажмите Enter"
            return ($answer -ceq $word)
        }
    }
    if ($Mode -in @('page','section','links')) { $params.Code=$Code }
    if ($Mode -eq 'links') { $params.OfferTargets=$true }
    Invoke-DocumentationImport @params
} catch {
    Write-Host ('Остановлено. '+$_.Exception.Message) -ForegroundColor Red
    $exitStatus=1
} finally {
    if ($null -ne $connection) { $connection.HttpClient.Dispose() }
    if ($null -ne $secretValue) { $secretValue.Dispose() }
}
if ($exitStatus -ne 0) { exit $exitStatus }
