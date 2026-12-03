#!/usr/bin/env python3
"""刷新 rules/dns/ 下的 Egern DNS forward 镜像（9 个集）.

2026-11-19 建：把上游 Egern 产物镜像进本仓库供 Egern 的 DNS forward 引用
（地址固定）。2026-12-03 重构：MagicRule 改版后取数接口加了人机验证，
Egern 产物拿不到，改由 blackmatrix7/ios_rule_script 的 Surge 列表直拉
生成——从列表里提取 DOMAIN / DOMAIN-SUFFIX / DOMAIN-KEYWORD 值，按现有
yaml 结构（domain_set / domain_suffix_set / domain_keyword_set）写出。
旧版存 fetch_dns_mirror.py.magicrule.bak。

聚合口径（MagicRule 的 Egern 集是其自有聚合，blackmatrix7 无同名等价物，
以下为近似口径，差异详见 REBUILD_REPORT.md）:
- China: 取 build.py 刚构建的 rules/Direct.list 的域名部分（Direct 本身
  即 China+ChinaMedia+Direct+国内服务+custom 的聚合，与旧 China 集口径
  最接近）；Direct.list 不存在时退回 blackmatrix7 China_All
- Google / Apple / Tencent / Alibaba / DouYin: 同名集 + 家族服务集拼接
  （Google 系、AppleID/iCloud/AppleMail、WeChat、AliPay、ByteDance）
- YouTube / TestFlight / Global: 同名单源（Global 用 Global_All 全量）

与 MagicRule 产物无法等价复刻的部分：旧 yaml 里的 domain_wildcard_set /
domain_regex_set / ip_cidr_set / user_agent_set 在 Surge 列表里没有对应
来源，本脚本不再生成这几段（DNS forward 按域名选上游，靠前三段工作）。

Instagram.yaml / Telegram.yaml 是 2026-11-29 用 blackmatrix7 源做的静态
镜像，不在本脚本的刷新范围内（保持不动）。

比对时忽略 `# UPDATED:` 头行（重生成会刷时间戳，域名没变不算变化），
只有条目真变了才覆写并报告。

用法: python3 fetch_dns_mirror.py（须在 build.py 之后运行，China 集依赖
当日构建的 Direct.list）
输出: 每集一行状态；变更时以 CHANGED 开头，供同步流程收集推送。
"""
import os
import re
import urllib.request
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BM_BASE = "https://cdn.jsdelivr.net/gh/blackmatrix7/ios_rule_script@master/rule/Surge"
# 集名 -> blackmatrix7 目录名列表（家族聚合）
SET_SOURCES = {
    "YouTube": ["YouTube"],
    "Google": ["Google", "GoogleSearch", "GoogleDrive", "GoogleFCM",
               "GoogleVoice", "GoogleEarth"],
    "DouYin": ["DouYin", "ByteDance"],
    "TestFlight": ["TestFlight"],
    "Apple": ["Apple", "AppleID", "AppleMail", "iCloud"],
    "Alibaba": ["Alibaba", "AliPay"],
    "Tencent": ["Tencent", "WeChat"],
    "China": [],  # 特殊: 取 rules/Direct.list 的域名, 缺失时退回 China 集
    "Global": ["Global"],
}
SETS = list(SET_SOURCES)
# 现行文件里带 no_resolve: true 的集（DouYin / TestFlight 没有，保持原样）
NO_RESOLVE = {"YouTube", "Google", "Apple", "Alibaba", "Tencent", "China", "Global"}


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


def bm_set_text(name: str) -> str:
    """取 blackmatrix7 同名集全量文本: 大集合的 plain .list 只是子集,
    全量在 <Name>_All.list（China/Global/Apple/Alibaba/Tencent 有此版）,
    先试 _All, 不存在再退 plain（YouTube/Google/DouYin/TestFlight 等）."""
    try:
        return bm_fetch(f"{BM_BASE}/{name}/{name}_All.list")
    except RuntimeError:
        return bm_fetch(f"{BM_BASE}/{name}/{name}.list")


def parse_domains(text: str):
    """从 Surge 列表提取 (domains, suffixes, keywords) 原始集合（小写）.

    值里带参数的（如 DOMAIN-SUFFIX,wechat.com,extended-matching）只取
    第一段域名部分.
    """
    domains, suffixes, keywords = set(), set(), set()
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        m = re.match(r"^([A-Z0-9-]+),(.+)$", line)
        if not m:
            continue
        typ = m.group(1)
        val = m.group(2).split(",")[0].strip().lower()
        if typ == "DOMAIN":
            domains.add(val)
        elif typ == "DOMAIN-SUFFIX":
            suffixes.add(val)
        elif typ == "DOMAIN-KEYWORD":
            keywords.add(val)
    return domains, suffixes, keywords


def finalize(domains, suffixes, keywords):
    """DOMAIN 值若已被同集的某个 DOMAIN-SUFFIX 覆盖则丢弃（与 build.py
    的 merge_suffix 同一语义，DNS 匹配上等价），其余去重排序."""
    def covered(dom: str) -> bool:
        parts = dom.split(".")
        return any(".".join(parts[i:]) in suffixes for i in range(1, len(parts)))

    domains = {d for d in domains if d not in suffixes and not covered(d)}
    return sorted(domains), sorted(suffixes), sorted(keywords)


def collect(name: str):
    """按 SET_SOURCES 聚合一个集的域名三件套."""
    domains, suffixes, keywords = set(), set(), set()
    if name == "China":
        direct_path = os.path.join(ROOT, "rules", "Direct.list")
        if os.path.exists(direct_path):
            with open(direct_path, encoding="utf-8") as f:
                d, s, k = parse_domains(f.read())
            domains |= d; suffixes |= s; keywords |= k
            return finalize(domains, suffixes, keywords)
        print("  [警告] rules/Direct.list 不存在, China 集退回 blackmatrix7 China_All")
    for src in SET_SOURCES[name] or ["China"]:
        try:
            d, s, k = parse_domains(bm_set_text(src))
        except RuntimeError as e:
            print(f"  [跳过] {name} 的来源 {src}: {e}")
            continue
        domains |= d; suffixes |= s; keywords |= k
    return finalize(domains, suffixes, keywords)


def render(name: str, domains, suffixes, keywords) -> str:
    lines = [
        f"# NAME: {name}",
        "# AUTHOR: blackmatrix7",
        "# REPO: https://github.com/blackmatrix7/ios_rule_script",
        f"# UPDATED: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
    ]
    if name in NO_RESOLVE:
        lines.append("no_resolve: true")
    for key, vals in (("domain_set", domains),
                      ("domain_suffix_set", suffixes),
                      ("domain_keyword_set", keywords)):
        if vals:
            lines.append(f"{key}:")
            lines.extend(f"  - {v}" for v in vals)
    return "\n".join(lines) + "\n"


def normalize(text: str) -> str:
    """去掉 # UPDATED: 头行后比对，避免时间戳抖动造成假变更。"""
    return "\n".join(l for l in text.splitlines()
                     if not l.startswith("# UPDATED:"))


def main():
    out_dir = os.path.join(ROOT, "rules", "dns")
    os.makedirs(out_dir, exist_ok=True)
    changed = []
    for name in SETS:
        domains, suffixes, keywords = collect(name)
        new = render(name, domains, suffixes, keywords)
        path = os.path.join(out_dir, f"{name}.yaml")
        old = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                old = f.read()
        if normalize(old) == normalize(new):
            print(f"  {name}: 无变化")
        else:
            with open(path, "w", encoding="utf-8") as f:
                f.write(new)
            n = len(domains) + len(suffixes) + len(keywords)
            changed.append(name)
            print(f"  CHANGED {name}: 已更新（{n} 条）")
    print(f"DNS 镜像: {len(changed)} 个变更" + (f": {', '.join(changed)}" if changed else ""))


if __name__ == "__main__":
    main()
