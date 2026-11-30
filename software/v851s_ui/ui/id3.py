# -*- coding: utf-8 -*-
"""ID3 标签读取（纯 stdlib，只取歌名/歌手，读失败返回空）。

为什么自己写：板上没有 mutagen 之类的库；而音乐列表要显示"歌名/歌手"而不是文件名，
ID3v1（文件尾 128 字节）和 ID3v2（文件头 TIT2/TPE1 帧）解析都很小，够用就行。
"""
import os

# ID3v2 文本帧的编码字节 -> Python 编码
_ENC = {0: "latin-1", 1: "utf-16", 2: "utf-16-be", 3: "utf-8"}
# 想读的帧：TIT2=歌名，TPE1=歌手（v2.2 用 TT2/TP1）
_WANT = {b"TIT2": "title", b"TPE1": "artist", b"TT2": "title", b"TP1": "artist"}


def _decode_text(raw):
    """ID3v2 文本帧数据 -> str（自动处理编码字节与结尾 NUL）。"""
    if not raw:
        return ""
    enc = raw[0]
    body = raw[1:]
    codec = _ENC.get(enc)
    if codec is None:
        return ""
    try:
        txt = body.decode(codec, "replace")
    except (LookupError, UnicodeDecodeError):
        return ""
    return txt.strip("\x00 \t\r\n")


def _v2_syncsafe(b):
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _read_v2(f):
    """读 ID3v2 头与帧（最多读 256KB）。返回 dict。"""
    out = {}
    head = f.read(10)
    if len(head) < 10 or head[:3] != b"ID3":
        return out
    major = head[3]
    size = _v2_syncsafe(head[6:10])
    if size <= 0 or size > 2 * 1024 * 1024:
        return out
    data = f.read(min(size, 256 * 1024))
    pos = 0
    n = len(data)
    if major >= 3:
        while pos + 10 <= n:
            fid = data[pos:pos + 4]
            if not fid.strip(b"\x00"):
                break
            if major == 4:
                fsz = _v2_syncsafe(data[pos + 4:pos + 8])
            else:
                fsz = int.from_bytes(data[pos + 4:pos + 8], "big")
            if fsz <= 0 or pos + 10 + fsz > n:
                break
            key = _WANT.get(fid)
            if key and key not in out:
                out[key] = _decode_text(data[pos + 10:pos + 10 + fsz])
            pos += 10 + fsz
    else:  # ID3v2.2：3 字节帧头
        while pos + 6 <= n:
            fid = data[pos:pos + 3]
            if not fid.strip(b"\x00"):
                break
            fsz = int.from_bytes(data[pos + 3:pos + 6], "big")
            if fsz <= 0 or pos + 6 + fsz > n:
                break
            key = _WANT.get(fid)
            if key and key not in out:
                out[key] = _decode_text(data[pos + 6:pos + 6 + fsz])
            pos += 6 + fsz
    return out


def _read_v1(f):
    """ID3v1：文件最后 128 字节 'TAG'。返回 dict。"""
    out = {}
    try:
        f.seek(0, 2)
        if f.tell() < 128:
            return out
        f.seek(-128, 2)
        tag = f.read(128)
    except (OSError, IOError):
        return out
    if len(tag) < 128 or tag[:3] != b"TAG":
        return out
    try:
        title = tag[3:33].split(b"\x00", 1)[0].decode("latin-1", "ignore").strip()
        artist = tag[33:63].split(b"\x00", 1)[0].decode("latin-1", "ignore").strip()
    except Exception:
        return out
    if title:
        out["title"] = title
    if artist:
        out["artist"] = artist
    return out


def read_tags(path):
    """读 mp3 的 (title, artist)；读不到返回 ("", "")。"""
    title = artist = ""
    try:
        with open(path, "rb") as f:
            d = _read_v2(f)
            title = d.get("title", "") or ""
            artist = d.get("artist", "") or ""
            if not title:
                d1 = _read_v1(f)
                title = d1.get("title", "") or title
                artist = d1.get("artist", "") or artist
    except (OSError, IOError):
        return "", ""
    # ID3 文本里偶尔带 NUL 或控制字符，清一下
    title = "".join(c for c in title if ord(c) >= 0x20)[:60]
    artist = "".join(c for c in artist if ord(c) >= 0x20)[:60]
    return title, artist
