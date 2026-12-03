#!/usr/bin/env python3
"""聚合规则生成 Proxy+ / Direct / Reject / Game / Streaming / TikTok 六个 Surge 规则集.

上游（2026-12-03 重构，绕开 MagicRule 直拉公开上游；旧版存 build.py.magicrule.bak）:
- Proxy / Direct / Game: blackmatrix7/ios_rule_script 的 Surge 列表直拉
  （MagicRule 的同名集合本就源于 blackmatrix7，此为回到一手源）
- Proxy 池另并入 Loyalsoldier/surge-rules（release 分支 ruleset/proxy.txt）作
  GFW 覆盖补充；其 direct.txt 约 10 万条、与 GEOIP,CN 覆盖重复且并入会突破
  单文件 2MB 上限，不并入；reject.txt 不用（Reject 按用户拍板保留 blackmatrix7）
- Streaming: 底本 ConnersHua/RuleGo 的 !CN 集（不变），逐服务域名补充改拉
  blackmatrix7 同名服务列表，YouTube 用 blackmatrix7 原文全量并入；
  TikTok 单拆独立集（blackmatrix7 原文全量，Streaming 内含 tiktok 字样的
  规则一并剔除；其服务仍在 PROXY_EXCLUDE_SERVICES 中排除，避免回流 Proxy+）
- Twitter: 2026-11-08 用户拍板并入 Proxy+；原 MagicRule + blackmatrix7 双源
  改为 blackmatrix7 单源（MagicRule 的 Twitter 集本就源于 blackmatrix7）
- Reject: blackmatrix7/ios_rule_script 的 AdvertisingLite_All（不变）

与 MagicRule 版无法等价复刻的差异（详见 REBUILD_REPORT.md）:
- MagicRule 的 GlobalAI / GlobalGame 是其自有聚合，blackmatrix7 无同名集：
  GlobalAI 以 proxy_services.txt 的 AI 服务（OpenAI/Claude/Gemini/Copilot 等）
  近似；GlobalGame 以游戏平台服务集（Steam/Epic/PlayStation 等）近似
- MagicRule 的 China 集域名量大于 blackmatrix7 China.list，直拉后 Direct 总量下降

用法: python3 build.py
输出: ../rules/{Proxy+,Direct,Reject,Game,Streaming,TikTok}.list
环境变量: SKIP_LOYALSOLDIER=1 时不并入 Loyalsoldier proxy.txt（对比试跑用）
"""
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Surge / Shadowrocket / Loon 通用的可移植规则类型
PORTABLE_TYPES = {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR", "IP-CIDR6", "IP-ASN"}

# ---------- blackmatrix7（主源） ----------
BM_BASE = "https://cdn.jsdelivr.net/gh/blackmatrix7/ios_rule_script@master/rule/Surge"
BM_UPSTREAM = "blackmatrix7/ios_rule_script"
BM_UPSTREAM_LABEL = "https://github.com/blackmatrix7/ios_rule_script"

# 服务名与 blackmatrix7 目录名的大小写修正（目录名大小写敏感）
BM_NAME_FIX = {"Suning": "SuNing"}

# 已从 Proxy 聚合排除的服务：其规则改走专用 RULE-SET，不再混进通用代理集
PROXY_EXCLUDE_SERVICES = ["OpenAI", "Anthropic", "YouTube", "TikTok"]

# MagicRule GlobalGame 的近似：游戏平台服务（blackmatrix7 逐个服务列表）
GAME_PLATFORM_SERVICES = [
    "Steam", "Epic", "PlayStation", "Xbox", "Nintendo", "Blizzard", "EA",
    "Origin", "Gog", "Riot", "Ubisoft", "Battle", "Garena", "HoYoverse",
    "Supercell", "Rockstar", "2KGames",
]

# ---------- Loyalsoldier（Proxy 池补充） ----------
LS_PROXY_URL = "https://raw.githubusercontent.com/Loyalsoldier/surge-rules/release/ruleset/proxy.txt"
LS_UPSTREAM_LABEL = "https://github.com/Loyalsoldier/surge-rules"

# ---------- Streaming（ConnersHua 底本 + blackmatrix7 补充） ----------
CONNERS_STREAMING_URL = "https://raw.githubusercontent.com/ConnersHua/RuleGo/master/Surge/Ruleset/Extra/Streaming/!CN.list"
STREAMING_UPSTREAM_LABEL = "ConnersHua/RuleGo !CN (base) + blackmatrix7 services + YouTube"
# 逐服务补充只收域名级规则；GlobalMedia 大杂烩不收（混有 AI 等无关域名）
STREAMING_SERVICES = [
    "AbemaTV", "AmazonPrimeVideo", "PrimeVideo", "AppleTV", "Bahamut", "BBC", "DAZN",
    "Deezer", "DiscoveryPlus", "Disney", "DMM", "EncoreTVB", "HamiVideo", "HBO", "HBOHK",
    "HBOUSA", "Hulu", "HuluJP", "HuluUSA", "ITV", "JOOX", "KKBOX", "KKTV", "LiTV",
    "LineTV", "My5", "NaverTV", "Netflix", "Niconico", "PBS", "Pandora", "SoundCloud",
    "Spotify", "TIDAL", "TVer", "Twitch", "Viu", "ViuTV", "WeTV", "YouTubeMusic",
    "iQIYIIntl", "myTVSUPER",
]
STREAMING_DOMAIN_TYPES = {"DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD"}

# 单文件体积硬上限（推送已改走 push_files，不再受旧的 128KB 参数限制；
# 此上限仅作失控保险，超限即报错停手）
MAX_FILE_BYTES = 2_000_000


def fetch(url: str) -> str:
    last_err = None
    for _ in range(2):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "surge-rules-builder"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "ignore")
        except Exception as e:  # noqa: BLE001
            last_err = e
    raise RuntimeError(f"下载失败 {url}: {last_err}")


def bm_fetch(url: str) -> str:
    """blackmatrix7 专用: jsdelivr 失败时回退 raw.githubusercontent."""
    try:
        return fetch(url)
    except RuntimeError:
        raw = url.replace(
            "https://cdn.jsdelivr.net/gh/blackmatrix7/ios_rule_script@master",
            "https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master")
        return fetch(raw)


# ---------- blackmatrix7 服务解析 ----------
_bm_cache: dict[str, str] = {}


def bm_collection_text(name: str) -> str:
    """同名大集合文本（Global / GlobalMedia / China / ChinaMedia / Direct /
    Microsoft / LinkedIn / Game 等目录），带缓存.

    注意 blackmatrix7 的大集合 plain .list 只是子集（文件头计数是 _All 的
    数），全量在 <name>_All.list——与 AdvertisingLite 同一规律。故先试
    _All，不存在再退 plain（ChinaMedia / Direct / Microsoft 等无 _All 版）.
    """
    if name not in _bm_cache:
        try:
            _bm_cache[name] = bm_fetch(f"{BM_BASE}/{name}/{name}_All.list")
        except RuntimeError:
            _bm_cache[name] = bm_fetch(f"{BM_BASE}/{name}/{name}.list")
    return _bm_cache[name]


def bm_service_text(service: str):
    """服务名 -> blackmatrix7 列表文本; 不存在返回 None.

    先试 <Service>/<Service>_All.list（大集合的全量版），再试 plain
    <Service>.list; 都 404 时用 GitHub contents API 在目录里找主 .list
    （优先 _All、排除 _Resolve 变体），沿用 v1 的解析法.
    """
    name = BM_NAME_FIX.get(service, service)
    if name in _bm_cache:
        return _bm_cache[name]
    for fname in (f"{name}_All.list", f"{name}.list"):
        try:
            text = bm_fetch(f"{BM_BASE}/{name}/{fname}")
            _bm_cache[name] = text
            return text
        except RuntimeError:
            continue
    try:
        api = f"https://api.github.com/repos/{BM_UPSTREAM}/contents/rule/Surge/{name}"
        req = urllib.request.Request(api, headers={"User-Agent": "surge-rules-builder"})
        with urllib.request.urlopen(req, timeout=30) as r:
            items = json.load(r)
        names = [x["name"] for x in items
                 if x["type"] == "file" and x["name"].endswith(".list")
                 and "Resolve" not in x["name"]]
        cands = [n for n in names if n == f"{name}_All.list"] or \
                [n for n in names if "All" not in n] or names
        if cands:
            text = bm_fetch(f"{BM_BASE}/{name}/{cands[0]}")
            _bm_cache[name] = text
            return text
    except Exception as e:  # noqa: BLE001
        print(f"  [跳过] {service}: {e}", file=sys.stderr)
    return None


def bm_service_rules(service: str):
    """服务名 -> 解析后的规则列表; 不存在返回 None."""
    text = bm_service_text(service)
    return None if text is None else parse(text)


# ---------- 通用解析/合并（沿用旧版） ----------
def parse(text: str):
    rules = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Z0-9-]+),(.+)$", line)
        if not m:
            continue
        typ, val = m.group(1), m.group(2).strip()
        if typ not in PORTABLE_TYPES:
            continue  # 丢弃 USER-AGENT / PROCESS-NAME 等不可移植类型
        if typ in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD"):
            val = val.lower()
        rules.append((typ, val))
    return rules


# parse() 会丢弃、但 Surge 在 RULE-SET 里同样支持的类型（Streaming 的来源原文里有）
EXTRA_KEEP_TYPES = {"GEOIP", "USER-AGENT"}


def parse_with_extras(text: str):
    """parse() + 保留 GEOIP / USER-AGENT 行（值保持原样，不做小写处理）。"""
    rules = parse(text)
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "," not in line:
            continue
        typ, val = line.split(",", 1)
        if typ.strip() in EXTRA_KEEP_TYPES:
            rules.append((typ.strip(), val.strip()))
    return rules


def merge_suffix(rules):
    """去重 + DOMAIN-SUFFIX 合并子域名/域名冗余."""
    suffixes = {v for t, v in rules if t == "DOMAIN-SUFFIX"}
    out = []
    seen = set()
    for typ, val in rules:
        if (typ, val) in seen:
            continue
        if typ in ("DOMAIN", "DOMAIN-SUFFIX"):
            parts = val.split(".")
            covered = any(".".join(parts[i:]) in suffixes and ".".join(parts[i:]) != val
                          for i in range(1, len(parts)))
            if covered:
                continue
            if typ == "DOMAIN" and val in suffixes:
                continue
        seen.add((typ, val))
        out.append((typ, val))
    order = {"DOMAIN": 0, "DOMAIN-SUFFIX": 1, "DOMAIN-KEYWORD": 2, "IP-CIDR": 3, "IP-CIDR6": 4, "IP-ASN": 5}
    out.sort(key=lambda x: (order.get(x[0], 9), x[1]))
    return out


def load_custom(path: str):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return parse(f.read())


def write_set(name: str, rules, upstream_label: str, nparts: int = 1, chunk_names=None, max_bytes=None):
    """合并去重后写出规则集; 2026-11-05 起 Proxy 合并为单文件 Proxy+, 其余单文件."""
    merged = merge_suffix(rules)
    counts = {}
    for t, _ in merged:
        counts[t] = counts.get(t, 0) + 1
    header = [
        f"# NAME: {name}",
        "# REPO: https://github.com/kkyy327/surge-rules",
        f"# UPSTREAM: {upstream_label}",
        f"# UPDATED: {__import__('datetime').datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    for t in ("DOMAIN", "DOMAIN-SUFFIX", "DOMAIN-KEYWORD", "IP-CIDR", "IP-CIDR6"):
        if counts.get(t):
            header.append(f"# {t}: {counts[t]}")
    header.append(f"# TOTAL: {len(merged)}")
    header.append("")
    body_lines = [f"{t},{v}" for t, v in merged]
    total_size = sum(len(ln) + 1 for ln in body_lines)
    per_chunk = total_size / nparts + 1
    chunks, cur, cur_size = [], [], 0
    for ln in body_lines:
        if cur and cur_size + len(ln) + 1 > per_chunk and len(chunks) < nparts - 1:
            chunks.append(cur)
            cur, cur_size = [], 0
        cur.append(ln)
        cur_size += len(ln) + 1
    if cur:
        chunks.append(cur)

    os.makedirs(os.path.join(ROOT, "rules"), exist_ok=True)
    out_files = []
    for i, part in enumerate(chunks, 1):
        if len(chunks) == 1:
            fname = f"{name}.list"
        elif chunk_names and i <= len(chunk_names):
            fname = f"{chunk_names[i-1]}.list"
        else:
            fname = f"{name}-{i}.list"
        out_path = os.path.join(ROOT, "rules", fname)
        part_header = header + ([f"# PART: {i}/{len(chunks)}"] if len(chunks) > 1 else [])
        content = "\n".join(part_header) + "\n" + "\n".join(part) + "\n"
        size = len(content.encode("utf-8"))
        limit = max_bytes or MAX_FILE_BYTES
        if size > limit:
            raise RuntimeError(f"{fname} 体积 {size} 超过上限 {limit}, 停手")
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(content)
        out_files.append(fname)
        print(f"  -> {out_path}: {len(part)} 条, {size} 字节")
    return len(merged), out_files


def apply_excludes(rules, exclude: set, exclude_domains: set):
    if exclude:
        before = len(rules)
        rules = [r for r in rules if r not in exclude]
        print(f"  排除命中 {before - len(rules)} 条")
    if exclude_domains:
        before = len(rules)

        def _hit(tv):
            t, v = tv
            if t not in ("DOMAIN", "DOMAIN-SUFFIX"):
                return False
            return any(v == d or v.endswith("." + d) for d in exclude_domains)

        rules = [r for r in rules if not _hit(r)]
        print(f"  域名排除命中 {before - len(rules)} 条")
    return rules


def read_service_file(fname: str):
    with open(os.path.join(ROOT, "scripts", fname), encoding="utf-8") as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]


def main():
    print("== Proxy (blackmatrix7: Global 系列 + Microsoft/LinkedIn + 重点服务 + 游戏平台) ==")
    proxy_rules = []
    for coll in ("Global", "GlobalMedia", "Microsoft", "LinkedIn"):
        got = parse(bm_collection_text(coll))
        proxy_rules.extend(got)
        print(f"  拉取 {coll}: {len(got)} 条")
    pok = 0
    pservices = read_service_file("proxy_services.txt")
    for s in pservices:
        got = bm_service_rules(s)
        if got is not None:
            proxy_rules.extend(got)
            pok += 1
            print(f"  拉取 {s}: {len(got)} 条")
        else:
            print(f"  [跳过] {s}: blackmatrix7 无对应列表")
    print(f"  重点服务命中 {pok}/{len(pservices)}")
    gok = 0
    for s in GAME_PLATFORM_SERVICES:
        got = bm_service_rules(s)
        if got is not None:
            proxy_rules.extend(got)
            gok += 1
    print(f"  游戏平台服务（近似 GlobalGame）命中 {gok}/{len(GAME_PLATFORM_SERVICES)}")

    exclude = set()
    for s in PROXY_EXCLUDE_SERVICES:
        got = bm_service_rules(s)
        if got is not None:
            exclude.update(got)
            print(f"  排除 {s}: {len(got)} 条")
        else:
            print(f"  [警告] 排除服务 {s} 拉取失败, 本轮未排除")
    proxy_exclude_domains = set()
    _edf = os.path.join(ROOT, "custom", "proxy_exclude_domains.txt")
    if os.path.exists(_edf):
        with open(_edf, encoding="utf-8") as _f:
            proxy_exclude_domains = {l.strip() for l in _f if l.strip() and not l.startswith("#")}
    _erf = os.path.join(ROOT, "custom", "proxy_exclude_rules.txt")
    if os.path.exists(_erf):
        with open(_erf, encoding="utf-8") as _f:
            for _l in _f:
                _l = _l.strip()
                if _l and not _l.startswith("#"):
                    _p = _l.split(",", 1)
                    if len(_p) == 2:
                        exclude.add((_p[0].strip(), _p[1].strip()))
    proxy_rules.extend(load_custom(os.path.join(ROOT, "custom", "proxy_custom.list")))
    # Twitter 并入 Proxy+（2026-11-08 用户拍板）：改 blackmatrix7 单源
    tw_rules = bm_service_rules("Twitter") or []
    proxy_rules.extend(tw_rules)
    print(f"  并入 Twitter（blackmatrix7 单源）: {len(tw_rules)} 条")
    # Loyalsoldier proxy.txt 补充 GFW 覆盖（在 exclude 之前并入,
    # hsbc.com/sc.com 等域名排除与 OpenAI/TikTok 等服务排除对它同样生效）
    if os.environ.get("SKIP_LOYALSOLDIER"):
        print("  [跳过] Loyalsoldier proxy.txt（SKIP_LOYALSOLDIER 已设置）")
        proxy_label = BM_UPSTREAM_LABEL
    else:
        ls_rules = parse(fetch(LS_PROXY_URL))
        proxy_rules.extend(ls_rules)
        print(f"  并入 Loyalsoldier proxy.txt: {len(ls_rules)} 条")
        proxy_label = f"{BM_UPSTREAM_LABEL} + {LS_UPSTREAM_LABEL}（仅 proxy.txt）"
    proxy_rules = apply_excludes(proxy_rules, exclude, proxy_exclude_domains)
    # 强制保留（2026-11-16 用户拍板）：个别海外苹果子域名全量直连下打开慢，
    # 在 exclude 之后按 custom/proxy_force.list 塞回 Proxy+；只含精确子域名，
    # apple.com 大后缀仍走直连
    force_rules = load_custom(os.path.join(ROOT, "custom", "proxy_force.list"))
    proxy_rules.extend(force_rules)
    print(f"  强制保留（exclude 之后）: {len(force_rules)} 条")
    n_proxy, proxy_files = write_set("Proxy+", proxy_rules, proxy_label,
                                     max_bytes=2_000_000)

    print("== Direct (blackmatrix7: China + ChinaMedia + Direct + 国内服务) ==")
    direct_rules = []
    for coll in ("China", "ChinaMedia", "Direct"):
        got = parse(bm_collection_text(coll))
        if coll == "China":
            # China 集自带国内 IP-CIDR: 旧构建的 Direct 从无此块,
            # 只取域名类规则; ChinaMedia/各服务自带的少量 CIDR 照常保留
            kept = [r for r in got if r[0] not in ("IP-CIDR", "IP-CIDR6")]
            print(f"  拉取 China: {len(got)} 条 (去 IP 段后 {len(kept)} 条)")
            got = kept
        else:
            print(f"  拉取 {coll}: {len(got)} 条")
        direct_rules.extend(got)
    ok = 0
    dservices = read_service_file("direct_services.txt")
    for s in dservices:
        got = bm_service_rules(s)
        if got is not None:
            direct_rules.extend(got)
            ok += 1
        else:
            print(f"  [跳过] {s}: blackmatrix7 无对应列表")
    print(f"  国内服务命中 {ok}/{len(dservices)}")
    direct_rules.extend(load_custom(os.path.join(ROOT, "custom", "direct_custom.list")))
    n_direct, direct_files = write_set("Direct", direct_rules, BM_UPSTREAM_LABEL)

    print("== Game（单拆独立集, blackmatrix7 Game + 游戏平台服务） ==")
    game_rules = parse(bm_collection_text("Game"))
    for s in GAME_PLATFORM_SERVICES:
        got = bm_service_rules(s)
        if got is not None:
            game_rules.extend(got)
    n_game, game_files = write_set("Game", game_rules, BM_UPSTREAM_LABEL)

    print("== Streaming（ConnersHua !CN 底本 + blackmatrix7 逐服务域名补充 + YouTube 全量；TikTok 已单拆） ==")
    streaming_rules = parse_with_extras(fetch(CONNERS_STREAMING_URL))
    for svc in STREAMING_SERVICES:
        got = bm_service_rules(svc)
        if got is not None:
            streaming_rules.extend(r for r in got if r[0] in STREAMING_DOMAIN_TYPES)
    streaming_rules.extend(parse_with_extras(bm_collection_text("YouTube")))
    streaming_rules = [r for r in streaming_rules if "tiktok" not in r[1].lower()]
    n_streaming, streaming_files = write_set("Streaming", streaming_rules, STREAMING_UPSTREAM_LABEL)

    print("== TikTok（2026-11-28 单拆独立集, blackmatrix7 原文全量） ==")
    n_tiktok, tiktok_files = write_set("TikTok", parse_with_extras(bm_collection_text("TikTok")), BM_UPSTREAM_LABEL)

    print("== Reject (保留 blackmatrix7: AdvertisingLite) ==")
    reject_rules = parse(bm_fetch(f"{BM_BASE}/AdvertisingLite/AdvertisingLite_All.list"))
    reject_rules.extend(load_custom(os.path.join(ROOT, "custom", "reject_custom.list")))
    n_reject, reject_files = write_set("Reject", reject_rules, BM_UPSTREAM_LABEL)

    print(f"\n完成: Proxy={n_proxy} {proxy_files} / Direct={n_direct} {direct_files} / "
          f"Reject={n_reject} {reject_files} / Game={n_game} {game_files} / "
          f"Streaming={n_streaming} {streaming_files} / TikTok={n_tiktok} {tiktok_files}")


if __name__ == "__main__":
    main()
