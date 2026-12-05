#!/usr/bin/env python3
"""macOS 镜像工坊 —— install / recovery / build 三条路径独立

  install   下载完整安装器 .pkg
  recovery  下载机型 Recovery 的 BaseSystem.dmg/.chunklist
  build     零联网合成 ISO（+raw）；目录里有 EFI/BOOT/BOOTx64.efi 即纯 UEFI 可启动

  ./MacDownload.py install → recovery（可选）→ build
不带子命令进菜单。
"""
from __future__ import annotations

import argparse
import ast
import gzip
import json
import lzma
import os
import plistlib
import random
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

DEFAULT_UA = ('Software%20Update (unknown version) CFNetwork/1498.700.2 '
              'Darwin/23.6.0')
UA = DEFAULT_UA
RECOVERY_DIR = 'com.apple.recovery.boot'

# 只处理 macOS 11+
MIN_MAJOR = 11
# 网络失败重试次数；不回退内建表 / 缓存
NET_RETRIES = 3
# 过滤 stub / 诊断小包
MIN_PKG_SIZE = 500 * 1024 * 1024
MLB_ZERO = '00000000000000000'
PKG_HINTS = ('InstallAssistantAuto.pkg', 'InstallAssistant.pkg',
             'InstallMacOSX.pkg', 'InstallOSX.pkg')

# 只存清单地址，不内置版本 / 机型对照表
GITHUB_SOURCES = {
    'gibmacos': 'https://raw.githubusercontent.com/corpnewt/gibMacOS/'
                'master/gibMacOS.py',
    'oc_urls': 'https://raw.githubusercontent.com/acidanthera/OpenCorePkg/'
               'master/Utilities/macrecovery/recovery_urls.txt',
    'oc_boards': 'https://raw.githubusercontent.com/acidanthera/OpenCorePkg/'
                 'master/Utilities/macrecovery/boards.json',
    'kvm': 'https://raw.githubusercontent.com/kholia/OSX-KVM/'
           'master/fetch-macOS-v2.py',
}
BOARD_SOURCES = [GITHUB_SOURCES['oc_urls'], GITHUB_SOURCES['oc_boards'],
                 GITHUB_SOURCES['kvm']]

# 目录地址 / 代号表只存内存，全部由 gibMacOS 源码解析
NET_INDEX = {'loaded': False, 'base': '', 'segments': [], 'majors': [],
             'seed_suffixes': [], 'name2ver': {}, 'num2name': {}}
INDEX_SOURCE = None

# 版本注册表：由本轮 sucatalog 产品元数据汇总
REGISTRY = {'gens': {}, 'chain': [], 'year_gen': {},
            'stamp': '未获取', 'src': ''}

def url_candidates(u):
    """jsDelivr 镜像优先，去重保序"""
    m = re.match(r'https://raw\.githubusercontent\.com/([^/]+)/([^/]+)/master/(.+)$', u)
    mir = f'https://cdn.jsdelivr.net/gh/{m[1]}/{m[2]}@master/{m[3]}' if m else ''
    return list(dict.fromkeys(x for x in (mir, u) if x))

def guess_version(text):
    """从代号或数字串猜版本号（依赖 NET_INDEX）"""
    low = text.lower()
    n2v = NET_INDEX['name2ver']
    v = next((x for k, x in n2v.items() if k in low), '') or n2v.get(low, '')
    m = re.search(r'\b(\d+(?:\.\d+)*)\b', text)
    return v or (m.group(1) if m else '')

def die(msg):
    """取不到数据即退出，不回退缓存"""
    sys.stdout.flush()
    print(f'\n  ✗ {msg}\n  已重试 {NET_RETRIES} 次，程序退出。\n'
          '  可检查网络 / 代理，或用 --catalog / --catalog-index / '
          '--board-source 指向可达的镜像。', file=sys.stderr, flush=True)
    sys.exit(2)

def _literal_dict(text, name):
    """从 GitHub 项目源码里抠出一个字面量字典"""
    m = re.search(r'self\.' + re.escape(name) + r'\s*=\s*(\{.*?\})',
                  text, re.S)
    if not m:
        return {}
    try:
        return ast.literal_eval(m.group(1))
    except Exception:
        return {}

def ensure_net_index(*, force=False):
    """从 gibMacOS 源码解析目录地址 / 段名 / 代号表；失败重试后退出"""
    if NET_INDEX['loaded'] and not force:
        return NET_INDEX
    url = INDEX_SOURCE or GITHUB_SOURCES['gibmacos']
    cands = url_candidates(url)

    def try_one(c):
        text = fetch(c, timeout=20).decode('utf-8', 'replace')
        vnames = _literal_dict(text, 'version_names')
        unames = _literal_dict(text, 'mac_os_names_url')
        suffixes = _literal_dict(text, 'catalog_suffix')
        mt = re.search(r'return\s*["\'](https?://[^"\']+merged-1\.'
                       r'sucatalog)["\']', text)
        if not (vnames and mt):
            raise RuntimeError('源码结构变化，未解析出 version_names / catalog URL')
        majors = sorted({int(v.split('.')[0]) for v in vnames.values()
                         if int(v.split('.')[0]) >= MIN_MAJOR}, reverse=True)
        # Apple 目录名里 10.9 及以上用数字，10.8 及以下用词名；11 写作 10.16
        tens = sorted({v for v in vnames.values()
                       if v.startswith('10.') and int(v.split('.')[1]) >= 9},
                      key=vkey, reverse=True)
        segments = list(dict.fromkeys(
            ['10.16' if m == 11 else str(m) for m in majors] +
            list(tens) + list(unames.values())))
        return {
            'loaded': True, 'base': mt.group(1).rsplit('/', 1)[0] + '/',
            'segments': segments, 'majors': [str(m) for m in majors],
            'seed_suffixes': [s for s in suffixes.values() if s],
            'name2ver': {k.lower(): str(v) for k, v in vnames.items()},
            'num2name': {str(int(v.split('.')[0]) if not v.startswith('10.')
                             else v): k.title() for k, v in vnames.items()}}

    last = ''
    for attempt in range(1, NET_RETRIES + 1):
        with ThreadPoolExecutor(max_workers=len(cands)) as ex:
            futs = {ex.submit(try_one, c): c for c in cands}
            for f in as_completed(futs):
                try:
                    d = f.result()
                    NET_INDEX.update(d)
                    print(f'  ✓ 网络地址索引：{urlparse(futs[f]).netloc} — '
                          f'{len(d["segments"])} 段 / {len(d["name2ver"])} 代号')
                    return NET_INDEX
                except Exception as e:
                    last = f'{type(e).__name__}: {str(e)[:70]}'
        if attempt < NET_RETRIES:
            print(f'  ! 地址索引第 {attempt} 次未取到（{last}），重试…')
            time.sleep(0.8 * attempt)
    die(f'无法从 GitHub 库获取网络地址索引（{url}）：{last}')

def catalog_candidates(include_seed=True):
    """拼 Apple sucatalog 候选地址（段名 / 后缀 / 基址全部来自网络）"""
    ensure_net_index()
    base = NET_INDEX['base']
    chain = list(NET_INDEX['segments'])
    fronts = [str(datetime.now().year - 1999 - i) for i in range(2)]
    fronts += [m for m in REGISTRY['chain'] if int(m) >= MIN_MAJOR]
    fronts += [m for m in NET_INDEX['majors'] if int(m) >= MIN_MAJOR]
    fronts = sorted(set(fronts), key=lambda x: int(x), reverse=True)
    out = [base + 'index-1.sucatalog', base + 'index-1.sucatalog.gz']
    for f in fronts:
        uf = '10.16' if f == '11' else f
        i = chain.index(uf) if uf in chain else -1
        tail = '-'.join(chain[i + 1:]) if i >= 0 else '-'.join(chain)
        out.append(f'{base}index-{uf}-1.sucatalog.gz')
        out.append(f'{base}index-{uf}-{tail}.merged-1.sucatalog.gz')
        if include_seed and f in fronts[:2]:
            for s in NET_INDEX['seed_suffixes']:
                out.append(f'{base}index-{f}{s}-{uf}-{tail}'
                           '.merged-1.sucatalog.gz')
    # 以老段开头的 merged 目录也收录 11+ 产品
    for seg in [s for s in chain
                if s.startswith('10.') and s != '10.16'][:1]:
        rest = '-'.join(chain[chain.index(seg) + 1:])
        for ext in ('', '.gz'):
            out.append(f'{base}index-{seg}-{rest}.merged-1.sucatalog{ext}')
    return list(dict.fromkeys(out))

def fmt(n):
    n = float(n)
    for u in ('B', 'KB', 'MB', 'GB', 'TB', 'PB'):
        if abs(n) < 1024 or u == 'PB':
            return f'{n:.1f}{u}'
        n /= 1024

def vkey(v):
    return tuple(int(x) for x in re.findall(r'\d+', v)[:3]) or (0,)

def major(v):
    return vkey(v)[0]

def disp_ver(v):
    return v.split('.')[0]

def codename(v):
    """版本名来自 REGISTRY / NET_INDEX，无内建表"""
    m = major(v)
    if m < MIN_MAJOR:
        return ''
    net = REGISTRY['gens'].get(m, {}).get('name')
    if net:
        return net
    return NET_INDEX['num2name'].get(str(m), '')

def item_gen(it):
    """推断代际：精确版本 > 单版本目录 front > 发布年"""
    v = it.get('version') or ''
    if re.fullmatch(r'[\d.]+', v) and major(v):
        return major(v)
    for s in it.get('srcs') or []:          # merged 目录 front 不可信
        n = os.path.basename(urlparse(str(s)).path).lower()
        for pat in (r'index-(\d+)(?:seed|beta|customerseed)-',
                    r'index-(\d+)-1\.sucatalog'):
            m = re.match(pat, n)
            if m and int(m.group(1)) >= MIN_MAJOR:
                return int(m.group(1))
    ts = it.get('date', 0)
    if not ts:
        return 0
    d = datetime.fromtimestamp(ts)
    return REGISTRY['year_gen'].get(d.year if d.month >= 6 else d.year - 1, 0)

def item_group(it):
    """分组标题：27 Golden Gate"""
    v = it.get('version') or ''
    g = major(v) if re.fullmatch(r'[\d.]+', v) else item_gen(it)
    return f'{g} {codename(str(g))}'.strip()

def rebuild_registry(items):
    """用本轮产品元数据重建版本注册表"""
    gens, years = {}, {}
    for it in items:
        v = it.get('version') or ''
        m = major(v) if re.fullmatch(r'[\d.]+', v) else 0
        if m < MIN_MAJOR:
            continue
        e = gens.setdefault(m, {'name': ''})
        t = re.sub(r'^\s*(?:Install\s+)?(?:macOS|Mac OS X|OS X)\s*', '',
                   it.get('title') or '', flags=re.I).strip()
        t = re.sub(r'^\d+(?:\.\d+)*\s*|\s+\d+(?:\.\d+)*.*$', '', t).strip()
        if (2 <= len(t) <= 24 and not re.search(
                r'update|software|server|beta|seed|recovery', t, re.I)
                and not e['name']):
            e['name'] = t
        if it.get('date'):
            d = datetime.fromtimestamp(it['date'])
            gy = d.year if d.month >= 6 else d.year - 1   # 6 月前算上一代
            years.setdefault(gy, {}).setdefault(m, 0)
            years[gy][m] += 1
    # 回填代号表
    for m, e in gens.items():
        if not e['name']:
            e['name'] = NET_INDEX['num2name'].get(str(m), '')
        if e['name']:
            NET_INDEX['name2ver'].setdefault(e['name'].lower(), str(m))
            NET_INDEX['num2name'].setdefault(str(m), e['name'])
    # 每年取出现最多的主版本
    yg = {y: max(cnt, key=lambda m: (cnt[m], m))
          for y, cnt in years.items()}
    chain = sorted(gens, reverse=True)
    REGISTRY.update({'gens': gens, 'chain': [str(m) for m in chain],
                     'year_gen': yg,
                     'stamp': time.strftime('%H:%M:%S') + ' 网络',
                     'src': 'sucatalog 产品元数据'})
    return REGISTRY

def item_name(it):
    """列表展示名"""
    v = it.get('version') or ''
    base = f'MacOS {item_group(it)}'
    if v and v not in base:
        base += f' · {v}'
    if it.get('build'):
        base += f' ({it["build"]})'
    if not re.fullmatch(r'[\d.]+', v):
        base += f' · {it["id"]}'
    if it.get('seed'):
        base += '  [beta]'
    if it.get('size', 0) < MIN_PKG_SIZE:
        base += '  [小包]'
    return base

def label(it):
    """下载目录名"""
    return f'MacOS {item_group(it)}'

def need(*tools):
    miss = [t for t in tools if not shutil.which(t)]
    if miss:
        raise RuntimeError(f'缺少依赖：{", ".join(miss)} → sudo apt install -y '
                           'p7zip-full dmg2img xorriso cpio gzip xz-utils file')

def retry(fn, *, fatal=()):
    """重试 NET_RETRIES 次；命中 fatal 异常码立即抛出"""
    for i in range(NET_RETRIES):
        try:
            return fn()
        except Exception as e:
            if getattr(e, 'code', None) in fatal or i == NET_RETRIES - 1:
                raise
            time.sleep(0.5 * (i + 1))

def fetch(url, timeout=60):
    """网络读取；404/410 不重试"""
    def once():
        with urlopen(Request(url, headers={'User-Agent': UA}), timeout=timeout) as r:
            return r.read()
    return retry(once, fatal=(404, 410))

def run(cmd, *, log=None, check=True):
    if log:
        with open(log, 'wb') as lf:
            p = subprocess.run(cmd, stdout=lf, stderr=subprocess.STDOUT,
                               check=False)
    else:
        p = subprocess.run(cmd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, check=False)
    if check and p.returncode:
        text = (Path(log).read_text(errors='replace') if log and Path(log).exists()
                else (p.stdout or b'').decode(errors='replace'))
        tail = '\n'.join(text.splitlines()[-15:])
        raise RuntimeError(f'命令失败（rc={p.returncode}）：{cmd[0]}\n{tail}')
    return p

def locate(root, *names):
    want = {n.lower() for n in names}
    return next((p for p in Path(root).rglob('*')
                 if p.is_file() and p.name.lower() in want), None)

def copy(src, dst):
    """同盘硬链接；跨设备回退复制"""
    dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dst)
        return
    except OSError:
        pass
    try:
        shutil.copy2(src, dst)
    except OSError:
        shutil.copyfile(src, dst)

def copy_tree(src, dst):
    dst.mkdir(parents=True, exist_ok=True)
    for p in Path(src).rglob('*'):
        rel = p.relative_to(src)
        if p.is_dir():
            (dst / rel).mkdir(parents=True, exist_ok=True)
        elif p.is_file():
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            copy(p, dst / rel)

def uefi_torito(root):
    """有 EFI/BOOT/BOOTx64.efi 就加 UEFI 引导记录"""
    root = Path(root)
    p = next((q for q in (root / 'EFI' / 'BOOT').rglob('*')
              if q.is_file() and q.name.lower() == 'bootx64.efi'), None)
    if not p:
        print('  · 未发现 EFI/BOOT/BOOTx64.efi，ISO 为纯数据盘')
        return []
    rel = p.relative_to(root).as_posix()
    print(f'  · UEFI 引导 /{rel}')
    return ['-e', rel, '-no-emul-boot']

def short_src(src):
    """目录文件名 → 短标签"""
    n = os.path.basename(urlparse(str(src)).path).lower()
    if not n.startswith('index-'):
        for suf in ('.sucatalog.gz', '.sucatalog'):
            n = n.replace(suf, '')
        return n[:18]
    m = re.match(r'index-(\d+(?:\.\d+)?)(seed|beta|customerseed)?', n)
    if not m:
        return n[:18]
    front, kind = m.group(1), m.group(2) or ''
    if kind:
        return f'{front}{"cs" if kind == "customerseed" else kind}'
    return f'{front}-merged' if 'merged' in n else f'{front}-catalog'

def is_seed(src):
    return any(x in str(src).lower() for x in ('seed-', 'beta-'))

def sevenzip_extract(src, dst, log):
    """7z 的 rc=2 尾部数据警告不算失败，只要解出文件就继续"""
    dst = Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    cmd = ['7z', 'x', '-y', f'-o{dst}', str(src)]
    p = run(cmd, log=log, check=False)
    files = [x for x in dst.rglob('*') if x.is_file()]
    if p.returncode not in (0, 1, 2) and not files:
        tail = '\n'.join(Path(log).read_text(errors='replace').splitlines()[-12:])
        raise RuntimeError(f'7z 解包失败（rc={p.returncode}）：{Path(src).name}\n{tail}')
    if p.returncode != 0:
        if files:
            print(f'  · 7z 返回 rc={p.returncode}（xar 尾部数据警告，已解出 '
                  f'{len(files)} 个文件，继续）')
        else:
            print(f'  · 7z 返回 rc={p.returncode} 且未解出文件，尝试其它解包方式')

def cpio_candidates(root):
    """收集所有 Payload*，大的优先"""
    return sorted((p for p in Path(root).rglob('*') if p.is_file()
                   and p.name.lower().startswith('payload')
                   and p.stat().st_size > 0),
                  key=lambda x: -x.stat().st_size)

XZ_MAGIC = b'\xfd7zXZ\x00'

def _xz_chunks(f):
    """pbzx 头不符时从文件头扫描 XZ 流逐块解"""
    f.seek(0)
    dec, buf = None, b''
    for raw in iter(lambda: f.read(1 << 20), b''):
        buf += raw
        while buf:
            if dec is None:
                i = buf.find(XZ_MAGIC)
                if i < 0:
                    buf = buf[-5:]           # 保留半个 magic 的可能性
                    break
                buf, dec = buf[i:], lzma.LZMADecompressor()
            try:
                out = dec.decompress(buf)
            except lzma.LZMAError:
                dec, buf = None, buf[6:]
                continue
            if out:
                yield out
            if dec.eof:
                buf, dec = dec.unused_data, None
            else:
                buf = b''
                break
    if dec is not None and buf:
        try:
            yield dec.decompress(buf)
        except lzma.LZMAError:
            pass

def pbzx_chunks(f):
    """流式解 pbzx：每块 (usize, csize, XZ 流)，内存恒定"""
    f.seek(0)
    if f.read(4) != b'pbzx':
        return
    f.read(8)                                   # advisory block size / flags
    first = True
    while True:
        h = f.read(16)
        if len(h) < 16:
            break
        _, csize = struct.unpack('>QQ', h)
        if csize == 0 or csize > (1 << 31):    # EOF 或头格式不符
            if first:
                yield from _xz_chunks(f)
            break
        data = f.read(csize)
        if len(data) < csize:
            break
        if data[:6] != XZ_MAGIC:               # compressed == uncompressed → 原样块
            out = data
        else:
            dec = lzma.LZMADecompressor()
            try:
                out = dec.decompress(data)
            except lzma.LZMAError:
                break
            while dec.unused_data:             # 少数实现把多流塞进一块
                d2 = lzma.LZMADecompressor()
                try:
                    out += d2.decompress(dec.unused_data)
                except lzma.LZMAError:
                    break
                dec = d2
        if first and out[:6] not in (b'070701', b'070702', b'070707') \
                and b'TRAILER!!!' not in out[:1024]:
            yield from _xz_chunks(f)
            break
        first = False
        yield out

def _decomp_chunks(f, dec, err):
    """按块喂解码器，尾部垃圾直接停"""
    for b in iter(lambda: f.read(1 << 20), b''):
        try:
            yield dec.decompress(b)
        except err:
            return

def cpio_stream(src, dst):
    """gzip/xz/pbzx/裸 cpio → 管道喂 cpio -id"""
    src, dst = Path(src), Path(dst)
    dst.mkdir(parents=True, exist_ok=True)
    log = src.with_name(src.name + '.cpio.log')
    total = 0
    with log.open('wb') as lf:
        p = subprocess.Popen(['cpio', '-id', '--quiet'], cwd=dst,
                             stdin=subprocess.PIPE, stdout=lf,
                             stderr=subprocess.STDOUT)
        try:
            with src.open('rb') as f:
                head = f.read(6)
                f.seek(0)
                if head[:4] == b'pbzx':
                    chunks = pbzx_chunks(f)
                elif head[:2] == b'\x1f\x8b':
                    chunks = _decomp_chunks(
                        f, zlib.decompressobj(16 + zlib.MAX_WBITS), zlib.error)
                elif head[:6] == XZ_MAGIC:
                    chunks = _decomp_chunks(f, lzma.LZMADecompressor(),
                                           lzma.LZMAError)
                else:
                    chunks = iter(lambda: f.read(1 << 20), b'')
                for out in chunks:
                    if not out:
                        continue
                    p.stdin.write(out)
                    total += len(out)
        except BrokenPipeError:
            pass
        finally:
            try:
                p.stdin.close()
            except OSError:
                pass
            rc = p.wait()
    tail = log.read_text(errors='replace')[-400:]
    log.unlink(missing_ok=True)
    if rc and not any(dst.rglob('*')):
        raise RuntimeError(f'cpio 解包失败（rc={rc}）：{tail}')
    if rc:
        print(f'  · cpio 返回 rc={rc}（尾部填充警告，文件已解出，继续）')
    if total > (1 << 30):
        print(f'  · 已流式解出 {fmt(total)} cpio 数据（pbzx 纯标准库解码）')
    return rc

def xar_extract_all(pkg, dst):
    """按 xar TOC 流式全量解包；返回 (文件数, 总字节)"""
    dst = Path(dst)
    with open(pkg, 'rb') as f:
        h = f.read(28)
        if h[:4] != b'xar!':
            return 0, 0
        hdr = struct.unpack('>H', h[4:6])[0]
        clen = struct.unpack('>Q', h[8:16])[0]
        f.seek(hdr)
        toc = zlib.decompress(f.read(clen))
        heap0 = hdr + clen
        n = total = 0
        for e in ET.fromstring(toc).iter('file'):
            name = (e.findtext('name') or '').strip().lstrip('/')
            d = e.find('data')
            if not name or d is None or '..' in Path(name).parts:
                continue
            off, sz = int(d.findtext('offset') or 0), int(d.findtext('size') or 0)
            enc = d.find('encoding')
            style = enc.get('style', '') if enc is not None else ''
            out = dst / name
            out.parent.mkdir(parents=True, exist_ok=True)
            f.seek(heap0 + off)
            probe = f.read(6)
            f.seek(heap0 + off)
            # pbzx 由 cpio 层解，xar 层原样落盘
            if probe[:4] == b'pbzx':
                dec = None
            elif 'gzip' in style or probe[:2] == b'\x1f\x8b':
                dec = zlib.decompressobj(16 + zlib.MAX_WBITS)
            elif 'xz' in style or probe[:6] == XZ_MAGIC:
                dec = lzma.LZMADecompressor()
            else:
                dec = None
            left = sz
            with out.open('wb') as o:
                while left > 0:
                    b = f.read(min(1 << 20, left))
                    if not b:
                        break
                    left -= len(b)
                    if dec:
                        try:
                            b = dec.decompress(b)
                        except Exception:
                            break
                    o.write(b)
            n += 1
            total += out.stat().st_size
    return n, total

def extract_pkg(pkg, work, *, allow_missing=False):
    """展开 pkg → (安装器 DMG, app 目录)；7z 解不全时按 xar TOC 补解"""
    pd = work / 'pkg'
    sevenzip_extract(pkg, pd, work / '7z-pkg.log')
    ssd = locate(pd, 'SharedSupport.dmg', 'InstallESD.dmg')
    appdir, roots, errs = work / 'app', [pd], []
    appdir.mkdir(exist_ok=True)

    def try_payloads(root):
        for c in cpio_candidates(root):
            try:
                cpio_stream(c, appdir)
            except Exception as e:
                errs.append(f'{c.name}: {type(e).__name__}: {str(e)[:90]}')
                continue
            got = locate(appdir, 'SharedSupport.dmg', 'InstallESD.dmg')
            if got:
                return got
        return None

    if not ssd:                                  # ① 7z 产物里的 Payload
        ssd = try_payloads(pd)
    xar_done = False
    if not ssd:                                  # ② xar TOC 补解
        xd = work / 'xar'
        n, sz = xar_extract_all(pkg, xd)
        xar_done = n > 0
        if n:
            print(f'  · 7z 解出不全，已按 xar TOC 流式补解 {n} 个文件'
                  f'（{fmt(sz)}）')
            roots.append(xd)
            ssd = locate(xd, 'SharedSupport.dmg', 'InstallESD.dmg')
            # dmg 与 app 分开存放在 xar 时，仍解全量 Payload 拿完整 app
            ssd = ssd or try_payloads(xd)
    if not ssd and not xar_done:                 # ③ 系统解包器兜底
        for tool, args in (('bsdtar', ['-xf', str(pkg), '-C', str(pd)]),
                           ('xar', ['-xf', str(pkg), '-C', str(pd)])):
            if shutil.which(tool):
                print(f'  · 改用 {tool} 解包')
                run([tool, *args], check=False)
                ssd = locate(pd, 'SharedSupport.dmg', 'InstallESD.dmg')
                if ssd:
                    break
    hasapp = any(appdir.rglob('*'))
    if not ssd:
        diag = ('；Payload 解码：' + ' | '.join(errs)) if errs else ''
        if allow_missing:
            print('  ⚠ pkg 内未找到 SharedSupport/InstallESD.dmg'
                  '（已有本地机型 Recovery，将直接用它打包）' + diag)
            return None, appdir if hasapp else None
        found = [str(p.relative_to(r)) for r in roots
                 for p in r.rglob('*') if p.is_file()][:12]
        raise RuntimeError(
            'pkg 里取不到 SharedSupport/InstallESD.dmg；'
            f'已解出：{found}{diag}；可加 --keep 查看 {pd}'
            f'（7z 日志：{work / "7z-pkg.log"}）')
    return ssd, appdir if hasapp else None

def extract_bootdmg(ssd, work):
    """从安装器 DMG 取 BaseSystem.dmg + chunklist"""
    dd = work / 'dmg'
    sevenzip_extract(ssd, dd, work / '7z-dmg.log')
    bsdmg = locate(dd, 'BaseSystem.dmg')
    chunk = locate(dd, 'BaseSystem.chunklist')
    if not bsdmg:
        az = next((p for p in dd.rglob('*.zip')
                   if 'mobileasset' in str(p).lower()
                   or 'macsoftwareupdate' in str(p).lower()), None)
        if az:
            ad = work / 'asset'
            sevenzip_extract(az, ad, work / '7z-asset.log')
            bsdmg = locate(ad, 'BaseSystem.dmg')
            chunk = chunk or locate(ad, 'BaseSystem.chunklist')
    return bsdmg, chunk

def load_catalog(src):
    data = fetch(src, timeout=30) if str(src).startswith(('http://', 'https://')) \
        else Path(src).read_bytes()
    return plistlib.loads(gzip.decompress(data) if data[:2] == b'\x1f\x8b' else data)

BUILD_RE = r'\d{2}[A-Z]\d{2,5}[a-z]?'
# (字段, 正则, 校验)；title 总是覆盖，其余只补缺值
META_PATS = (
    ('version', r'<key>(?:macOSProductVersion|VERSION|ProductVersion|OSVersion)'
                r'</key>\s*<string>([\d.]+)</string>', None),
    ('version', r'(?:ProductVersion|OSVersion|productVersion)\s*=\s*["\']([\d.]+)["\']', None),
    ('version', r'var\s+\w*[Vv]ersion\w*\s*=\s*["\']([\d.]+)["\']', None),
    ('version', r'productVersion\s*:\s*["\']([\d.]+)["\']', None),
    ('build', r'<key>(?:macOSProductBuildVersion|BUILD|BuildVersion)</key>\s*'
              r'<string>([^<]+)</string>', BUILD_RE),
    ('build', r'Build(?:Version)?\s*=\s*["\']([^"\']+)["\']', BUILD_RE),
    ('build', r'<key>Build</key>\s*<string>([^<]+)</string>', BUILD_RE),
    ('title', r'<title>\s*(.+?)\s*</title>', None),
)

def meta_from_url(url):
    """从 .smd / .pkm / .dist 提取 version, build, title, devices"""
    if not url:
        return {}
    try:
        raw = fetch(url, timeout=15)
    except Exception:
        return {}
    txt, out = raw.decode('utf-8', 'replace'), {}
    devs = set()

    # plist 字段 + Board-ID 一次遍历
    try:
        d = plistlib.loads(raw)
        def walk(o, depth=0):
            if depth > 10:
                return
            if isinstance(o, dict):
                for k, v in o.items():
                    kl = str(k).lower()
                    if isinstance(v, str):
                        s = v.strip()
                        if not out.get('version') and ('version' in kl or kl in (
                                'osversion', 'productversion', 'cfbundleshortversionstring')) \
                                and re.fullmatch(r'\d+(?:\.\d+){1,2}', s):
                            out['version'] = s
                        if not out.get('build') and 'build' in kl \
                                and re.fullmatch(BUILD_RE, s):
                            out['build'] = s
                        if not out.get('title') and ('title' in kl or kl == 'name') \
                                and s.lower().startswith(('macos', 'mac os', 'os x')):
                            out['title'] = s
                    else:
                        walk(v, depth + 1)
            elif isinstance(o, (list, tuple)):
                for v in o:
                    walk(v, depth + 1)
            elif isinstance(o, str) and re.fullmatch(r'Mac-[0-9A-F]{16,}', o):
                devs.add(o)
        walk(d)
        ls = (d.get('localizedStrings') or {}) if isinstance(d, dict) else {}
        t = ls.get('title', '') if isinstance(ls, dict) else ''
        if isinstance(t, dict):
            t = t.get('English') or t.get('en') or next(iter(t.values()), '')
        if t and not out.get('title'):
            out['title'] = str(t)
    except Exception:
        pass
    # .dist 脚本文本里补 Board-ID 与缺失字段
    for field, pat, val in META_PATS:
        if out.get(field) and field != 'title':
            continue
        m = re.search(pat, txt, re.I | re.S)
        if not m:
            continue
        s = re.sub(r'<[^>]+>', '', m.group(1)).strip()
        if not s or (val and not re.fullmatch(val, s)):
            continue
        out[field] = s
    m = re.search(r'var\s+supportedDeviceIDs\s*=\s*\[([^\]]+)\]', txt, re.I)
    if m:
        devs |= {x for x in re.findall(r'["\']([^"\',]+)["\']', m.group(1))
                 if x.startswith('Mac-')}
    if devs:
        out['devices'] = sorted(devs)
    return out

def enrich(items, *, verbose=True):
    """联网补齐元数据"""
    todo = [it for it in items if it.get('meta_urls')]
    if not todo:
        return items
    if verbose:
        print(f'  · 补齐 {len(todo)} 个产品的元数据（全程联网）…')

    def one(it):
        merged = {}
        for u in it['meta_urls'][:5]:
            m = meta_from_url(u)
            for k in ('version', 'build', 'title'):
                if m.get(k) and not merged.get(k):
                    merged[k] = m[k]
            if m.get('devices'):
                merged['devices'] = sorted(set(merged.get('devices') or []) |
                                           set(m['devices']))
            if all(merged.get(k) for k in ('version', 'build', 'title', 'devices')):
                break
        return it, merged

    with ThreadPoolExecutor(max_workers=5) as ex:
        for it, m in ex.map(one, todo):
            for k in ('version', 'build', 'title', 'devices'):
                if m.get(k):
                    it[k] = m[k]
    if verbose:
        print(f'    ✓ {sum(1 for x in items if x.get("devices"))} 个产品带 Board-ID')
    return items

def product_version(p):
    for src in ((p.get('ExtendedMetaInfo') or {}), p):
        for k in ('ProductVersion', 'productVersion', 'version'):
            v = str(src.get(k) or '')
            if re.fullmatch(r'[\d.]+', v):
                return v
    return ''

def collect(sources, verbose=True, *, min_size=MIN_PKG_SIZE):
    """sucatalog → 安装器条目（按产品 ID 去重，过滤小包）"""
    def one(src):
        try:
            return src, load_catalog(src), ''
        except Exception as e:
            return src, None, f'{type(e).__name__}: {str(e)[:80]}'
    def purl(pk):
        return pk.get('URL') or ''

    by_pid, stats, small = {}, [], 0
    with ThreadPoolExecutor(max_workers=10) as ex:
        for src, cat, err in ex.map(one, sources):
            if cat is None:
                stats.append((src, -1, err))
                continue
            n = 0
            for pid, p in (cat.get('Products') or {}).items():
                pkgs = p.get('Packages') or []
                cands = [pk for pk in pkgs
                         if any(h.lower() in purl(pk).lower() for h in PKG_HINTS)
                         and '.integritydatav1' not in purl(pk).lower()]
                if not cands:       # Apple 偶尔换文件名：>1GB 且有版本号的 .pkg 也收
                    cands = [pk for pk in pkgs if purl(pk).lower().endswith('.pkg')
                             and int(pk.get('Size') or 0) >= 1_000_000_000
                             and product_version(p)]
                if not cands:
                    continue
                pk = max(cands, key=lambda x: int(x.get('Size') or 0))
                size, url = int(pk.get('Size') or 0), purl(pk)
                if size < min_size:
                    small += 1
                    continue
                pd = p.get('PostDate')
                dists = p.get('Distributions') or {}
                dist = (dists.get('English') or dists.get('en') or
                        next(iter(dists.values()), '')) if isinstance(dists, dict) else ''
                meta = [u for u in (p.get('ServerMetadataURL'), dist) if u]
                for q in pkgs:      # MobileAsset plist / .pkm 也带版本信息
                    u = (q.get('MetadataURL') or purl(q)).lower()
                    full = q.get('MetadataURL') or purl(q)
                    if (u.endswith(('.plist', '.pkm')) or 'macsoftwareupdate' in u) \
                            and 'integritydata' not in u and full not in meta:
                        meta.append(full)
                if pid in by_pid:   # 合并来源，留最大体积
                    it = by_pid[pid]
                    it['srcs'].append(src)
                    it['sources'].append(short_src(src))
                    if size > it['size']:
                        it.update(url=url, size=size)
                    it['meta_urls'] = list(dict.fromkeys(it['meta_urls'] + meta))
                    continue
                by_pid[pid] = {
                    'id': pid, 'url': url, 'size': size,
                    'version': product_version(p),
                    'date': pd.timestamp() if isinstance(pd, datetime) else 0.0,
                    'meta_urls': list(dict.fromkeys(meta)),
                    'title': '', 'build': '', 'devices': [],
                    'srcs': [src], 'sources': [short_src(src)],
                    'seed': is_seed(src),
                }
                n += 1
            stats.append((src, n, ''))
    # 只要有正式目录收录就不算 beta
    for it in (items := list(by_pid.values())):
        it['seed'] = all(is_seed(s) for s in it['srcs'])
    enrich(items, verbose=verbose)
    if items:                       # 空结果不覆盖上一轮注册表
        rebuild_registry(items)
    def keep(it):
        v = it.get('version') or ''
        if re.fullmatch(r'[\d.]+', v) and major(v) < MIN_MAJOR:
            return False
        return item_gen(it) >= MIN_MAJOR
    before = len(items)
    items = [it for it in items if keep(it)]
    dropped = before - len(items)
    items.sort(key=lambda x: (item_gen(x), x['date'], x['size']), reverse=True)

    if verbose and items:
        real = sorted(REGISTRY['gens'].items(), reverse=True)[:5]
        print('  · 版本表：' + ' / '.join(
            f'{m} {e["name"] or "?"}' for m, e in real)
            + f'（{REGISTRY["stamp"]}）')
    if verbose:
        bits = [f'{len(stats)} 目录 / {sum(1 for s in stats if s[1] > 0)} 命中']
        if dropped:
            bits.append(f'移除 {dropped} 条 10.x')
        if small:
            bits.append(f'过滤 {small} 小包')
        bad = [s for s in stats if s[1] < 0]
        if bad:
            bits.append(f'{len(bad)} 失败')
        print('  · ' + ' | '.join(bits))
    return items

def load_catalog_index(url):
    try:
        raw = fetch(url, timeout=15).decode('utf-8', 'replace')
    except Exception as e:
        die(f'在线目录清单不可用（{url}）：{type(e).__name__}: {str(e)[:80]}')
    try:
        d = json.loads(raw)
        if isinstance(d, list):
            return [str(x) for x in d if str(x).startswith(('http', '/'))]
        if isinstance(d, dict):
            return [str(x) for x in (d.get('catalogs') or [])]
    except Exception:
        pass
    return [l.strip() for l in raw.splitlines()
            if l.strip() and not l.strip().startswith('#')]

def ensure_catalog(cfg):
    """只在要联网刷新时生成 catalog 候选"""
    if not cfg.get('catalog') and cfg.get('auto_catalog'):
        cfg['catalog'] = catalog_candidates(include_seed=cfg.get('seed', True))
    return cfg.get('catalog') or []

def refresh_install(cfg):
    """联网刷新 INSTALL 列表；重试后仍为空即退出"""
    if cfg.get('auto_catalog'):
        ensure_net_index()
    ensure_catalog(cfg)
    print(f'  ↓ 正在探测 Apple 软件更新目录（{len(cfg["catalog"])} 个源）…')
    last = ''
    for attempt in range(1, NET_RETRIES + 1):
        try:
            items = collect(cfg['catalog'],
                            verbose=cfg['verbose'] and attempt == 1,
                            min_size=cfg.get('min_size', MIN_PKG_SIZE))
        except Exception as e:
            items, last = [], f'{type(e).__name__}: {str(e)[:100]}'
        if items:
            cfg['items'] = items
            cfg['stamp'] = time.strftime('%H:%M:%S') + ' 网络'
            print(f'  ✓ 可下载完整安装器 {len(items)} 个（{cfg["stamp"]}）'
                  f' | 版本表 {REGISTRY["stamp"]}（{REGISTRY["src"]}）')
            return items
        if attempt < NET_RETRIES:
            print(f'  ! 第 {attempt} 轮未取到完整安装器'
                  f'{("（" + last + "）") if last else "（目录为空 / 全部不可用）"}'
                  f'，重试 {attempt + 1}/{NET_RETRIES}…')
            time.sleep(1.0 * attempt)
    die(f'Apple 软件更新目录连续 {NET_RETRIES} 轮未返回任何完整安装器')

def collapse_install(items, *, expand=False):
    """同版本多变体折叠为最优一条（正式版 > 来源多 > 大 > 新）"""
    if expand:
        return items
    groups = {}
    for it in items:
        v = it.get('version') or ''
        k = v if re.fullmatch(r'[\d.]+', v) else f'__{it["id"]}'
        groups.setdefault(k, []).append(it)
    out = []
    for g in groups.values():                  # dict 保序：天然去重且维持原顺序
        best = sorted(g, key=lambda x: (
            1 if x.get('seed') else 0,            # 正式版优先
            -len(x.get('sources') or []), -x['size'], -x['date']))[0]
        b = dict(best)
        b['alts'] = [x for x in g if x['id'] != best['id']]
        out.append(b)
    return out

def norm_filt(filt, cfg):
    """'all' → 展开全部"""
    if (filt or '').strip().lower() == 'all':
        return '', True
    return filt or '', bool(cfg.get('expand'))

def filter_install(items, filt):
    if not filt:
        return items
    f = filt.strip().lower()
    # src:xxx 按来源过滤；默认不匹配来源，避免「27」误命中其它代际
    if f.startswith('src:'):
        f = f[4:]
        if not f:
            return items
        return [it for it in items
                if any(f in s.lower() for s in (it.get('sources') or []))]
    out = []
    for it in items:
        hay = ' '.join((it.get('version', ''), it.get('title', ''), it.get('id', ''),
                        it.get('build', ''), item_group(it),
                        'beta' if it.get('seed') else '')).lower()
        if f in hay:
            out.append(it)
    return out

def print_install_list(items, *, filt=''):
    if not items:
        print('  （目录里没有完整安装器；可 --catalog 指定其它 sucatalog）')
        return
    n_alt = sum(len(x.get('alts') or []) for x in items)
    hint = f'  过滤「{filt}」；' if filt else '  '
    print(hint + f'{len(items)} 条 | ? = 推断版本'
          + (f' | 另有 {n_alt} 个同版本变体已折叠（输入 all 展开）'
             if n_alt else ''))
    print(f'  {"#":>3}  {"版本":<9} {"build":<9} {"大小":>9}  '
          f'{"发布日期":<11} 名称')
    last = None
    for i, it in enumerate(items, 1):
        g = item_group(it)
        if g != last:
            print(f'   ── macOS {g} ──')
            last = g
        d = (time.strftime('%Y-%m-%d', time.localtime(it['date']))
             if it['date'] else '日期未知')
        v = it.get('version') or ''
        vd = v if re.fullmatch(r'[\d.]+', v) else f'{item_gen(it)}?'
        gen = item_gen(it)
        srcs = sorted(dict.fromkeys(it.get('sources') or []),
                      key=lambda s: (0 if s.startswith(str(gen)) else 1, s))
        sr = f'  <{srcs[0]}' + (f' +{len(srcs) - 1}源>' if len(srcs) > 1 else '>') \
            if srcs else ''
        alt = f'  +{len(it["alts"])} 变体' if it.get('alts') else ''
        print(f'  {i:>3}  {vd:<9} {it.get("build") or "·":<9} '
              f'{fmt(it["size"]):>9}  {d:<11} {item_name(it)}{sr}{alt}')

def board_item(name, board, mlb, os_type, src, version=''):
    """构造机型条目；只保留 11+"""
    if not board.startswith('Mac-'):
        return None
    v = version or guess_version(name)
    if not v or major(v) < MIN_MAJOR:
        return None
    if not re.match(r'^\s*MacOS\s+\d', name, re.I):
        name = re.sub(r'^\s*(?:MacOS|macOS|Mac OS X|OS X)\s*',
                      f'MacOS {disp_ver(v)} ', name, count=1, flags=re.I)
    return {'name': name, 'board': board, 'mlb': mlb,
            'os_type': os_type or 'default', 'src': src,
            'version': v, 'vkey': vkey(v)}

def parse_recovery_urls(text, src='OC:urls'):
    out, cur = [], ''
    skip = ('usage', 'diagnostics', 'default version', 'latest version', 'note')
    for line in text.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith('./macrecovery.py'):
            m = re.search(r'-b\s+(\S+)\s+-m\s+(\S+)(?:\s+-os\s+(\S+))?', s)
            if not m or not cur:
                continue
            board, mlb, ost = m.group(1), m.group(2), m.group(3) or 'default'
            if '<' in mlb or '<' in board or '-diag' in s:
                continue
            ver = guess_version(cur)
            cn = codename(ver) or cur
            name = f'MacOS {ver} {cn}' if ver else cur
            if (it := board_item(name, board, mlb, ost, src, ver)):
                out.append(it)
        else:
            low = s.lower()
            cur = '' if any(x in low for x in skip) else s.rstrip(':').strip()
    cnt = {}
    for it in out:
        cnt[it['name']] = cnt.get(it['name'], 0) + 1
        if cnt[it['name']] > 1:
            it['name'] += f' #{cnt[it["name"]]}'
    return out

def parse_boards_json(raw, src='OC:boards'):
    try:
        d = json.loads(raw)
    except Exception:
        d = None
    if not isinstance(d, dict):
        return []
    out = []
    for board, ver in d.items():
        v = str(ver)
        nm = f'MacOS {disp_ver(v)} {codename(v) or "macOS"} · {board}'.strip()
        if (it := board_item(nm, board, MLB_ZERO,
                             'latest' if major(v) >= 15 else 'default', src, v)):
            out.append(it)
    return out

def parse_products_py(text, src='OSX-KVM'):
    out = []
    for blk in re.findall(r'\{[^{}]*"name"\s*:[^{}]*\}', text):
        def g(k, default=''):
            m = re.search(rf'"{k}"\s*:\s*"([^"]+)"', blk)
            return m.group(1) if m else default
        name, board, mlb = g('name'), g('b'), g('m')
        if not (name and board and mlb):
            continue
        vm = re.search(r'\(([\d.]+)\)', name)
        v = vm.group(1) if vm else ''
        nm = re.sub(r'\s*\([\d.]+\)\s*', ' ', name).replace('- RECOMMENDED', '').strip()
        dv = disp_ver(v)
        cn = codename(v)
        label_nm = f'MacOS {dv} {cn or nm}' if dv else nm
        if (it := board_item(label_nm, board, mlb,
                             g('os_type', 'default'), src, v)):
            out.append(it)
    return out

def board_sources_online(urls, verbose=True):
    """并发拉机型源，镜像优先，抢第一个成功的"""
    def try_one(u, c):
        raw = fetch(c, timeout=12).decode('utf-8', 'replace')
        if 'recovery_urls' in u or './macrecovery.py' in raw[:3000]:
            return parse_recovery_urls(raw)
        if 'boards.json' in u or raw.lstrip().startswith('{'):
            return parse_boards_json(raw)
        return parse_products_py(raw)

    def one(u):
        cands = url_candidates(u)
        with ThreadPoolExecutor(max_workers=len(cands)) as ex:
            for f in as_completed([ex.submit(try_one, u, c) for c in cands]):
                try:
                    return u, f.result()
                except Exception:
                    pass
        return u, []

    merged, seen, okc, failed = [], set(), 0, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for u, items in ex.map(one, urls):
            tag = ('OC:urls' if 'recovery_urls' in u else
                   'OC:boards' if 'boards.json' in u else 'OSX-KVM')
            if items:
                okc += 1
            else:
                failed.append(os.path.basename(urlparse(u).path))
            for it in items:
                it['src'] = tag
                k = (it['board'], it['mlb'], it['os_type'])
                if k not in seen:
                    seen.add(k)
                    merged.append(it)
    if verbose:
        print(f'  · 上游 {len(urls)} 源：{okc} 命中 / {len(failed)} 失败'
              + (f'（{", ".join(failed)}）' if failed else ''))
    return merged

def apple_recovery_boards(items):
    """从 .dist 的 supportedDeviceIDs 生成机型条目"""
    by_gen = {}                       # (主版本, Board-ID) → 最新版本号
    for it in items or []:
        g = item_gen(it)
        if g < MIN_MAJOR or not it.get('devices'):
            continue
        v = it.get('version') or ''
        for b in it['devices']:
            if not b.startswith('Mac-'):
                continue
            k = (g, b)
            if k not in by_gen or (v and vkey(v) > vkey(by_gen[k])):
                by_gen[k] = v
    out = []
    for (g, b), v in sorted(by_gen.items(), key=lambda x: (-x[0][0], x[0][1])):
        cn = codename(str(g))
        nm = f'MacOS {g} {cn} · {b}'
        if (it := board_item(nm, b, MLB_ZERO,
                             'latest' if g >= 15 else 'default',
                             'Apple:dist', v or str(g))):
            out.append(it)
    return out

def refresh_boards(cfg):
    """联网刷新机型列表；重试后仍为空即退出"""
    ensure_net_index()
    ensure_catalog(cfg)
    print(f'  ↓ 正在拉取机型 Recovery 列表（{len(cfg["board_sources"])} 个源）…')
    for attempt in range(1, NET_RETRIES + 1):
        items = cfg.get('items') or []
        # 未刷新 INSTALL 时补取一次 .dist
        if not items and cfg.get('catalog'):
            if attempt == 1:
                print('  · INSTALL 未刷新，联网取一次 Apple .dist 机型…')
            try:
                items = collect(cfg['catalog'], verbose=False,
                                min_size=cfg.get('min_size', MIN_PKG_SIZE))
                cfg['items'] = items
                if not cfg.get('stamp') or cfg['stamp'] in ('未刷新', '未获取'):
                    cfg['stamp'] = REGISTRY['stamp']
            except Exception:
                items = []
        net = board_sources_online(cfg['board_sources'],
                                   verbose=cfg['verbose'] and attempt == 1)
        apple = apple_recovery_boards(items)
        if apple and attempt == 1:
            gens = sorted({str(major(str(x['version']))) for x in apple},
                          key=lambda s: int(s), reverse=True)
            print(f'  · Apple .dist：{len(apple)} 机型 / '
                  f'{" / ".join(gens[:6])} 代')
        # 按 (机型, 代际) 去重，真实 MLB 优先
        def rank(x):
            return (0 if x['mlb'] != MLB_ZERO else 1,
                    0 if x['src'] != 'Apple:dist' else 1)
        dedup = {}
        for x in sorted(apple + net, key=rank):
            k = (x['board'], major(str(x['version'])))
            if k not in dedup:
                dedup[k] = x
        merged = list(dedup.values())
        if merged:
            cfg['boards'] = sorted(merged,
                                   key=lambda x: (x['vkey'], x['name'], x['board']))
            cfg['board_stamp'] = time.strftime('%H:%M:%S') + ' 网络'
            n_gen = len(collapse_boards(cfg['boards']))
            print(f'  ✓ 机型 Recovery：{n_gen} 代 / {len(merged)} 机型'
                  f'（{cfg["board_stamp"]}）')
            return cfg['boards']
        if attempt < NET_RETRIES:
            print(f'  ! 第 {attempt} 轮未取到任何机型条目，'
                  f'重试 {attempt + 1}/{NET_RETRIES}…')
            time.sleep(1.0 * attempt)
    die(f'机型 Recovery 清单连续 {NET_RETRIES} 轮获取失败'
        '（GitHub 上游与 Apple .dist 均不可用）')

def download(url, dest, *, force=False, extra_headers=None):
    """断点续传下载，中断重试 3 次"""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + '.part')
    if dest.exists() and not force:
        print(f'  ✓ 已存在，跳过：{dest.name}')
        return dest
    if force:
        dest.unlink(missing_ok=True)
        tmp.unlink(missing_ok=True)      # 不沿用旧 .part
    print(f'  ↓ {dest.name}')
    for attempt in range(1, NET_RETRIES + 1):
        pos = tmp.stat().st_size if tmp.exists() else 0
        headers = {'User-Agent': UA, **(extra_headers or {})}
        if pos:
            headers['Range'] = f'bytes={pos}-'
        try:
            with urlopen(Request(url, headers=headers), timeout=60) as r:
                resumed = (r.getcode() == 206)
                if not resumed:
                    tmp.unlink(missing_ok=True)
                    pos = 0
                clen = r.headers.get('Content-Length')
                total = int(clen) + pos if clen else 0
                got, t0, last = pos, time.time(), 0.0
                try:
                    with open(tmp, 'ab' if resumed else 'wb') as f:
                        while True:
                            chunk = r.read(65536)
                            if not chunk:
                                break
                            f.write(chunk)
                            got += len(chunk)
                            now = time.time()
                            if now - last > 0.2 or (total and got >= total):
                                sp = got / (now - t0) if now > t0 else 0
                                if total:
                                    pct = min(got / total * 100, 100)
                                    n = int(pct // 5)
                                    print(f'\r    [{"█" * n}{"░" * (20 - n)}] '
                                          f'{fmt(got)}/{fmt(total)} {pct:.1f}% '
                                          f'{fmt(sp)}/s', end='', flush=True)
                                else:
                                    print(f'\r    {fmt(got)} {fmt(sp)}/s',
                                          end='', flush=True)
                                last = now
                except KeyboardInterrupt:
                    print(f'\n  ⚠️  已暂停，.part 已保留，重跑自动续传：{tmp.name}')
                    raise
            if total and got < total:
                raise RuntimeError(f'下载不完整：{fmt(got)} / {fmt(total)}')
            print()
            tmp.rename(dest)
            print(f'  ✓ {dest.name} ({fmt(got)})')
            return dest
        except KeyboardInterrupt:
            raise
        except Exception as e:
            if attempt == NET_RETRIES or getattr(e, 'code', None) in (404, 410):
                raise
            print(f'\n  ! 下载中断（{type(e).__name__}: {str(e)[:60]}），'
                  f'重试 {attempt + 1}/{NET_RETRIES}（从 .part 续传）…')
            time.sleep(0.8 * attempt)
    return dest

def recovery_files(board, mlb, os_type, outdir):
    """osrecovery.apple.com → com.apple.recovery.boot/{BaseSystem.dmg,.chunklist}"""
    h = {'User-Agent': 'InternetRecovery/1.0', 'Connection': 'close'}
    with retry(lambda: urlopen(Request('http://osrecovery.apple.com/', headers=h),
                               timeout=60)) as r:
        cookies = r.info().get_all('Set-Cookie') or []
    session = next((p for c in cookies for p in c.split('; ')
                    if p.startswith('session=')), None)
    if not session:
        raise RuntimeError('osrecovery 未返回 session')
    post = {'cid': ''.join(random.choices('0123456789ABCDEF', k=16)),
            'sn': mlb, 'bid': board,
            'k': ''.join(random.choices('0123456789ABCDEF', k=64)),
            'fg': ''.join(random.choices('0123456789ABCDEF', k=64)),
            'os': os_type}
    body = '\n'.join(f'{k}={v}' for k, v in post.items()).encode()
    h2 = {**h, 'Cookie': session, 'Content-Type': 'text/plain'}
    with retry(lambda: urlopen(
            Request('http://osrecovery.apple.com/InstallationPayload/RecoveryImage',
                    data=body, headers=h2), timeout=60)) as r:
        info = dict(line.split(': ', 1) for line in
                    r.read().decode().strip().split('\n') if ': ' in line)
    for k in ('AP', 'AU', 'AT', 'CU', 'CT'):
        if k not in info:
            raise RuntimeError(f'响应缺少 {k}（该机型/MLB 可能无此版本）')
    print(f'  Product: {info["AP"]}')
    rdir = Path(outdir) / RECOVERY_DIR
    rdir.mkdir(parents=True, exist_ok=True)
    for url_key, tok_key in (('CU', 'CT'), ('AU', 'AT')):
        u = info[url_key]
        name = os.path.basename(urlparse(u).path)
        download(u, rdir / name,
                 extra_headers={'Cookie': f'AssetToken={info[tok_key]}'})
    return rdir

def find_boot(d, name):
    """找 BaseSystem 文件，剪枝隐藏目录"""
    for root, dirs, files in os.walk(d):
        dirs[:] = [x for x in dirs if not x.startswith('.')]
        if name in files:
            return Path(root) / name
    return None

def scan_local(base):
    """扫描一级子目录的 pkg / Recovery / 产物"""
    root = Path(base)
    root.mkdir(parents=True, exist_ok=True)
    out = []
    for d in sorted(x for x in root.iterdir() if x.is_dir()):
        pkgs = sorted(d.glob('*.pkg'))
        bs = find_boot(d, 'BaseSystem.dmg')
        ck = find_boot(d, 'BaseSystem.chunklist')
        isos = sorted(list(d.glob('*.iso')) + list(d.glob('*.img')))
        if not (pkgs or bs or isos):
            continue
        out.append({'dir': d, 'pkg': pkgs[0] if pkgs else None,
                    'bs': bs, 'chunk': ck, 'artifacts': isos})
    return out

def print_local(entries):
    if not entries:
        print('  （没有发现可打包的本地目录）')
        return
    print(f'  {"#":>3}  目录                              安装器 pkg   Recovery   已有产物')
    for i, e in enumerate(entries, 1):
        p = '✓' if e['pkg'] else '—'
        r = '✓' if e['bs'] else '—'
        a = ','.join(x.suffix.lstrip('.') for x in e['artifacts']) or '—'
        print(f'  {i:>3}  {e["dir"].name:<32} {p:<11} {r:<10} {a}')

def build_from_local(entry, mode, *, keep=False, use_recovery=True):
    """零联网合成 ISO（+raw）"""
    outdir = entry['dir'].resolve()
    pkg = entry['pkg']
    bs_ext = entry['bs'] if use_recovery else None
    ck_ext = entry['chunk'] if use_recovery else None

    if not pkg and not bs_ext:
        raise RuntimeError('该目录既没有 .pkg 也没有 BaseSystem.dmg，无法打包')
    name = pkg.stem if pkg else outdir.name

    # 缺 dmg2img 时 both 降级为 iso
    if mode in ('both', 'raw') and not shutil.which('dmg2img'):
        if mode == 'raw':
            raise RuntimeError('raw 模式需要 dmg2img：'
                               'sudo apt install -y dmg2img（或改用 iso）')
        print('  ⚠ 未检测到 dmg2img，自动降级为 iso（只出数据盘，不出 raw 恢复盘）')
        mode = 'iso'

    if pkg:
        need('7z')
    if mode in ('both', 'raw'):
        need('dmg2img')
    if mode in ('both', 'iso'):
        need('xorriso')

    work = Path(tempfile.mkdtemp(prefix=f'.build-{name}.', dir=outdir))
    print(f'  · 工作目录：{work.name}')
    try:
        ssd = bsdmg = chunk = appdir = None
        if pkg:
            print('  [1/4] 展开 pkg（7z 解不全时按 xar TOC 流式补解）')
            ssd, appdir = extract_pkg(pkg, work, allow_missing=bool(bs_ext))
            if ssd:
                print(f'    安装器镜像：{ssd.name} ({fmt(ssd.stat().st_size)})')
                # 本地 Recovery 会覆盖，不必再解一遍 dmg
                if not bs_ext:
                    print('  [2/4] 从安装器取 Recovery boot 文件')
                    bsdmg, chunk = extract_bootdmg(ssd, work)

        if bs_ext:                       # 本地 Recovery 优先覆盖
            bsdmg, chunk = bs_ext, ck_ext
            if pkg:
                print('  [2/4] boot 文件改用本地机型 Recovery')

        if not bsdmg:
            raise RuntimeError(
                '未找到 BaseSystem.dmg；可先用 recovery 命令下载机型 Recovery，'
                '或把 BaseSystem.dmg 放到该目录的 com.apple.recovery.boot/ 下')
        print(f'    BaseSystem.dmg：{fmt(bsdmg.stat().st_size)}'
              + ('  [本地机型 Recovery]' if bs_ext else '  [安装器内部]'))

        if mode in ('both', 'raw'):
            print('  [3/4] 生成可引导恢复盘')
            img = outdir / f'{name}-BaseSystem.img'
            run(['dmg2img', '-i', str(bsdmg), '-o', str(img)])
            print(f'    ✓ {img.name} ({fmt(img.stat().st_size)})')

        if mode in ('both', 'iso'):
            print('  [4/4] 打包 Recovery + Install 数据 ISO')
            iso_root = work / 'iso'
            boot = iso_root / RECOVERY_DIR
            boot.mkdir(parents=True)
            # ISO 根预留 EFI/，版本目录下的 EFI 原样带入
            if (outdir / 'EFI').is_dir():
                copy_tree(outdir / 'EFI', iso_root / 'EFI')
            (iso_root / 'EFI').mkdir(parents=True, exist_ok=True)
            copy(bsdmg, boot / 'BaseSystem.dmg')
            if chunk:
                copy(chunk, boot / 'BaseSystem.chunklist')
            if pkg:
                app = next(appdir.rglob('Install macOS *.app'), None) if appdir else None
                if app and app.is_dir():
                    dest = iso_root / 'Applications' / app.name
                    copy_tree(app, dest)
                    # xar 里 dmg 与 app 骨架分开存放时，补回 SharedSupport/
                    if ssd and not locate(dest, ssd.name):
                        extra = dest / 'Contents' / 'SharedSupport' / ssd.name
                        extra.parent.mkdir(parents=True, exist_ok=True)
                        copy(ssd, extra)
                elif ssd:
                    copy(ssd, iso_root / ssd.name)
                else:
                    print('  ⚠ ISO 内安装器数据不完整：pkg 里没解出 '
                          'SharedSupport.dmg 或 Install macOS.app，仅含本地 Recovery；'
                          '完整安装请直接挂载原 pkg')
            iso = outdir / f'{outdir.name}.iso'
            run(['xorriso', '-as', 'mkisofs', '-iso-level', '3', '-J',
                 '-joliet-long', '-R', '-V', 'MACOSINST', *uefi_torito(iso_root),
                 '-o', str(iso), str(iso_root)], log=work / 'xorriso.log')
            print(f'    ✓ {iso.name} ({fmt(iso.stat().st_size)})')
        print('  ✓ 完成（全程未联网）')
    finally:
        if keep:
            print(f'  · 中间目录已保留：{work}')
        else:
            shutil.rmtree(work, ignore_errors=True)

def show_artifacts(d):
    d = Path(d)
    files = sorted([p for p in d.iterdir() if p.is_file() and
                    p.suffix in ('.img', '.iso', '.pkg', '.dmg', '.chunklist')])
    print(f'  ---- 产物：{d} ----')
    if not files:
        print('   （暂无）')
    for p in files:
        print(f'   {p.name:<46} {fmt(p.stat().st_size):>10}')

def ask(prompt, default=''):
    try:
        return input(prompt).strip() or default
    except EOFError:
        return default

SRC_RANK = {'OC:urls': 0, 'OSX-KVM': 1, 'OC:boards': 2, 'Apple:dist': 3}

def pick_recommend(lst):
    """该代的最佳机型：真实 MLB > OpenCore 官方推荐 > 上游 > Apple .dist"""
    return sorted(lst, key=lambda x: (
        0 if x['mlb'] != MLB_ZERO else 1,
        SRC_RANK.get(x['src'], 9),
        tuple(-n for n in vkey(str(x['version']))),
        x['board']))[0]

def collapse_boards(boards):
    """按代聚合，每代留 1 条推荐机型"""
    by_gen = {}
    for b in boards:
        by_gen.setdefault(major(str(b['version'])), []).append(b)
    # 缺代的机型从最近一代继承，标注来源
    for m in REGISTRY['chain']:
        g = int(m)
        if g < MIN_MAJOR or g in by_gen or not by_gen:
            continue
        donor = next((x for x in sorted(by_gen, reverse=True) if x < g), None)
        if donor is None:
            donor = min(by_gen)
        b = dict(pick_recommend(by_gen[donor]))
        b.update({'version': str(g), 'vkey': vkey(str(g)),
                  'name': f'MacOS {g} {codename(str(g))}'.strip(),
                  'src': f'继承{donor}', 'inherited': True})
        by_gen[g] = [b]
    out = []
    for g in sorted(by_gen, reverse=True):
        b = dict(pick_recommend(by_gen[g]))
        b['n_models'] = len(by_gen[g])
        b['name'] = re.sub(r'\s*·\s*Mac-.*$', '', b['name']).strip() or b['name']
        out.append(b)
    return out

def choose_board(cfg, filt='', title='机型 Recovery', expand=False):
    boards = (cfg['boards'] if (expand or cfg.get('expand'))
              else collapse_boards(cfg['boards']))
    # 精确找某个 Board-ID 时自动展开全量机型
    if filt.lower().startswith('mac-'):
        boards = cfg['boards']
    vis = []
    for b in boards:
        if not filt:
            vis.append(b)
            continue
        f = filt.lower()
        hay = ' '.join((b['name'].split('·')[0], b['version'], b['src'])).lower()
        if f.startswith('mac-'):
            hay += ' ' + b['board'].lower() + ' ' + b['mlb'].lower()
        if f in hay:
            vis.append(b)
    total = len(cfg['boards'])
    folded = total > len(boards)
    print(f'\n  ---- {title}：{len(vis)} 条 / 共 {total} 机型'
          f'（{cfg["board_stamp"]}）----')
    print(f'  过滤「{filt}」' if filt else
          ('  每代 1 条推荐机型；输入 all 或按 Mac- 过滤可展开全量' if folded
           else '  全量机型'))
    for i, b in enumerate(vis, 1):
        n = f'  ({b["n_models"]} 机型)' if b.get('n_models') else ''
        tag = (f'<{b["src"]}>' + ('  ⚠继承' if b.get('inherited') else '')
               + ('  真实MLB' if b['mlb'] != MLB_ZERO else ''))
        print(f'  {i:>3}) {b["name"]:<26} {b["board"]:<22} '
              f'{b["os_type"]:<8} {tag}{n}')
    print('   c) 自定义 Board-ID / MLB     q) 返回')
    a = ask('  选择: ')
    if a.lower() == 'q':
        return None
    if a.lower() == 'all':
        return choose_board(cfg, filt=filt, title=title + '·展开', expand=True)
    if a.isdigit() and 1 <= int(a) <= len(vis):
        return dict(vis[int(a) - 1])
    if a.lower() == 'c':
        return {'name': '自定义',
                'board': ask('   Board-ID: ', 'Mac-7BA5B2D9E42DDD94'),
                'mlb': ask(f'   MLB [回车={MLB_ZERO}]: ', MLB_ZERO),
                'os_type': ask('   os_type default/latest [回车=default]: ', 'default')}
    print('  ✗ 无效选择')
    return None

def cmd_install(cfg, *, index=None, filt='', force=False):
    """① 只下载完整安装器 .pkg，不构建"""
    refresh_install(cfg)
    filt, expand = norm_filt(filt, cfg)

    def view(f):
        return collapse_install(filter_install(cfg['items'], f), expand=expand)

    items = view(filt)
    if not items:
        print(f'  ✗ 没有匹配「{filt}」的完整安装器' if filt else '  ✗ 列表为空')
        return 1
    print_install_list(items, filt=filt)
    if index is None:
        i = None
        while i is None:
            a = ask('  选编号 / 过滤词 / all 展开 / q 返回: ')
            if a.lower() == 'q':
                return 0
            if a.lower() == 'all':
                expand = True
                items = view(filt)
                print_install_list(items, filt=filt)
                continue
            if a.isdigit() and 1 <= int(a) <= len(items):
                i = int(a) - 1
                break
            if a.strip():
                # 超出当前列表长度的数字（如 27 / 15 / 11）当作过滤词
                sub = view(a)
                if sub:
                    items = sub
                    print_install_list(items, filt=a)
                    continue
            print('  ✗ 无效编号或过滤词')
    else:
        i = index - 1
    if not (0 <= i < len(items)):
        print('  ✗ 编号超出范围')
        return 1
    it = items[i]
    outdir = Path(cfg['base']) / label(it)
    # 产品 ID 不同时另起目录，避免互相覆盖
    marker = outdir / '.product-id'
    if marker.exists() and marker.read_text(errors='replace').strip() != it['id']:
        outdir = Path(cfg['base']) / f'{label(it)} [{it["id"]}]'
    pkg = outdir / 'InstallAssistant.pkg'
    ver = it.get('version') or f'{item_gen(it)}? (推断)'
    print(f'\n===== INSTALL · {item_name(it)} | {ver} {fmt(it["size"])} =====')
    if pkg.exists() and not force:
        a = ask(f'  已存在 {pkg.name}，强制重下? [y/N] ', 'n').lower()
        force = a == 'y'
    download(it['url'], pkg, force=force)
    try:
        (outdir / '.product-id').write_text(it['id'])
    except OSError:
        pass
    show_artifacts(outdir)
    print('  → 下一步：recovery（可选）→ build（打包 ISO）')
    return 0

def cmd_recovery(cfg, *, index=None, filt=''):
    """② 只下载机型 Recovery，不构建"""
    refresh_boards(cfg)
    filt, ex = norm_filt(filt, cfg)
    vis = cfg['boards'] if ex else collapse_boards(cfg['boards'])
    p = (dict(vis[index - 1]) if index and
         1 <= index <= len(vis) else None) or choose_board(cfg, filt=filt, expand=ex)
    if not p:
        return 1
    guess = re.sub(r'[/\\]', '_', p['name'].split('·')[0].strip()) or 'MacOS Recovery'
    folder = guess                           # 复用同名安装器目录
    if (Path(cfg['base']) / folder).is_dir():
        print(f'  · 检测到已有版本目录，Recovery 将下载到：{folder}/')
    f = ask(f'  版本目录名 [回车={folder}]: ', folder)
    outdir = Path(cfg['base']) / re.sub(r'[/\\]', '_', f)
    print(f'\n===== RECOVERY · {p["name"]} =====')
    print(f'  Board-ID {p["board"]} | MLB {p["mlb"]} | os_type {p["os_type"]}')
    rdir = recovery_files(p['board'], p['mlb'], p['os_type'], outdir)
    show_artifacts(rdir)
    print('  → 下一步：build（把本地 pkg + Recovery 打包成 ISO）')
    return 0

def cmd_build(cfg, *, index=None, mode=None, keep=False, no_recovery=False,
              directory=None):
    """③ 纯本地打包：零联网，扫描已有内容"""
    if directory:
        root = Path(directory).resolve()
        entries = [e for e in scan_local(root.parent)
                   if e['dir'].resolve() == root]
        if not entries:
            entries = [{'dir': root,
                        'pkg': next(iter(sorted(root.glob('*.pkg'))), None),
                        'bs': find_boot(root, 'BaseSystem.dmg'),
                        'chunk': find_boot(root, 'BaseSystem.chunklist'),
                        'artifacts': []}]
    else:
        entries = scan_local(cfg['base'])
    print('\n  ---- BUILD · 扫描本地已有内容（不联网、不下载）----')
    print(f'  根目录：{cfg["base"]}')
    print_local(entries)
    if not entries:
        print('  提示：先跑 install 下 pkg，和/或 recovery 下 BaseSystem.dmg')
        return 1
    if index is None:
        if len(entries) == 1 and not sys.stdin.isatty():
            i = 0                       # 命令行 / 管道：唯一目录直接选中
        else:
            a = ask('  选择要打包的目录编号: ')
            i = int(a) - 1 if a.isdigit() and 1 <= int(a) <= len(entries) else None
    else:
        i = index - 1
    if i is None or not (0 <= i < len(entries)):
        print('  ✗ 无效编号')
        return 1
    e = entries[i]
    print(f'\n  ---- {e["dir"].name} ----')
    print(f'   安装器 pkg : {e["pkg"].name if e["pkg"] else "（无）"}')
    print(f'   机型 Recovery: {"有 " + str(e["bs"]) if e["bs"] else "（无）"}')
    if e['artifacts']:
        print(f'   已有产物   : {", ".join(x.name for x in e["artifacts"])}')
    if not e['pkg'] and not e['bs']:
        print('  ✗ 该目录没有 pkg 也没有 BaseSystem.dmg')
        return 1
    m = mode or ask(f'  模式 both/iso/raw [回车={cfg["mode"]}]: ', cfg['mode'])
    if m not in ('both', 'iso', 'raw'):
        print('  ✗ 模式只能是 both / iso / raw')
        return 1
    use_rec = not no_recovery
    if e['pkg'] and e['bs'] and not no_recovery:
        a = ask('  同时发现本地 pkg 与机型 Recovery，用 Recovery 覆盖 boot 文件? [Y/n] ', 'y')
        use_rec = a.lower() != 'n'
    k = keep or ask('  保留解包中间目录（排查用）? [y/N] ', 'n').lower() == 'y'
    print(f'\n===== BUILD · {e["dir"].name} · {m} =====')
    build_from_local(e, m, keep=k, use_recovery=use_rec)
    show_artifacts(e['dir'])
    return 0

def cmd_list(cfg, *, filt=''):
    refresh_install(cfg)
    filt, ex = norm_filt(filt, cfg)
    items = collapse_install(filter_install(cfg['items'], filt), expand=ex)
    print_install_list(items, filt=filt)
    return 0 if items else 1

def settings(cfg):
    b = ask(f'  工作目录 [回车保持 {cfg["base"]}]: ')
    if b:
        p = Path(b).expanduser()
        p.mkdir(parents=True, exist_ok=True)
        cfg['base'] = str(p.resolve())
    m = ask(f'  默认模式 both/iso/raw [回车保持 {cfg["mode"]}]: ')
    if m in ('both', 'iso', 'raw'):
        cfg['mode'] = m
    c = ask('  自定义 sucatalog URL/本地文件（多个空格分隔；空=自动探测）: ')
    ix = ask('  在线目录清单 URL（每行一个 catalog，空=不用）: ')
    bs = ask('  机型列表 URL（多个空格分隔；空=用 3 个上游源）: ')
    sd = ask(f'  探测 seed/beta 目录 [回车保持 {"是" if cfg["seed"] else "否"}]: ').lower()
    if sd in ('y', 'yes', 'n', 'no'):
        cfg['seed'] = sd in ('y', 'yes')
    ms = ask(f'  最小体积 MB，0=连小包也列 [回车保持 '
             f'{cfg["min_size"] // 1024 // 1024}]: ')
    if ms.isdigit():
        cfg['min_size'] = int(ms) * 1024 * 1024
    srcs = [x for x in re.split(r'[\s,]+', c) if x]
    if ix:
        srcs += load_catalog_index(ix)
    cfg['catalog'] = list(dict.fromkeys(srcs)) or \
        catalog_candidates(include_seed=cfg['seed'])
    cfg['board_sources'] = [x for x in re.split(r'[\s,]+', bs) if x] or \
        list(BOARD_SOURCES)
    print(f'  ✓ 已更新（{len(cfg["catalog"])} 个安装器目录 / '
          f'{len(cfg["board_sources"])} 个机型源）')

def menu(cfg):
    print('============ macOS 镜像工坊 ============')
    print('  1 INSTALL 下 pkg  |  2 RECOVERY 下 BaseSystem  |  '
          '3 BUILD 本地打包 ISO（零联网）')
    print(f'  {MIN_MAJOR} → 最新 · 纯网络 · 零缓存 · 失败重试 '
          f'{NET_RETRIES} 次即退出 · 列表默认折叠（输入 all 展开）')
    while True:
        keys = sorted(REGISTRY['gens'], reverse=True)[:4]
        gens = ' → '.join(f'{m} {REGISTRY["gens"][m]["name"] or codename(str(m))}'
                          for m in keys) or '未获取'
        print(f'\n  {cfg["base"]} | 模式 {cfg["mode"]} | {gens}'
              f'（{REGISTRY["stamp"]}）')
        print(f'  INSTALL {cfg["stamp"]} · RECOVERY {cfg["board_stamp"]}')
        print('  1 INSTALL   2 RECOVERY   3 BUILD   4 列表   '
              '5 设置   0 退出    （可带过滤词：1 27 / 2 tahoe / 4 15）')
        parts = ask('  > ').lower().split(None, 1)
        c = parts[0] if parts else ''
        arg = parts[1].strip() if len(parts) > 1 else ''
        try:
            if c in ('q', 'quit', 'exit', '0'):
                print(f'  再见。产物都在：{cfg["base"]}')
                return 0
            elif c == '1':
                cmd_install(cfg, filt=arg)
            elif c == '2':
                cmd_recovery(cfg, filt=arg)
            elif c == '3':
                cmd_build(cfg)
            elif c == '4':
                cmd_list(cfg, filt=arg)
            elif c == '5':
                settings(cfg)
            else:
                print('  ✗ 未知命令')
        except KeyboardInterrupt:
            print('\n  ⚠️  已取消（下载中断会保留 .part，重跑自动续传）')
        except EOFError:
            print('\n  输入结束，退出')
            return 0
        except Exception as e:
            print(f'  ✗ {e}', file=sys.stderr)
        if sys.stdin.isatty():
            ask('  按回车继续… ')

def build_cfg(a, *, defer=False):
    """defer=True：menu / build 启动时不生成 catalog 候选，不联网"""
    own = [u for x in a.board_source for u in re.split(r'[\s,]+', x) if u]
    extra = [u for x in a.board_index for u in re.split(r'[\s,]+', x) if u]
    srcs = list(a.catalog)
    if not srcs and not defer:
        srcs = catalog_candidates(include_seed=not a.no_seed)
    if a.catalog_index:
        srcs += load_catalog_index(a.catalog_index)
    return {
        'base': str(Path(a.base).resolve()), 'mode': a.mode, 'keep': a.keep,
        'catalog': list(dict.fromkeys(srcs)),
        'board_sources': list(dict.fromkeys(
            own if own else list(BOARD_SOURCES) + extra)),
        'seed': not a.no_seed, 'verbose': not a.quiet,
        'min_size': a.min_size * 1024 * 1024,
        'expand': a.all_products,
        'auto_catalog': not (a.catalog or a.catalog_index),
        'items': [], 'stamp': '未获取', 'boards': [], 'board_stamp': '未获取',
    }

def main():
    global UA, INDEX_SOURCE
    ap = argparse.ArgumentParser(description='macOS 镜像工坊：三路径分开')
    ap.add_argument('command', nargs='?',
                    choices=('install', 'recovery', 'build', 'list', 'menu'),
                    help='install 下pkg / recovery 下BaseSystem / build 本地打包ISO / list / menu')
    for name, kw in (
        ('--base',        dict(default=os.getcwd(), help='产物根目录')),
        ('--mode',        dict(choices=('both', 'iso', 'raw'), default='both')),
        ('--index',       dict(type=int, help='非交互选第 N 条')),
        ('--filter',      dict(default='', help='27 / beta / 15 / tahoe / Mac-xxx；all 展开')),
        ('--min-size',    dict(type=int, default=500, metavar='MB', help='安装器最小体积 MB')),
        ('--all',         dict(dest='all_products', action='store_true', help='展开全部变体与机型')),
        ('--directory',   dict(help='build：指定本地目录')),
        ('--force',       dict(action='store_true', help='install：已存在也重下')),
        ('--no-recovery', dict(action='store_true', help='build：忽略本地 Recovery')),
        ('--keep',        dict(action='store_true', help='build：保留中间目录')),
        ('--catalog',     dict(action='append', default=[], help='自定义 sucatalog，可重复')),
        ('--catalog-index', dict(help='在线目录清单 URL')),
        ('--board-index', dict(action='append', default=[], help='追加机型源，可重复')),
        ('--board-source', dict(action='append', default=[], help='替换机型源，可重复')),
        ('--index-source', dict(help='网络地址索引源码 URL')),
        ('--no-seed',     dict(action='store_true', help='不探测 seed/beta')),
        ('--ua',          dict(default=DEFAULT_UA, help='自定义 User-Agent')),
        ('--quiet',       dict(action='store_true', help='少打印诊断')),
        ('--list-sources', dict(action='store_true', help='打印会用到的 URL 后退出')),
    ):
        ap.add_argument(name, **kw)
    a = ap.parse_args()
    UA = a.ua
    INDEX_SOURCE = a.index_source

    cmd = a.command or 'menu'
    cfg = build_cfg(a, defer=(cmd in ('menu', 'build') and not a.list_sources))
    if a.list_sources:
        if not cfg['catalog'] and cfg['auto_catalog']:
            cfg['catalog'] = catalog_candidates(include_seed=not a.no_seed)
        print('# 安装器目录（sucatalog）')
        for s in cfg['catalog']:
            print(s)
        print('# 机型 Recovery 列表')
        for s in cfg['board_sources']:
            print(s)
        return 0
    try:
        if cmd == 'build':
            # BUILD 不联网
            return cmd_build(cfg, index=a.index, mode=a.mode, keep=a.keep,
                             no_recovery=a.no_recovery, directory=a.directory)
        if cmd == 'menu':
            return menu(cfg)
        if cmd == 'install':
            return cmd_install(cfg, index=a.index, filt=a.filter, force=a.force)
        if cmd == 'recovery':
            return cmd_recovery(cfg, index=a.index, filt=a.filter)
        if cmd == 'list':
            return cmd_list(cfg, filt=a.filter)
    except Exception as e:
        sys.stdout.flush()
        print(f'\n  ✗ {e}', file=sys.stderr, flush=True)
        if cmd == 'build':
            print('    · 可加 --keep 保留解包中间目录排查', file=sys.stderr,
                  flush=True)
        return 1
    return 0

if __name__ == '__main__':
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print('\n⚠️  已取消')
        sys.exit(130)
