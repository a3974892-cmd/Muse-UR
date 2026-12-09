"""内置家宽运营商列表与机房关键词。

覆盖主流国家家宽运营商，推荐项标注 recommended。美国按运营商覆盖州
优先尝试：regions 列出该运营商主要覆盖的州。
运营商匹配用 isp + org + as 三个字段一起比对。
"""
# 机房关键词：运营商名含这些词即淘汰。
DATACENTER_KEYWORDS = (
    "amazon", "aws", "google cloud", "google llc", "microsoft", "azure",
    "oracle", "digitalocean", "vultr", "linode", "akamai", "ovh",
    "hetzner", "gocodeit", "hosting", "datacenter", "data center",
    "leaseweb", "choopa", "colocrossing", "psychz", "quadranet",
    "alibaba", "tencent cloud", "huawei cloud", "baidu cloud",
    "dedicated", "server", "cloudflare", "fastly", "cdn",
)

# 国家代码 -> 运营商列表。name 为显示名，keywords 为匹配词（小写比对），
# regions 为主要覆盖地区（美国用州名），recommended 为推荐标注。
ISP_LISTS = {
    "US": [
        {"name": "AT&T", "keywords": ["at&t", "att", "at&t internet"], "regions": ["California", "Texas", "Florida", "Georgia", "Illinois", "Michigan", "Ohio", "Indiana", "Wisconsin", "Missouri", "Kansas", "Oklahoma", "Arkansas", "Tennessee", "Kentucky", "Alabama", "Louisiana", "Mississippi", "South Carolina", "North Carolina"], "recommended": True},
        {"name": "Comcast Xfinity", "keywords": ["comcast", "xfinity"], "regions": ["California", "Florida", "Illinois", "Pennsylvania", "Washington", "Colorado", "Minnesota", "Massachusetts", "New Jersey", "Virginia", "Maryland", "Georgia", "Tennessee", "Michigan", "Indiana", "Oregon", "Utah", "New Mexico", "Arizona"], "recommended": True},
        {"name": "Spectrum / Charter", "keywords": ["spectrum", "charter", "time warner cable"], "regions": ["New York", "California", "Texas", "Ohio", "North Carolina", "Wisconsin", "Florida", "Missouri", "Kentucky", "Alabama", "South Carolina", "Georgia", "Virginia", "Maine", "New Hampshire", "Massachusetts"], "recommended": True},
        {"name": "Verizon Fios", "keywords": ["verizon", "fios"], "regions": ["New York", "New Jersey", "Pennsylvania", "Virginia", "Maryland", "Delaware", "Massachusetts", "Rhode Island", "Connecticut", "Washington DC"], "recommended": True},
        {"name": "Cox", "keywords": ["cox communications", "cox"], "regions": ["Virginia", "Arizona", "Nevada", "Oklahoma", "Kansas", "Louisiana", "Georgia", "Florida", "California", "Connecticut", "Rhode Island", "Nebraska", "Iowa", "Idaho"], "recommended": False},
        {"name": "Frontier", "keywords": ["frontier"], "regions": ["California", "Texas", "Florida", "Connecticut", "New York", "Pennsylvania", "Ohio", "Indiana", "Illinois", "Michigan", "Wisconsin", "West Virginia", "North Carolina", "South Carolina"], "recommended": False},
        {"name": "CenturyLink / Lumen", "keywords": ["centurylink", "lumen", "qwest"], "regions": ["Colorado", "Arizona", "Washington", "Oregon", "Minnesota", "Iowa", "Nebraska", "Montana", "Idaho", "Utah", "New Mexico", "Florida", "Nevada", "Wyoming", "North Dakota", "South Dakota"], "recommended": False},
        {"name": "Optimum / Altice", "keywords": ["optimum", "altice", "suddenlink"], "regions": ["New York", "New Jersey", "Connecticut", "Texas", "Oklahoma", "West Virginia", "Pennsylvania", "Ohio", "North Carolina", "Arizona", "California", "Idaho", "Arkansas", "Louisiana", "Missouri", "Kentucky"], "recommended": False},
        {"name": "Mediacom", "keywords": ["mediacom"], "regions": ["Iowa", "Illinois", "Missouri", "Minnesota", "Georgia", "Alabama", "Florida", "Delaware", "Kansas", "Indiana", "Kentucky"], "recommended": False},
        {"name": "T-Mobile Home Internet", "keywords": ["t-mobile"], "regions": [], "recommended": False},
    ],
    "JP": [
        {"name": "NTT", "keywords": ["ntt", "nippon telegraph"], "regions": [], "recommended": True},
        {"name": "au / KDDI", "keywords": ["kddi", "au one net"], "regions": [], "recommended": True},
        {"name": "SoftBank", "keywords": ["softbank", "softbank bb"], "regions": [], "recommended": True},
        {"name": "J:COM", "keywords": ["j:com", "jcom", "jupiter telecommunication"], "regions": [], "recommended": False},
        {"name": "Sony NURO", "keywords": ["nuro", "so-net", "sony network"], "regions": [], "recommended": False},
        {"name": "BIGLOBE", "keywords": ["biglobe"], "regions": [], "recommended": False},
        {"name": "OCN", "keywords": ["ocn", "ntt communications"], "regions": [], "recommended": False},
    ],
    "KR": [
        {"name": "KT", "keywords": ["kt corporation", "korea telecom"], "regions": [], "recommended": True},
        {"name": "SK Broadband", "keywords": ["sk broadband", "sk telecom"], "regions": [], "recommended": True},
        {"name": "LG U+", "keywords": ["lg u+", "lg dacomm"], "regions": [], "recommended": True},
    ],
    "TW": [
        {"name": "中华电信", "keywords": ["chunghwa telecom", "hinet"], "regions": [], "recommended": True},
        {"name": "台湾大哥大", "keywords": ["taiwan mobile"], "regions": [], "recommended": False},
        {"name": "远传电信", "keywords": ["far eastone", "fareastone"], "regions": [], "recommended": False},
        {"name": "亚太电信", "keywords": ["asia pacific telecom", "aptg"], "regions": [], "recommended": False},
    ],
    "GB": [
        {"name": "BT", "keywords": ["british telecommunications", "bt "], "regions": [], "recommended": True},
        {"name": "Virgin Media", "keywords": ["virgin media"], "regions": [], "recommended": True},
        {"name": "Sky", "keywords": ["sky uk", "british sky"], "regions": [], "recommended": False},
        {"name": "TalkTalk", "keywords": ["talktalk"], "regions": [], "recommended": False},
        {"name": "Plusnet", "keywords": ["plusnet"], "regions": [], "recommended": False},
    ],
    "DE": [
        {"name": "Deutsche Telekom", "keywords": ["deutsche telekom", "t-mobile", "telekom deutschland"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone", "kabel deutschland"], "regions": [], "recommended": True},
        {"name": "1&1", "keywords": ["1&1", "1und1"], "regions": [], "recommended": False},
        {"name": "o2 / Telefonica", "keywords": ["telefonica", "o2 germany"], "regions": [], "recommended": False},
    ],
    "FR": [
        {"name": "Orange", "keywords": ["orange", "france telecom"], "regions": [], "recommended": True},
        {"name": "SFR", "keywords": ["sfr"], "regions": [], "recommended": False},
        {"name": "Free", "keywords": ["free sas", "proxad"], "regions": [], "recommended": False},
        {"name": "Bouygues Telecom", "keywords": ["bouygues"], "regions": [], "recommended": False},
    ],
    "CA": [
        {"name": "Rogers", "keywords": ["rogers"], "regions": ["Ontario", "New Brunswick", "Newfoundland"], "recommended": True},
        {"name": "Bell", "keywords": ["bell canada"], "regions": ["Ontario", "Quebec", "Nova Scotia", "New Brunswick", "Manitoba"], "recommended": True},
        {"name": "Telus", "keywords": ["telus"], "regions": ["British Columbia", "Alberta", "Quebec"], "recommended": False},
        {"name": "Shaw", "keywords": ["shaw"], "regions": ["British Columbia", "Alberta", "Manitoba", "Saskatchewan"], "recommended": False},
    ],
    "AU": [
        {"name": "Telstra", "keywords": ["telstra"], "regions": [], "recommended": True},
        {"name": "Optus", "keywords": ["optus"], "regions": [], "recommended": False},
        {"name": "TPG", "keywords": ["tpg"], "regions": [], "recommended": False},
    ],
    "SE": [
        {"name": "Telia", "keywords": ["telia"], "regions": [], "recommended": True},
        {"name": "Tele2 / Com Hem", "keywords": ["tele2", "com hem"], "regions": [], "recommended": True},
        {"name": "Telenor", "keywords": ["telenor"], "regions": [], "recommended": True},
        {"name": "Bahnhof", "keywords": ["bahnhof"], "regions": [], "recommended": False},
        {"name": "Tre", "keywords": ["tre", "hi3g"], "regions": [], "recommended": False},
        {"name": "Bredband2", "keywords": ["bredband2"], "regions": [], "recommended": False},
    ],
    "IT": [
        {"name": "TIM", "keywords": ["tim", "telecom italia"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone"], "regions": [], "recommended": True},
        {"name": "WindTre", "keywords": ["windtre", "wind tre", "wind telecomunicazioni"], "regions": [], "recommended": True},
        {"name": "Fastweb", "keywords": ["fastweb"], "regions": [], "recommended": False},
        {"name": "Iliad", "keywords": ["iliad"], "regions": [], "recommended": False},
    ],
    "NL": [
        {"name": "KPN", "keywords": ["kpn"], "regions": [], "recommended": True},
        {"name": "Ziggo", "keywords": ["ziggo", "liberty global"], "regions": [], "recommended": True},
        {"name": "Odido", "keywords": ["odido", "t-mobile netherlands"], "regions": [], "recommended": False},
        {"name": "Delta Fiber", "keywords": ["delta fiber", "delta"], "regions": [], "recommended": False},
        {"name": "Caiway", "keywords": ["caiway"], "regions": [], "recommended": False},
    ],
    "ES": [
        {"name": "Movistar", "keywords": ["movistar", "telefonica de espana"], "regions": [], "recommended": True},
        {"name": "Orange", "keywords": ["orange espana"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone espana"], "regions": [], "recommended": False},
        {"name": "MasMovil", "keywords": ["masmovil", "mas movil", "grupo masmovil"], "regions": [], "recommended": False},
        {"name": "Yoigo", "keywords": ["yoigo"], "regions": [], "recommended": False},
    ],
    "PL": [
        {"name": "Orange", "keywords": ["orange polska"], "regions": [], "recommended": True},
        {"name": "Play", "keywords": ["play", "p4 sp"], "regions": [], "recommended": True},
        {"name": "Plus / Polkomtel", "keywords": ["plus", "polkomtel"], "regions": [], "recommended": False},
        {"name": "T-Mobile", "keywords": ["t-mobile polska"], "regions": [], "recommended": False},
        {"name": "UPC", "keywords": ["upc polska"], "regions": [], "recommended": False},
        {"name": "Vectra", "keywords": ["vectra"], "regions": [], "recommended": False},
    ],
    "BR": [
        {"name": "Claro", "keywords": ["claro", "net servicos"], "regions": [], "recommended": True},
        {"name": "Vivo", "keywords": ["vivo", "telefonica brasil"], "regions": [], "recommended": True},
        {"name": "Oi", "keywords": ["oi "], "regions": [], "recommended": False},
        {"name": "TIM Brasil", "keywords": ["tim brasil"], "regions": [], "recommended": False},
        {"name": "Algar Telecom", "keywords": ["algar telecom"], "regions": [], "recommended": False},
    ],
    "IN": [
        {"name": "Jio", "keywords": ["reliance jio", "jio"], "regions": [], "recommended": True},
        {"name": "Airtel", "keywords": ["bharti airtel", "airtel"], "regions": [], "recommended": True},
        {"name": "BSNL", "keywords": ["bsnl", "bharat sanchar"], "regions": [], "recommended": False},
        {"name": "ACT Fibernet", "keywords": ["act fibernet", "atria convergence"], "regions": [], "recommended": False},
        {"name": "Hathway", "keywords": ["hathway"], "regions": [], "recommended": False},
    ],
    "ID": [
        {"name": "Telkomsel", "keywords": ["telkomsel"], "regions": [], "recommended": True},
        {"name": "IndiHome / Telkom", "keywords": ["indihome", "telkom indonesia"], "regions": [], "recommended": True},
        {"name": "XL Axiata", "keywords": ["xl axiata", "xl "], "regions": [], "recommended": False},
        {"name": "Indosat", "keywords": ["indosat", "indosat ooredoo"], "regions": [], "recommended": False},
        {"name": "Biznet", "keywords": ["biznet"], "regions": [], "recommended": False},
    ],
    "MX": [
        {"name": "Telmex", "keywords": ["telmex", "telefonos de mexico"], "regions": [], "recommended": True},
        {"name": "Totalplay", "keywords": ["totalplay"], "regions": [], "recommended": True},
        {"name": "Izzi", "keywords": ["izzi"], "regions": [], "recommended": False},
        {"name": "Megacable", "keywords": ["megacable"], "regions": [], "recommended": False},
        {"name": "Axtel", "keywords": ["axtel"], "regions": [], "recommended": False},
    ],
    "TR": [
        {"name": "Turk Telekom", "keywords": ["turk telekom", "turktelekom"], "regions": [], "recommended": True},
        {"name": "Turkcell Superonline", "keywords": ["superonline", "turkcell"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone turkey"], "regions": [], "recommended": False},
        {"name": "Turksat", "keywords": ["turksat", "kablo"], "regions": [], "recommended": False},
    ],
    "UA": [
        {"name": "Kyivstar", "keywords": ["kyivstar"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone ukraine"], "regions": [], "recommended": True},
        {"name": "lifecell", "keywords": ["lifecell"], "regions": [], "recommended": False},
        {"name": "Ukrtelecom", "keywords": ["ukrtelecom"], "regions": [], "recommended": False},
        {"name": "Triolan", "keywords": ["triolan"], "regions": [], "recommended": False},
    ],
    "RO": [
        {"name": "Digi", "keywords": ["digi", "rcs rds"], "regions": [], "recommended": True},
        {"name": "Orange", "keywords": ["orange romania"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone romania"], "regions": [], "recommended": False},
        {"name": "Telekom Romania", "keywords": ["telekom romania"], "regions": [], "recommended": False},
    ],
    "CZ": [
        {"name": "O2", "keywords": ["o2 czech", "telefonica o2"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone czech"], "regions": [], "recommended": True},
        {"name": "T-Mobile", "keywords": ["t-mobile czech"], "regions": [], "recommended": False},
        {"name": "UPC", "keywords": ["upc ceska"], "regions": [], "recommended": False},
    ],
    "AT": [
        {"name": "A1 Telekom Austria", "keywords": ["a1", "telekom austria"], "regions": [], "recommended": True},
        {"name": "Magenta", "keywords": ["magenta", "t-mobile austria"], "regions": [], "recommended": True},
        {"name": "Drei", "keywords": ["drei", "hutchison drei"], "regions": [], "recommended": False},
        {"name": "LIWEST", "keywords": ["liwest"], "regions": [], "recommended": False},
    ],
    "CH": [
        {"name": "Swisscom", "keywords": ["swisscom"], "regions": [], "recommended": True},
        {"name": "Sunrise", "keywords": ["sunrise", "upc switzerland"], "regions": [], "recommended": True},
        {"name": "Salt", "keywords": ["salt"], "regions": [], "recommended": False},
        {"name": "Quickline", "keywords": ["quickline"], "regions": [], "recommended": False},
    ],
    "NO": [
        {"name": "Telenor", "keywords": ["telenor"], "regions": [], "recommended": True},
        {"name": "Telia", "keywords": ["telia"], "regions": [], "recommended": True},
        {"name": "Altibox", "keywords": ["altibox"], "regions": [], "recommended": False},
        {"name": "NextGenTel", "keywords": ["nextgentel"], "regions": [], "recommended": False},
    ],
    "DK": [
        {"name": "TDC", "keywords": ["tdc", "tdc net"], "regions": [], "recommended": True},
        {"name": "YouSee", "keywords": ["yousee"], "regions": [], "recommended": True},
        {"name": "Telenor", "keywords": ["telenor"], "regions": [], "recommended": False},
        {"name": "Telia", "keywords": ["telia"], "regions": [], "recommended": False},
        {"name": "Stofa", "keywords": ["stofa"], "regions": [], "recommended": False},
    ],
    "FI": [
        {"name": "Elisa", "keywords": ["elisa"], "regions": [], "recommended": True},
        {"name": "Telia", "keywords": ["telia"], "regions": [], "recommended": True},
        {"name": "DNA", "keywords": ["dna "], "regions": [], "recommended": False},
        {"name": "Lounea", "keywords": ["lounea"], "regions": [], "recommended": False},
    ],
    "PT": [
        {"name": "MEO", "keywords": ["meo", "altice portugal", "portugal telecom"], "regions": [], "recommended": True},
        {"name": "NOS", "keywords": ["nos "], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone portugal"], "regions": [], "recommended": False},
        {"name": "NOWO", "keywords": ["nowo"], "regions": [], "recommended": False},
    ],
    "GR": [
        {"name": "Cosmote", "keywords": ["cosmote", "ote "], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone greece"], "regions": [], "recommended": True},
        {"name": "Wind Hellas", "keywords": ["wind hellas"], "regions": [], "recommended": False},
        {"name": "Nova", "keywords": ["nova", "forthnet"], "regions": [], "recommended": False},
    ],
    "HU": [
        {"name": "Magyar Telekom", "keywords": ["magyar telekom", "telekom hungary"], "regions": [], "recommended": True},
        {"name": "Vodafone", "keywords": ["vodafone hungary", "upc hungary"], "regions": [], "recommended": True},
        {"name": "Digi", "keywords": ["digi hungary"], "regions": [], "recommended": False},
        {"name": "Yettel", "keywords": ["yettel", "telenor hungary"], "regions": [], "recommended": False},
    ],
}


def get_isp_list(country_code: str) -> list:
    """取某国的内置运营商列表（国家代码大写）。"""
    return ISP_LISTS.get((country_code or "").upper(), [])


def match_isp(isp: str | None, org: str | None, asn_text: str | None,
              selected: list | None) -> bool:
    """运营商匹配：isp + org + as 一起比对。selected 为空或含“不限”即不限。"""
    if not selected:
        return True
    lowered_selected = [s.lower() for s in selected]
    if any(s in ("不限", "any", "all") for s in lowered_selected):
        return True
    haystack = " ".join(x for x in (isp, org, asn_text) if x).lower()
    if not haystack:
        return False
    for sel in lowered_selected:
        if sel and sel in haystack:
            return True
    return False


def contains_datacenter_keyword(text: str | None) -> str | None:
    """运营商名含机房关键词时返回命中的关键词，否则返回 None。"""
    if not text:
        return None
    lowered = text.lower()
    for keyword in DATACENTER_KEYWORDS:
        if keyword in lowered:
            return keyword
    return None


def isp_region_score(isp_name: str | None, region: str | None, country_code: str) -> int:
    """美国按运营商覆盖州优先：提供商所在州在该运营商覆盖区内得 1 分，否则 0 分。"""
    if not isp_name or not region or (country_code or "").upper() != "US":
        return 0
    lowered_isp = isp_name.lower()
    for entry in ISP_LISTS.get("US", []):
        if any(kw in lowered_isp for kw in entry["keywords"]):
            return 1 if region in entry["regions"] else 0
    return 0
