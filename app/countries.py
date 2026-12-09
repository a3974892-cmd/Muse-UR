"""ISO 3166 国家/地区中文名对照表、美国州名、国家排序。

覆盖 /network/provider-locations 返回的所有 location，含香港、台湾等地区。
国家名以通用中文译名为准；地区名用常见中文称呼。
"""

COUNTRY_NAMES = {
    "AF": "阿富汗", "AL": "阿尔巴尼亚", "DZ": "阿尔及利亚", "AD": "安道尔",
    "AO": "安哥拉", "AG": "安提瓜和巴布达", "AR": "阿根廷", "AM": "亚美尼亚",
    "AU": "澳大利亚", "AT": "奥地利", "AZ": "阿塞拜疆", "BS": "巴哈马",
    "BH": "巴林", "BD": "孟加拉国", "BB": "巴巴多斯", "BY": "白俄罗斯",
    "BE": "比利时", "BZ": "伯利兹", "BJ": "贝宁", "BT": "不丹",
    "BO": "玻利维亚", "BA": "波斯尼亚和黑塞哥维那", "BW": "博茨瓦纳",
    "BR": "巴西", "BN": "文莱", "BG": "保加利亚", "BF": "布基纳法索",
    "BI": "布隆迪", "KH": "柬埔寨", "CM": "喀麦隆", "CA": "加拿大",
    "CV": "佛得角", "CF": "中非共和国", "TD": "乍得", "CL": "智利",
    "CN": "中国", "CO": "哥伦比亚", "KM": "科摩罗", "CG": "刚果（布）",
    "CD": "刚果（金）", "CR": "哥斯达黎加", "HR": "克罗地亚", "CU": "古巴",
    "CY": "塞浦路斯", "CZ": "捷克", "DK": "丹麦", "DJ": "吉布提",
    "DM": "多米尼克", "DO": "多米尼加", "EC": "厄瓜多尔", "EG": "埃及",
    "SV": "萨尔瓦多", "GQ": "赤道几内亚", "ER": "厄立特里亚", "EE": "爱沙尼亚",
    "SZ": "斯威士兰", "ET": "埃塞俄比亚", "FJ": "斐济", "FI": "芬兰",
    "FR": "法国", "GA": "加蓬", "GM": "冈比亚", "GE": "格鲁吉亚",
    "DE": "德国", "GH": "加纳", "GR": "希腊", "GD": "格林纳达",
    "GT": "危地马拉", "GN": "几内亚", "GW": "几内亚比绍", "GY": "圭亚那",
    "HT": "海地", "HN": "洪都拉斯", "HU": "匈牙利", "IS": "冰岛",
    "IN": "印度", "ID": "印度尼西亚", "IR": "伊朗", "IQ": "伊拉克",
    "IE": "爱尔兰", "IL": "以色列", "IT": "意大利", "JM": "牙买加",
    "JP": "日本", "JO": "约旦", "KZ": "哈萨克斯坦", "KE": "肯尼亚",
    "KI": "基里巴斯", "KP": "朝鲜", "KR": "韩国", "KW": "科威特",
    "KG": "吉尔吉斯斯坦", "LA": "老挝", "LV": "拉脱维亚", "LB": "黎巴嫩",
    "LS": "莱索托", "LR": "利比里亚", "LY": "利比亚", "LI": "列支敦士登",
    "LT": "立陶宛", "LU": "卢森堡", "MG": "马达加斯加", "MW": "马拉维",
    "MY": "马来西亚", "MV": "马尔代夫", "ML": "马里", "MT": "马耳他",
    "MH": "马绍尔群岛", "MR": "毛里塔尼亚", "MU": "毛里求斯", "MX": "墨西哥",
    "FM": "密克罗尼西亚", "MD": "摩尔多瓦", "MC": "摩纳哥", "MN": "蒙古",
    "ME": "黑山", "MA": "摩洛哥", "MZ": "莫桑比克", "MM": "缅甸",
    "NA": "纳米比亚", "NR": "瑙鲁", "NP": "尼泊尔", "NL": "荷兰",
    "NZ": "新西兰", "NI": "尼加拉瓜", "NE": "尼日尔", "NG": "尼日利亚",
    "MK": "北马其顿", "NO": "挪威", "OM": "阿曼", "PK": "巴基斯坦",
    "PW": "帕劳", "PA": "巴拿马", "PG": "巴布亚新几内亚", "PY": "巴拉圭",
    "PE": "秘鲁", "PH": "菲律宾", "PL": "波兰", "PT": "葡萄牙",
    "QA": "卡塔尔", "RO": "罗马尼亚", "RU": "俄罗斯", "RW": "卢旺达",
    "KN": "圣基茨和尼维斯", "LC": "圣卢西亚", "VC": "圣文森特和格林纳丁斯",
    "WS": "萨摩亚", "SM": "圣马力诺", "ST": "圣多美和普林西比",
    "SA": "沙特阿拉伯", "SN": "塞内加尔", "RS": "塞尔维亚", "SC": "塞舌尔",
    "SL": "塞拉利昂", "SG": "新加坡", "SK": "斯洛伐克", "SI": "斯洛文尼亚",
    "SB": "所罗门群岛", "SO": "索马里", "ZA": "南非", "SS": "南苏丹",
    "ES": "西班牙", "LK": "斯里兰卡", "SD": "苏丹", "SR": "苏里南",
    "SE": "瑞典", "CH": "瑞士", "SY": "叙利亚", "TW": "台湾",
    "TJ": "塔吉克斯坦", "TZ": "坦桑尼亚", "TH": "泰国", "TL": "东帝汶",
    "TG": "多哥", "TO": "汤加", "TT": "特立尼达和多巴哥", "TN": "突尼斯",
    "TR": "土耳其", "TM": "土库曼斯坦", "TV": "图瓦卢", "UG": "乌干达",
    "UA": "乌克兰", "AE": "阿联酋", "GB": "英国", "US": "美国",
    "UY": "乌拉圭", "UZ": "乌兹别克斯坦", "VU": "瓦努阿图", "VA": "梵蒂冈",
    "VE": "委内瑞拉", "VN": "越南", "YE": "也门", "ZM": "赞比亚",
    "ZW": "津巴布韦",
    # 地区
    "HK": "香港", "MO": "澳门", "PR": "波多黎各", "GU": "关岛",
    "AS": "美属萨摩亚", "VI": "美属维尔京群岛", "MP": "北马里亚纳群岛",
    "BM": "百慕大", "KY": "开曼群岛", "GI": "直布罗陀", "FO": "法罗群岛",
    "GL": "格陵兰", "AX": "奥兰群岛", "GG": "根西岛", "JE": "泽西岛",
    "IM": "马恩岛", "RE": "留尼汪", "GP": "瓜德罗普", "MQ": "马提尼克",
    "NC": "新喀里多尼亚", "PF": "法属波利尼西亚", "YT": "马约特",
    "BL": "圣巴泰勒米", "MF": "圣马丁", "PM": "圣皮埃尔和密克隆",
    "WF": "瓦利斯和富图纳", "SH": "圣赫勒拿", "AI": "安圭拉",
    "AW": "阿鲁巴", "BQ": "荷属加勒比", "CW": "库拉索", "SX": "荷属圣马丁",
    "VG": "英属维尔京群岛", "MS": "蒙特塞拉特", "TC": "特克斯和凯科斯群岛",
    "FK": "福克兰群岛", "GS": "南乔治亚和南桑威奇群岛",
    "IO": "英属印度洋领地", "AQ": "南极洲", "BV": "布韦岛",
    "HM": "赫德岛和麦克唐纳群岛", "TF": "法属南部和南极领地",
    "UM": "美国本土外小岛屿", "PS": "巴勒斯坦", "EH": "西撒哈拉",
    "XK": "科索沃",
}

# 国家下拉置顶的常用国家（置顶组内部也按提供商数量排序）。
PINNED_COUNTRIES = ["US", "JP", "KR", "SG", "HK", "TW", "GB", "DE"]
_PINNED_SET = frozenset(PINNED_COUNTRIES)

# 美国州名（region 字段返回的是州英文名，如 California）。
US_STATE_NAMES = {
    "Alabama": "阿拉巴马州", "Alaska": "阿拉斯加州", "Arizona": "亚利桑那州",
    "Arkansas": "阿肯色州", "California": "加利福尼亚州", "Colorado": "科罗拉多州",
    "Connecticut": "康涅狄格州", "Delaware": "特拉华州", "Florida": "佛罗里达州",
    "Georgia": "佐治亚州", "Hawaii": "夏威夷州", "Idaho": "爱达荷州",
    "Illinois": "伊利诺伊州", "Indiana": "印第安纳州", "Iowa": "艾奥瓦州",
    "Kansas": "堪萨斯州", "Kentucky": "肯塔基州", "Louisiana": "路易斯安那州",
    "Maine": "缅因州", "Maryland": "马里兰州", "Massachusetts": "马萨诸塞州",
    "Michigan": "密歇根州", "Minnesota": "明尼苏达州", "Mississippi": "密西西比州",
    "Missouri": "密苏里州", "Montana": "蒙大拿州", "Nebraska": "内布拉斯加州",
    "Nevada": "内华达州", "New Hampshire": "新罕布什尔州", "New Jersey": "新泽西州",
    "New Mexico": "新墨西哥州", "New York": "纽约州", "North Carolina": "北卡罗来纳州",
    "North Dakota": "北达科他州", "Ohio": "俄亥俄州", "Oklahoma": "俄克拉何马州",
    "Oregon": "俄勒冈州", "Pennsylvania": "宾夕法尼亚州", "Rhode Island": "罗德岛州",
    "South Carolina": "南卡罗来纳州", "South Dakota": "南达科他州",
    "Tennessee": "田纳西州", "Texas": "得克萨斯州", "Utah": "犹他州",
    "Vermont": "佛蒙特州", "Virginia": "弗吉尼亚州", "Washington": "华盛顿州",
    "West Virginia": "西弗吉尼亚州", "Wisconsin": "威斯康星州",
    "Wyoming": "怀俄明州", "District of Columbia": "华盛顿哥伦比亚特区",
}


def chinese_name(code: str) -> str:
    """国家/地区代码对应的中文名；没有收录时返回空串。"""
    if not code:
        return ""
    return COUNTRY_NAMES.get(str(code).upper(), "")


def sort_countries(items):
    """国家下拉排序：置顶组在前（组内按提供商数量从多到少），
    其余国家按提供商数量从多到少。items 为含 country_code /
    provider_count 的 dict 列表，不修改原列表。"""
    pinned = [it for it in items
              if (it.get("country_code") or "").upper() in _PINNED_SET]
    rest = [it for it in items
            if (it.get("country_code") or "").upper() not in _PINNED_SET]
    pinned.sort(key=lambda it: -(it.get("provider_count") or 0))
    rest.sort(key=lambda it: -(it.get("provider_count") or 0))
    return pinned + rest


def region_label(country_code: str, region: str) -> str:
    """地区下拉显示名：美国的州显示中文名 + 英文原名（如“加利福尼亚州
    California”），其他国家地区名用接口返回的英文原名。"""
    if not region:
        return ""
    if (country_code or "").upper() == "US":
        zh = US_STATE_NAMES.get(region)
        if zh:
            return f"{zh} {region}"
    return region
