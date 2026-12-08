#requires -Version 5.1
<#
.SYNOPSIS
    Номера задач из сообщений коммитов основной ветки каждого репозитория.
.EXAMPLE
    .\Get-ProjectTasks.ps1 evoscada 2026-12-01
.EXAMPLE
    .\Get-ProjectTasks.ps1 EVOSCADA 2026-12-01 -Credential (Get-Credential)
.EXAMPLE
    .\Get-ProjectTasks.ps1 EVOSCADA 2026-12-01 -Repository data-manager,evo-scheduler -Credential (Get-Credential)
.PARAMETER Repository
    Имена репозиториев внутри проекта. Для подгруппы GitLab укажите путь подгруппа/репозиторий.
.NOTES
    GIT_REPORT_PROVIDER: GitLab (группа с подгруппами), GitHub (организация)
    или Bitbucket (Server/Data Center, ключ проекта).
    GIT_REPORT_API: базовый HTTPS URL REST API, включая /api/v4 (GitLab),
    /rest/api/1.0 (Bitbucket), /api/v3 (GitHub Enterprise) либо https://api.github.com.
    GIT_REPORT_TOKEN: необязательный токен чтения для указанного API.
    GIT_REPORT_PATTERN: необязательное регулярное выражение для номера задачи.
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory, Position=0)][string]$Project,
    [Parameter(Mandatory, Position=1)][string]$Since,
    [ValidateNotNull()][pscredential]$Credential,
    [ValidateNotNullOrEmpty()][string[]]$Repository
)
$ErrorActionPreference = 'Stop'
$start = [datetime]::ParseExact($Since, 'yyyy-MM-dd', [cultureinfo]::InvariantCulture)
$utc = $start.ToUniversalTime()
$dateQuery = [uri]::EscapeDataString($utc.ToString('yyyy-MM-ddTHH:mm:ssZ'))
$provider = $env:GIT_REPORT_PROVIDER
if ($provider -notin 'GitLab','GitHub','Bitbucket') { throw 'Задайте GIT_REPORT_PROVIDER: GitLab, GitHub или Bitbucket.' }
[uri]$api = $env:GIT_REPORT_API
if (!$api -or !$api.IsAbsoluteUri -or $api.Scheme -ne 'https' -or $api.UserInfo -or $api.Query -or $api.Fragment) {
    throw 'Задайте GIT_REPORT_API: полный HTTPS-адрес REST API.'
}
$base = $api.AbsoluteUri.TrimEnd('/')
$headers = @{}
if ($Credential) {
    if ($provider -ne 'Bitbucket') { throw 'Вход по логину и паролю поддерживается для Bitbucket.' }
    $pair = '{0}:{1}' -f $Credential.UserName, $Credential.GetNetworkCredential().Password
    $headers.Authorization = 'Basic ' + [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($pair))
    Remove-Variable pair
} elseif ($env:GIT_REPORT_TOKEN) {
    if ($provider -eq 'GitLab') { $headers['PRIVATE-TOKEN'] = $env:GIT_REPORT_TOKEN }
    else { $headers.Authorization = 'Bearer ' + $env:GIT_REPORT_TOKEN }
}
[regex]$pattern = if ($env:GIT_REPORT_PATTERN) { $env:GIT_REPORT_PATTERN } else { '(?<![\w-])[A-Z][A-Z0-9]*-[0-9]+\b|(?<!\w)#[0-9]+\b' }

function Get-Pages([string]$Path) {
    $separator = if ($Path.Contains('?')) { '&' } else { '?' }
    $offset = 0
    $page = 1
    while ($true) {
        $paging = if ($provider -eq 'Bitbucket') { "limit=100&start=$offset" } else { "per_page=100&page=$page" }
        $reply = Invoke-WebRequest -UseBasicParsing -Uri "$base/$Path$separator$paging" -Headers $headers -MaximumRedirection 0 -TimeoutSec 60
        $data = ConvertFrom-Json -InputObject $reply.Content
        if ($provider -eq 'Bitbucket') {
            if ($null -eq $data.isLastPage) { throw 'Некорректный ответ Bitbucket.' }
            $data.values
            if ($data.isLastPage) { break }
            if ($data.nextPageStart -le $offset) { throw 'Некорректная следующая страница Bitbucket.' }
            $offset = $data.nextPageStart
        } else {
            $data
            if ($reply.Headers['Link'] -match 'rel="next"' -or $reply.Headers['X-Next-Page'] -match '\d') { $page++; continue }
            if ($null -eq $data -or @($data).Count -lt 100) { break }
            $page++
        }
    }
}

$Project = $Project.Trim('/')
$key = [uri]::EscapeDataString($Project)
if ($PSBoundParameters.ContainsKey('Repository')) {
    $repos = @(foreach ($selected in ($Repository | ForEach-Object { $_.Trim() } | Sort-Object -Unique)) {
        $segments = $selected.Split('/')
        if ($segments -contains '' -or $segments -contains '.' -or $segments -contains '..' -or
            ($provider -ne 'GitLab' -and $segments.Count -ne 1)) {
            throw "Некорректное имя репозитория: '$selected'."
        }
        $slug = [uri]::EscapeDataString($selected)
        $path = switch ($provider) {
            GitLab { 'projects/' + [uri]::EscapeDataString("$Project/$selected") }
            GitHub { "repos/$key/$slug" }
            Bitbucket { "projects/$key/repos/$slug" }
        }
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri "$base/$path" -Headers $headers -MaximumRedirection 0 -TimeoutSec 60
            ConvertFrom-Json -InputObject $response.Content
        } catch {
            $status = [int]$_.Exception.Response.StatusCode
            if ($status -notin 403,404) { throw }
            Write-Warning "Репозиторий $Project/$selected недоступен (HTTP $status)."
        }
    })
} else {
    $listing = switch ($provider) {
        GitLab { "groups/$key/projects?include_subgroups=true&with_shared=false&order_by=id&sort=asc" }
        GitHub { "orgs/$key/repos?type=all&sort=full_name" }
        Bitbucket { "projects/$key/repos" }
    }
    $repos = @(Get-Pages $listing | Where-Object { $null -ne $_ })
    if (!$repos.Count) { Write-Warning "В проекте $Project нет доступных репозиториев."; return }
}
$report = foreach ($repo in $repos) {
    $empty = $false
    switch ($provider) {
        GitLab {
            $name = $repo.path_with_namespace.Substring($Project.Length + 1)
            $empty = $repo.empty_repo -eq $true
            $history = "projects/$($repo.id)/repository/commits?since=$dateQuery"
        }
        GitHub {
            $name = $repo.name
            $history = "repos/$key/$([uri]::EscapeDataString($name))/commits?since=$dateQuery"
        }
        Bitbucket {
            $name = $repo.slug
            $repoKey = if ($repo.project.key) { [uri]::EscapeDataString($repo.project.key) } else { $key }
            $repoPath = "projects/$repoKey/repos/$([uri]::EscapeDataString($name))"
            $history = "$repoPath/commits"
            if ($repo.defaultBranch -is [string] -and $repo.defaultBranch) {
                $history += '?until=' + [uri]::EscapeDataString($repo.defaultBranch)
            }
        }
    }
    $tasks = [Collections.Generic.SortedSet[string]]::new([StringComparer]::Ordinal)
    if (!$empty) {
        try {
            Get-Pages $history | ForEach-Object {
                $commit = $_
                if ($null -ne $commit) {
                    $message = $commit.message
                    if ($provider -eq 'GitHub') { $message = $commit.commit.message }
                    if ($provider -ne 'Bitbucket' -or [DateTimeOffset]::FromUnixTimeMilliseconds($commit.committerTimestamp).UtcDateTime -ge $utc) {
                        foreach ($match in $pattern.Matches([string]$message)) {
                            if ($match.Length) { [void]$tasks.Add($match.Value) }
                        }
                    }
                }
            }
        } catch {
            $status = [int]$_.Exception.Response.StatusCode
            if ($provider -eq 'Bitbucket' -and $status -in 403,404) {
                $reason = "HTTP $status"
                try {
                    $apiError = $_.ErrorDetails.Message | ConvertFrom-Json -ErrorAction Stop
                    if ($apiError.errors[0].message) { $reason += ' — ' + $apiError.errors[0].message }
                } catch { }
                if ($status -eq 404) {
                    try {
                        $branches = @(Get-Pages "$repoPath/branches" | Select-Object -First 1)
                        if (!$branches.Count) {
                            "${name}: нет веток"
                            continue
                        }
                    } catch { }
                }
                "${name}: история недоступна ($reason)"
                Write-Warning "Запрос истории: $base/$history"
                continue
            }
            if (!($provider -eq 'GitHub' -and [int]$_.Exception.Response.StatusCode -eq 409 -and $_.ErrorDetails.Message -match 'repository is empty')) {
                throw "Ошибка чтения истории $name. $($_.Exception.Message)"
            }
        }
    }
    $result = if ($tasks.Count) { $tasks -join ', ' } else { 'задач нет' }
    "${name}: $result"
}
$report | Sort-Object
