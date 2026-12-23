# ===== スクリプトパラメータ =====
param(
    [int]$InactiveDays = 90,
    [string]$OutputPath,
    [switch]$CheckDns = $true,
    [switch]$CheckSites = $true,
    [switch]$Help
)

# ===== 関数定義 =====
function Invoke-ADStaleInventory {
    [CmdletBinding()]
    param(
        [int]$InactiveDays = 90,
        [string]$OutputPath,
        [switch]$CheckDns = $true,
        [switch]$CheckSites = $true
    )

    # ===== 共通：準備 =====
    $now = Get-Date
    $inactiveThresholdDate = $now.AddDays(-1 * $InactiveDays)

    # 読み取りに失敗した項目。0件と区別し、失敗した情報に依存する判定は出さない。
    $failures = New-Object System.Collections.Generic.List[string]
    function Read-Directory([string]$What, [scriptblock]$Query) {
        $items = New-Object System.Collections.Generic.List[object]
        $complete = $true
        try { & $Query | ForEach-Object { $items.Add($_) } }
        catch {
            $complete = $false
            $failures.Add("${What}: $($_.Exception.Message)")
        }
        [pscustomobject]@{ Complete = $complete; Items = $items.ToArray() }
    }

    try {
        $configNC = (Get-ADRootDSE -ErrorAction Stop).configurationNamingContext
        $forest = Get-ADForest -ErrorAction Stop
    } catch {
        throw "Active Directory に接続できないため中止しました: $($_.Exception.Message)"
    }
    $forestDomains = @($forest.Domains)

    $results = New-Object System.Collections.Generic.List[object]

    # ===== 1. DCメタデータ =====
    # 構成パーティションにはフォレスト全体のDCが載るため、稼働DCも全ドメインから集める。
    $liveDCs = @()
    $liveComplete = $true
    foreach ($domain in $forestDomains) {
        $read = Read-Directory "ドメイン $domain のDC一覧" { Get-ADDomainController -Filter * -Server $domain -ErrorAction Stop }
        if (-not $read.Complete) { $liveComplete = $false }
        $liveDCs += @($read.Items | Where-Object { $_.HostName } | ForEach-Object {
            [pscustomobject]@{ HostName = $_.HostName; Domain = $domain }
        })
    }

    $ntdsRead = Read-Directory 'NTDS Settings の一覧' {
        Get-ADObject -SearchBase $configNC -LDAPFilter '(objectClass=nTDSDSA)' -Properties distinguishedName -ErrorAction Stop
    }

    $dcMeta = @(foreach ($ntds in $ntdsRead.Items) {
        $serverDN = $ntds.DistinguishedName -replace '(?i)^CN=NTDS Settings,', ''
        $serverRead = Read-Directory "サーバー $serverDN" { Get-ADObject -Identity $serverDN -Properties dNSHostName -ErrorAction Stop }
        $serverObj = $serverRead.Items | Select-Object -First 1
        if (-not $serverObj) { continue }
        $comp = $null
        $computerComplete = $true
        $live = $null
        if ($serverObj.dNSHostName) {
            $hostName = [string]$serverObj.dNSHostName
            $live = $liveDCs | Where-Object { $_.HostName -eq $hostName } | Select-Object -First 1
            $suffix = ($hostName -split '\.', 2)[1]
            $searchDomains = if ($live) { @($live.Domain) } elseif ($forestDomains -contains $suffix) { @($suffix) } else { $forestDomains }
            foreach ($domain in $searchDomains) {
                $read = Read-Directory "$hostName のComputerオブジェクト ($domain)" {
                    Get-ADComputer -Filter "dnsHostName -eq '$hostName'" -Server $domain -Properties lastLogonTimestamp -ErrorAction Stop
                }
                if (-not $read.Complete) { $computerComplete = $false }
                if ($read.Items.Count -gt 0) { $comp = $read.Items[0]; break }
            }
        }
        [pscustomobject]@{
            ServerObjectDN        = $serverObj.DistinguishedName
            DNSHostName           = $serverObj.dNSHostName
            IsLive                = [bool]$live
            ComputerDN            = $comp.DistinguishedName
            ComputerRead          = $computerComplete
            ComputerLastLogonTS   = $comp.lastLogonTimestamp
        }
    })

    foreach ($row in $dcMeta) {
        if (-not $row.IsLive) {
            # 読めなかったドメインのDCかもしれないため、残骸とは判定しない。
            if (-not $liveComplete) { continue }
            $lastSeen = $null
            if ($row.ComputerLastLogonTS) { $lastSeen = [DateTime]::FromFileTime([int64]$row.ComputerLastLogonTS) }
            $results.Add([pscustomobject]@{
                Category           = 'DC-Metadata'
                Name               = $row.DNSHostName
                DN                 = $row.ServerObjectDN
                Detail             = 'NTDS/Serverは存在するが稼働DCとして見えない。降格後メタデータ残骸の可能性。'
                LastSeen           = $lastSeen
                Confidence         = 'High'
                RecommendedAction  = 'ntdsutil等でメタデータクリーンアップ検討 (要慎重)'
            })
        } elseif ($row.ComputerRead -and -not $row.ComputerDN) {
            $results.Add([pscustomobject]@{
                Category           = 'DC-Metadata'
                Name               = $row.DNSHostName
                DN                 = $row.ServerObjectDN
                Detail             = 'DCは稼働中だが対応Computerオブジェクトが見つからない。'
                LastSeen           = $null
                Confidence         = 'Medium'
                RecommendedAction  = 'Computerオブジェクトの存在/OUを確認'
            })
        }
    }

    # ===== 2. 使われていないコンピュータ =====
    $computerRead = Read-Directory 'コンピューターの一覧' {
        Get-ADComputer -Filter * -Properties lastLogonTimestamp,whenCreated,Enabled -ErrorAction Stop
    }
    foreach ($c in $computerRead.Items) {
        $llts = $null
        if ($c.lastLogonTimestamp) { $llts = [DateTime]::FromFileTime([int64]$c.lastLogonTimestamp) }
        $isDisabled = ($c.Enabled -eq $false)
        $isStaleByLogon = ($llts -and $llts -lt $inactiveThresholdDate)
        $isStaleByCreateOnly = (-not $llts -and $c.whenCreated -lt $inactiveThresholdDate.AddDays(-$InactiveDays))
        if ($isDisabled -or $isStaleByLogon -or $isStaleByCreateOnly) {
            $detailBits = @()
            if ($isDisabled) { $detailBits += "アカウントが無効(Disabled)" }
            if ($isStaleByLogon) { $detailBits += "最終ログオンが $InactiveDays 日より古い ($llts)" }
            if ($isStaleByCreateOnly) { $detailBits += "作成から長期未使用 (lastLogonTimestampなし)" }
            $confidence = if ($isDisabled) { 'High' } elseif ($isStaleByLogon) { 'Medium' } else { 'Low' }
            $results.Add([pscustomobject]@{
                Category='Stale-Computer'; Name=$c.Name; DN=$c.DistinguishedName;
                Detail = ($detailBits -join '; '); LastSeen=$llts; Confidence=$confidence;
                RecommendedAction='担当部署に確認後、無効化/削除やOU隔離を検討'
            })
        }
    }

    # ===== 3. 使われていないユーザー =====
    $userRead = Read-Directory 'ユーザーの一覧' {
        Get-ADUser -Filter * -Properties lastLogonTimestamp,Enabled,whenCreated,PasswordNeverExpires -ErrorAction Stop
    }
    foreach ($u in $userRead.Items) {
        # 組み込みアカウント (Administrator, Guest, krbtgt など) は無効や未使用が正常で、削除してはいけない。
        if ("$($u.SID)" -match '-50[0-4]$' -or $u.SamAccountName -match '^krbtgt(_\d+)?$') { continue }
        $ullts = $null
        if ($u.lastLogonTimestamp) { $ullts = [DateTime]::FromFileTime([int64]$u.lastLogonTimestamp) }
        $isDisabledUser = ($u.Enabled -eq $false)
        $isInactiveUser = ($ullts -and $ullts -lt $inactiveThresholdDate)
        $isOldNoLogon   = (-not $ullts -and $u.whenCreated -lt $inactiveThresholdDate.AddDays(-$InactiveDays))
        if ($isDisabledUser -or $isInactiveUser -or $isOldNoLogon) {
            $detailBits = @()
            if ($isDisabledUser) { $detailBits += "アカウントが無効(Disabled)" }
            if ($isInactiveUser) { $detailBits += "最終ログオンが $InactiveDays 日より古い ($ullts)" }
            if ($isOldNoLogon)   { $detailBits += "作成後ほぼ未使用(lastLogonTimestampなし)" }
            if ($u.PasswordNeverExpires) { $detailBits += "PasswordNeverExpires=True(サービス/共有アカウントの可能性)" }
            $confidence = if ($isDisabledUser) { 'High' } elseif ($isInactiveUser) { 'Medium' } else { 'Low' }
            $results.Add([pscustomobject]@{
                Category='Stale-User'; Name=$u.SamAccountName; DN=$u.DistinguishedName;
                Detail = ($detailBits -join '; '); LastSeen=$ullts; Confidence=$confidence;
                RecommendedAction='人事・主管部署と突合。無効化済みなら削除候補/アーカイブOUへ'
            })
        }
    }

    # ===== 4. (任意) 降格DC名のDNS残骸 =====
    if ($CheckDns) {
        # 稼働DCをDNSサーバーとして使う。ゾーンと同じドメインのDCを優先する。
        function Select-DnsServer([string]$Zone) {
            $match = $liveDCs | Where-Object { $_.Domain -eq $Zone } | Select-Object -First 1
            if (-not $match) { $match = $liveDCs | Select-Object -First 1 }
            $match.HostName
        }

        $suspectDCs = @($results | Where-Object { $_.Category -eq 'DC-Metadata' -and $_.Confidence -eq 'High' -and $_.Name })
        if ($liveDCs.Count -eq 0) {
            Write-Warning "稼働DCが見つからないため、DNSチェックをスキップします"
            $failures.Add('DNSレコード: 稼働DCが見つからないため未確認')
        } elseif ($suspectDCs.Count -gt 0 -and -not (Get-Command Get-DnsServerResourceRecord -ErrorAction SilentlyContinue)) {
            $failures.Add('DNSレコード: DnsServer モジュールが無いため未確認')
        } elseif ($suspectDCs.Count -gt 0) {
            $forestRoot = $forest.RootDomain
            $msdcsServer = Select-DnsServer $forestRoot
            $msdcsRead = Read-Directory "DNSゾーン _msdcs.$forestRoot ($msdcsServer)" {
                Get-DnsServerResourceRecord -ComputerName $msdcsServer -ZoneName "_msdcs.$forestRoot" -ErrorAction Stop
            }
            foreach ($dc in $suspectDCs) {
                $hostFqdn = $dc.Name
                $hostName, $zoneName = $hostFqdn -split '\.', 2
                $dnsServer = $msdcsServer
                # RecordData は CIM オブジェクトなので、種類ごとの名前の列を比べる。
                $dnsRecords = @($msdcsRead.Items | Where-Object {
                    $data = $_.RecordData
                    @($data.HostNameAlias, $data.DomainName, $data.NameServer | Where-Object { $_ } |
                        ForEach-Object { ([string]$_).TrimEnd('.') }) -contains $hostFqdn
                })
                if ($zoneName) {
                    $hostServer = Select-DnsServer $zoneName
                    $hostRead = Read-Directory "DNSレコード $hostFqdn ($hostServer)" {
                        try { Get-DnsServerResourceRecord -ComputerName $hostServer -ZoneName $zoneName -Name $hostName -ErrorAction Stop }
                        catch {
                            # 9714 = レコードが存在しない。それ以外は確認できていない。
                            if ($_.FullyQualifiedErrorId -notmatch '^WIN32 9714\b') { throw }
                        }
                    }
                    if ($hostRead.Items.Count -gt 0) { $dnsServer = $hostServer; $dnsRecords += $hostRead.Items }
                }

                if ($dnsRecords.Count -gt 0) {
                    $results.Add([pscustomobject]@{
                        Category='Stale-DC-DNS'; Name=$hostFqdn; DN="DNS:$dnsServer";
                        Detail="降格済み疑いのDC [$hostFqdn] のレコードがDNSに残っている可能性";
                        LastSeen=$null; Confidence='High';
                        RecommendedAction='DNSのA/SRV/CNAMEを手動で確認・掃除'
                    })
                }
            }
        }
    }

    # ===== 5. ★ サイト/サブネット/サイトリンクの健全性チェック =====
    if ($CheckSites) {

        # 5-0. 収集
        $sitesBase = "CN=Sites,$configNC"
        $siteRead = Read-Directory 'サイトの一覧' {
            Get-ADObject -SearchBase $sitesBase -LDAPFilter '(objectClass=site)' -Properties distinguishedName,name -ErrorAction Stop
        }
        $allSites = @($siteRead.Items)

        $siteMap = @{}
        foreach ($s in $allSites) { $siteMap[$s.DistinguishedName] = $s }

        $subnetRead = Read-Directory 'サブネットの一覧' {
            Get-ADObject -SearchBase "CN=Subnets,$sitesBase" -LDAPFilter '(objectClass=subnet)' -Properties name,siteObject,distinguishedName -ErrorAction Stop
        }
        $allSubnets = @($subnetRead.Items)

        $siteLinks = @()
        $linksComplete = $true
        foreach ($t in @("IP","SMTP")) {
            $linkRead = Read-Directory "サイトリンクの一覧 ($t)" {
                Get-ADObject -SearchBase "CN=$t,CN=Inter-Site Transports,$sitesBase" -LDAPFilter '(objectClass=siteLink)' -Properties siteList,name,distinguishedName -ErrorAction Stop
            }
            if (-not $linkRead.Complete) { $linksComplete = $false }
            $siteLinks += $linkRead.Items
        }

        # 5-1. 各サイトのサーバー数・サブネット数・リンク参照数
        $siteReferencedSet = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        foreach ($lnk in $siteLinks) {
            if ($lnk.siteList) { foreach ($dn in @($lnk.siteList)) { [void]$siteReferencedSet.Add($dn) } }
        }

        foreach ($site in $allSites) {
            $serverRead = Read-Directory "サイト $($site.Name) のサーバー" {
                Get-ADObject -SearchBase ("CN=Servers," + $site.DistinguishedName) -LDAPFilter '(objectClass=server)' -ErrorAction Stop
            }
            if (-not $serverRead.Complete) { continue }
            $serverCount = $serverRead.Items.Count

            $subnetCount = @($allSubnets | Where-Object { $_.siteObject -eq $site.DistinguishedName }).Count
            $linkCount = if ($siteReferencedSet.Contains($site.DistinguishedName)) { 1 } else { 0 }

            # パターン判定
            if ($subnetRead.Complete -and $linksComplete -and $serverCount -eq 0 -and $subnetCount -eq 0 -and $linkCount -eq 0) {
                $results.Add([pscustomobject]@{
                    Category='AD-Site'; Name=$site.Name; DN=$site.DistinguishedName;
                    Detail='サーバー/サブネット/サイトリンクいずれからも参照されない空サイト';
                    LastSeen=$null; Confidence='High';
                    RecommendedAction='依存を再確認のうえサイト削除候補'
                })
            }
            elseif ($serverCount -eq 0 -and $subnetCount -gt 0) {
                $results.Add([pscustomobject]@{
                    Category='AD-Site'; Name=$site.Name; DN=$site.DistinguishedName;
                    Detail="サブネットは割当済みだがサーバー無し（支店サイトでDCなし運用なら正常の可能性）";
                    LastSeen=$null; Confidence='Medium';
                    RecommendedAction='意図通りなら維持、不要ならサブネット統合/サイト削除を検討'
                })
            }
            elseif ($subnetRead.Complete -and $serverCount -gt 0 -and $subnetCount -eq 0) {
                $results.Add([pscustomobject]@{
                    Category='AD-Site'; Name=$site.Name; DN=$site.DistinguishedName;
                    Detail="サーバー有りだがサブネット未割当（クライアントのサイト判定が不安定）";
                    LastSeen=$null; Confidence='Medium';
                    RecommendedAction='該当拠点のサブネットを作成しサイトに割当'
                })
            }

            if ($linksComplete -and $serverCount -gt 0 -and $linkCount -eq 0 -and $allSites.Count -gt 1) {
                $results.Add([pscustomobject]@{
                    Category='AD-Site'; Name=$site.Name; DN=$site.DistinguishedName;
                    Detail="複数サイト構成なのにサイトリンクに未参加（レプリケーション経路が無い可能性）";
                    LastSeen=$null; Confidence='High';
                    RecommendedAction='siteLinkへ当該サイトを追加（既存リンクに追加 or 新規作成）'
                })
            }
        }

        # 5-2. サブネットの不整合・重複/オーバーラップ
        function ConvertFrom-Cidr([string]$cidr) {
            if ($cidr -notmatch '^(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})/(\d{1,2})$') { return $null }
            $octets = @([long]$Matches[1], [long]$Matches[2], [long]$Matches[3], [long]$Matches[4])
            $prefix = [int]$Matches[5]
            if ($prefix -gt 32 -or @($octets | Where-Object { $_ -gt 255 }).Count -gt 0) { return $null }
            # 符号付き32ビットでは 128.0.0.0 以上が負になるため、64ビットで計算する。
            $address = (($octets[0] * 256 + $octets[1]) * 256 + $octets[2]) * 256 + $octets[3]
            $size = [long][math]::Pow(2, 32 - $prefix)
            $lower = $address - ($address % $size)
            [pscustomobject]@{ CIDR=$cidr; Prefix=$prefix; Lower=$lower; Upper=$lower + $size - 1 }
        }

        # サブネット整合性
        foreach ($sn in $allSubnets) {
            $snSite = $sn.siteObject
            if (-not $snSite) {
                $results.Add([pscustomobject]@{
                    Category='AD-Subnet'; Name=$sn.Name; DN=$sn.DistinguishedName;
                    Detail='どのサイトにも割り当てられていないサブネット';
                    LastSeen=$null; Confidence='High';
                    RecommendedAction='適切なサイトに割当 or 不要なら削除'
                })
                continue
            }
            if ($siteRead.Complete -and -not $siteMap.ContainsKey($snSite)) {
                $results.Add([pscustomobject]@{
                    Category='AD-Subnet'; Name=$sn.Name; DN=$sn.DistinguishedName;
                    Detail='存在しないサイトを参照しているサブネット';
                    LastSeen=$null; Confidence='High';
                    RecommendedAction='正しいサイトへ割当し直す or サブネット削除'
                })
            }
        }

        # 重複/オーバーラップ検出（IPv4のみ）
        $rangeItems = @()
        foreach ($sn in $allSubnets) {
            $cidr = $sn.Name
            $r = ConvertFrom-Cidr $cidr
            if ($null -ne $r) {
                $rangeItems += [pscustomobject]@{
                    SubnetDN=$sn.DistinguishedName; SiteDN=$sn.siteObject; CIDR=$r.CIDR;
                    Lower=$r.Lower; Upper=$r.Upper; Prefix=$r.Prefix
                }
            } else {
                # フォーマット不正/IPv6などは軽めに注意
                $results.Add([pscustomobject]@{
                    Category='AD-Subnet'; Name=$sn.Name; DN=$sn.DistinguishedName;
                    Detail='CIDR表記の解析に失敗（IPv6または表記ゆれの可能性）';
                    LastSeen=$null; Confidence='Low';
                    RecommendedAction='表記の統一 or IPv6は別途レビュー'
                })
            }
        }

        # O(n^2)簡易チェック（数百個規模なら許容）
        for ($i=0; $i -lt $rangeItems.Count; $i++) {
            for ($j=$i+1; $j -lt $rangeItems.Count; $j++) {
                $a = $rangeItems[$i]; $b = $rangeItems[$j]
                # 完全重複
                if ($a.CIDR -eq $b.CIDR) {
                    $results.Add([pscustomobject]@{
                        Category='AD-Subnet';
                        Name="$($a.CIDR) (duplicate)";
                        DN="$($a.SubnetDN) | $($b.SubnetDN)";
                        Detail='同一CIDRのサブネットが複数存在';
                        LastSeen=$null; Confidence='High';
                        RecommendedAction='どちらか片方を削除（割当サイトを確認のうえ統合）'
                    })
                    continue
                }
                # オーバーラップ（範囲が交差）
                $overlap = -not( ($a.Upper -lt $b.Lower) -or ($b.Upper -lt $a.Lower) )
                if ($overlap) {
                    $results.Add([pscustomobject]@{
                        Category='AD-Subnet';
                        Name="$($a.CIDR) ↔ $($b.CIDR)";
                        DN="$($a.SubnetDN) | $($b.SubnetDN)";
                        Detail='一方のサブネットがもう一方を含む（広い範囲を既定、狭い範囲を例外とする構成なら正常）';
                        LastSeen=$null; Confidence='Low';
                        RecommendedAction='意図した構成か、割当サイトを確認'
                    })
                }
            }
        }

        # 5-3. サイトリンクの健全性
        foreach ($lnk in $siteLinks) {
            $sitesInLink = @()
            if ($lnk.siteList) { $sitesInLink = @($lnk.siteList) }
            $count = $sitesInLink.Count
            # サイトが1つだけのフォレストでは、既定のリンクに1サイトしか無いのが正常。
            if ($count -lt 2 -and -not ($siteRead.Complete -and $allSites.Count -le 1)) {
                $results.Add([pscustomobject]@{
                    Category='AD-SiteLink'; Name=$lnk.Name; DN=$lnk.DistinguishedName;
                    Detail='リンクに含まれるサイトが2つ未満（レプリケーション経路として無効）';
                    LastSeen=$null; Confidence='High';
                    RecommendedAction='対象サイトを2つ以上設定 or 不要ならリンク削除'
                })
            }
            foreach ($sdn in $sitesInLink) {
                if ($siteRead.Complete -and -not $siteMap.ContainsKey($sdn)) {
                    $results.Add([pscustomobject]@{
                        Category='AD-SiteLink'; Name=$lnk.Name; DN=$lnk.DistinguishedName;
                        Detail="存在しないサイト [$sdn] を参照しているサイトリンク";
                        LastSeen=$null; Confidence='High';
                        RecommendedAction='siteList から不正参照を除去'
                    })
                }
            }
        }
    }

    # ===== 出力整形・保存 =====
    $order = @{ 'High' = 0; 'Medium' = 1; 'Low' = 2 }
    $final = $results | Sort-Object {
        if ($order.ContainsKey($_.Confidence)) { $order[$_.Confidence] } else { 9 }
    }, Category, Name

    if ($OutputPath) {
        if (-not (Test-Path $OutputPath)) { New-Item -ItemType Directory -Path $OutputPath | Out-Null }
        $timestamp = $now.ToString('yyyyMMdd-HHmmss')
        # 名前が "=1+1" のような文字列だと、Excelで開いたときに数式として実行されるため ' を付ける。
        $rows = @($final | ForEach-Object {
            $copy = $_ | Select-Object *
            foreach ($property in $copy.PSObject.Properties) {
                if ($property.Value -is [string] -and $property.Value -match '^\s*[=+\-@]') { $property.Value = "'" + $property.Value }
            }
            $copy
        })
        $rows | Export-Csv (Join-Path $OutputPath "AD-StaleInventory-$timestamp.csv") -NoTypeInformation -Encoding UTF8

        $byCats = @('DC-Metadata','Stale-Computer','Stale-User','Stale-DC-DNS','AD-Site','AD-Subnet','AD-SiteLink')
        foreach ($cat in $byCats) {
            $rows | Where-Object { $_.Category -eq $cat } |
                Export-Csv (Join-Path $OutputPath "AD-StaleInventory-$cat-$timestamp.csv") -NoTypeInformation -Encoding UTF8
        }
        if ($failures.Count -gt 0) {
            $failures | Set-Content (Join-Path $OutputPath "AD-StaleInventory-$timestamp-INCOMPLETE.txt") -Encoding UTF8
        }
        Write-Host "[INFO] CSVを書き出しました: $OutputPath" -ForegroundColor Green
    }

    foreach ($failure in $failures) { Write-Warning "読み取れませんでした: $failure" }
    $script:ReadFailureCount = $failures.Count

    return $final
}

# ===== メインスクリプト実行部 =====
if ($Help) {
    Write-Host @"
===== Invoke-ADStaleInventory.ps1 =====
Active Directoryの未使用リソース・構成の健全性をチェックします。

パラメータ:
  -InactiveDays <int>     : 非アクティブと判定する日数 (既定: 90)
  -OutputPath <string>    : CSV出力先ディレクトリ (指定すると自動保存)
  -CheckDns               : 降格DC残骸のDNSレコードチェック (既定: 有効、自動的にDCから選択)
  -CheckSites             : サイト/サブネット/サイトリンクの健全性チェック (既定: 有効)
  -Help                   : このヘルプを表示

実行例:
  .\Invoke-ADStaleInventory.ps1 -OutputPath "C:\Temp\AD-StaleReport"
  .\Invoke-ADStaleInventory.ps1 -InactiveDays 180 -OutputPath "C:\Reports"
  .\Invoke-ADStaleInventory.ps1 -CheckDns:`$false -OutputPath "C:\Temp\AD-StaleReport"

"@ -ForegroundColor Cyan
    exit 0
}

# 関数を呼び出し
Write-Host "[INFO] Active Directory健全性チェックを開始します..." -ForegroundColor Cyan
Write-Host "[INFO] InactiveDays: $InactiveDays, CheckDns: $CheckDns, CheckSites: $CheckSites" -ForegroundColor Gray

$params = @{
    InactiveDays = $InactiveDays
    CheckDns = $CheckDns
    CheckSites = $CheckSites
}

if ($OutputPath) { $params['OutputPath'] = $OutputPath }

$result = @(Invoke-ADStaleInventory @params)

# コンソールに結果サマリーを表示
Write-Host "`n===== 検出結果サマリー =====" -ForegroundColor Yellow
$groupByCategory = $result | Group-Object Category
foreach ($g in $groupByCategory) {
    Write-Host "  $($g.Name): $($g.Count) 件" -ForegroundColor White
}

$groupByConfidence = $result | Group-Object Confidence
Write-Host "`n===== 重要度別 =====" -ForegroundColor Yellow
foreach ($g in ($groupByConfidence | Sort-Object Name)) {
    $color = switch($g.Name) {
        'High' { 'Red' }
        'Medium' { 'Yellow' }
        'Low' { 'Gray' }
        default { 'White' }
    }
    Write-Host "  $($g.Name): $($g.Count) 件" -ForegroundColor $color
}

if ($script:ReadFailureCount -gt 0) {
    Write-Host "`n[未完了] $($result.Count) 件の問題候補を検出しましたが、読み取れなかった項目が $($script:ReadFailureCount) 件あります。" -ForegroundColor Red
} else {
    Write-Host "`n[完了] 全 $($result.Count) 件の問題候補を検出しました。" -ForegroundColor Green
}
if ($OutputPath) {
    Write-Host "[INFO] 詳細はCSVファイルをご確認ください: $OutputPath" -ForegroundColor Cyan
} else {
    Write-Host "[INFO] -OutputPath を指定するとCSV出力されます。" -ForegroundColor Gray
}

# 結果をオブジェクトとして返す（必要に応じてパイプライン処理可能）
$result
if ($script:ReadFailureCount -gt 0) {
    Write-Error "棚卸しは未完了です。読み取れなかった項目が $($script:ReadFailureCount) 件あります。0件の分類を「問題なし」と読まないでください。"
}
