# -*- coding: utf-8 -*-
"""把 MJPEG AVI + WAV（PCM）合并成一个带音轨的 AVI。

背景（2026-11-29）：录像由预览进程写 MJPEG AVI，声音由 GUI 的 arecord 写成
同名 .aud（WAV 数据）。为了"一个文件就能带走声音"，录像停止后由 GUI 调这里：

  * mux_avi_pcm(avi, wav, out)      -> 生成视频流(MJPG)+音频流(PCM)的 AVI
  * extract_audio_wav(avi, wav)     -> 从合并后的 AVI 里抽出音轨（相册播放用）

约束：板上只有 Python 标准库；大文件用流式复制，不整段读进内存。
输出 AVI 不写 idx1（VLC/ffmpeg 能顺序识别；设备播放器也不需要）。
"""
import os
import struct

_AUD_RATE = 16000
_AUD_CH = 1
_AUD_BITS = 16


def _rd32(b, o):
    return struct.unpack_from("<I", b, o)[0]


def _wr32(b, o, v):
    struct.pack_into("<I", b, o, v & 0xFFFFFFFF)


def _parse_avi(f, fsz):
    """扫描顶层/头部，返回 (audio_fmt, microsec, w, h, video_chunks, audio_chunks)。

    video_chunks / audio_chunks = [(offset, size)]（文件内偏移，指向数据区）。
    """
    audio_fmt = None
    microsec = 40000
    vw = vh = 0
    video = []
    audio = []
    pos = 12
    while pos + 8 <= fsz:
        f.seek(pos)
        hdr = f.read(8)
        if len(hdr) < 8:
            break
        cid = hdr[:4]
        sz = _rd32(hdr, 4)
        if cid == b"LIST":
            typ = f.read(4)
            if typ == b"hdrl":
                # 解析 avih / strl
                end = pos + 8 + sz
                p = pos + 12
                while p + 8 <= end:
                    f.seek(p)
                    h2 = f.read(8)
                    if len(h2) < 8:
                        break
                    c2 = h2[:4]
                    s2 = _rd32(h2, 4)
                    if c2 == b"avih":
                        f.seek(p + 8)
                        d = f.read(56)
                        if len(d) >= 56:
                            microsec = _rd32(d, 0) or 40000
                            vw = _rd32(d, 32)
                            vh = _rd32(d, 36)
                    elif c2 == b"LIST":
                        f.seek(p + 8)
                        t2 = f.read(4)
                        if t2 == b"strl":
                            q = p + 12
                            send = p + 8 + s2
                            while q + 8 <= send:
                                f.seek(q)
                                h3 = f.read(8)
                                if len(h3) < 8:
                                    break
                                c3 = h3[:4]
                                s3 = _rd32(h3, 4)
                                if c3 == b"strh":
                                    f.seek(q + 8)
                                    sh = f.read(56)
                                    if len(sh) >= 20 and sh[:4] == b"auds":
                                        pass
                                elif c3 == b"strf":
                                    f.seek(q + 8)
                                    sf = f.read(s3)
                                    if len(sf) >= 16 and sf[:2] == b"\x01\x00":
                                        rate = _rd32(sf, 4)
                                        ch = struct.unpack_from("<H", sf, 2)[0]
                                        bits = struct.unpack_from("<H", sf, 14)[0]
                                        if rate > 0:
                                            audio_fmt = {"rate": rate, "ch": ch, "bits": bits}
                                q += 8 + s3 + (s3 & 1)
                    p += 8 + s2 + (s2 & 1)
            elif typ == b"movi":
                movi_end = pos + 8 + sz
                p = pos + 12
                while p + 8 <= movi_end:
                    f.seek(p)
                    h2 = f.read(8)
                    if len(h2) < 8:
                        break
                    c2 = h2[:4]
                    s2 = _rd32(h2, 4)
                    if len(c2) == 4 and c2[:2] == b"00" and c2[2:4] == b"dc":
                        video.append((p + 8, s2))
                    elif len(c2) == 4 and c2[:2] == b"01" and c2[2:4] == b"wb":
                        audio.append((p + 8, s2))
                    p += 8 + s2 + (s2 & 1)
            pos += 8 + sz + (sz & 1)
        else:
            pos += 8 + sz + (sz & 1)
    return audio_fmt, microsec, vw, vh, video, audio


def _wav_info(path):
    """只解析 WAV 头，返回 (data_off, data_size, rate, ch, bits)。

    不把 PCM 读进内存：长录像的声音可达几十 MB，64MB 板子扛不住。
    """
    with open(path, "rb") as f:
        hdr = f.read(12)
        if len(hdr) < 12 or hdr[:4] != b"RIFF" or hdr[8:12] != b"WAVE":
            raise ValueError("not wav")
        rate, ch, bits = _AUD_RATE, _AUD_CH, _AUD_BITS
        data_off = data_size = None
        while True:
            h = f.read(8)
            if len(h) < 8:
                break
            cid, sz = h[:4], _rd32(h, 4)
            if cid == b"fmt ":
                d = f.read(sz)
                if len(d) >= 16:
                    ch = struct.unpack_from("<H", d, 2)[0]
                    rate = _rd32(d, 4)
                    bits = struct.unpack_from("<H", d, 14)[0]
            elif cid == b"data":
                data_off = f.tell()
                data_size = sz
                break
            else:
                f.seek(sz + (sz & 1), os.SEEK_CUR)
    if data_off is None:
        raise ValueError("no data chunk")
    return data_off, data_size, rate or _AUD_RATE, ch or _AUD_CH, bits or _AUD_BITS


def _build_header(microsec, vw, vh, frames, rate, ch, bits, pcm_len):
    block = max(1, (bits // 8) * ch)
    avih = bytearray(56)
    _wr32(avih, 0, microsec)
    _wr32(avih, 4, max(1, (vw * vh * 3) // max(1, microsec // 1000)))
    _wr32(avih, 8, 0)
    _wr32(avih, 12, 0)
    _wr32(avih, 16, frames)
    _wr32(avih, 20, 0)
    _wr32(avih, 24, 2)                       # streams
    _wr32(avih, 28, vw * vh * 3)
    _wr32(avih, 32, vw)
    _wr32(avih, 36, vh)
    # video strh / strf
    vstrh = bytearray(56)
    vstrh[0:4] = b"vids"
    vstrh[4:8] = b"MJPG"
    _wr32(vstrh, 8, 0)
    _wr32(vstrh, 12, 0)
    _wr32(vstrh, 16, 0)
    _wr32(vstrh, 20, 1)                      # scale
    _wr32(vstrh, 24, max(1, int(round(1e6 / microsec))))  # rate
    _wr32(vstrh, 28, 0)
    _wr32(vstrh, 32, frames)                 # length
    _wr32(vstrh, 36, vw * vh * 3)
    _wr32(vstrh, 40, 0xFFFFFFFF)
    _wr32(vstrh, 44, 0)
    _wr32(vstrh, 48, 0)
    _wr32(vstrh, 52, (vw & 0xFFFF) | ((vh & 0xFFFF) << 16))
    vstrf = bytearray(40)
    _wr32(vstrf, 0, 40)
    _wr32(vstrf, 4, vw)
    _wr32(vstrf, 8, vh)
    struct.pack_into("<H", vstrf, 12, 1)
    struct.pack_into("<H", vstrf, 14, 24)
    vstrf[16:20] = b"MJPG"
    _wr32(vstrf, 20, vw * vh * 3)
    # audio strh / strf
    astrh = bytearray(56)
    astrh[0:4] = b"auds"
    _wr32(astrh, 8, 0)
    _wr32(astrh, 20, block)                  # scale = block align
    _wr32(astrh, 24, rate * block)           # rate = bytes/sec
    _wr32(astrh, 32, pcm_len // block)       # length = samples
    _wr32(astrh, 36, 4096)
    _wr32(astrh, 40, 0xFFFFFFFF)
    _wr32(astrh, 44, block)                  # sample size
    astrf = bytearray(18)
    struct.pack_into("<H", astrf, 0, 1)      # PCM
    struct.pack_into("<H", astrf, 2, ch)
    _wr32(astrf, 4, rate)
    _wr32(astrf, 8, rate * block)
    struct.pack_into("<H", astrf, 12, block)
    struct.pack_into("<H", astrf, 14, bits)
    struct.pack_into("<H", astrf, 16, 0)

    def list_chunk(typ, payload):
        b = bytearray(12)
        b[0:4] = b"LIST"
        b[8:12] = typ
        body = payload
        _wr32(b, 4, 4 + len(body))
        return bytes(b) + body

    vstrl = list_chunk(b"strl", bytes(8 + 56) + b"" ) if False else None
    # 直接拼 strl
    def strl(strh, strf):
        body = bytearray()
        body += b"strh" + struct.pack("<I", len(strh)) + bytes(strh)
        body += b"strf" + struct.pack("<I", len(strf)) + bytes(strf)
        return list_chunk(b"strl", bytes(body))

    hdrl_body = b"avih" + struct.pack("<I", 56) + bytes(avih) + strl(vstrh, vstrf) + strl(astrh, astrf)
    hdrl = list_chunk(b"hdrl", hdrl_body)
    # RIFF
    head = bytearray()
    head += b"RIFF" + struct.pack("<I", 0) + b"AVI "
    head += hdrl
    movi_at = len(head)
    head += b"LIST" + struct.pack("<I", 0) + b"movi"
    return bytes(head), movi_at


def mux_avi_pcm(avi_path, wav_path, out_path):
    """把 avi + .aud 合并成单文件（视频流 + PCM 音频流）。返回 True/False。

    音频是**边读边写**的（不把整段 PCM 驻留内存），适合长录像。
    """
    try:
        data_off, data_size, rate, ch, bits = _wav_info(wav_path)
    except (ValueError, OSError, IOError):
        return False
    block = max(1, (bits // 8) * ch)
    if data_size < block:
        return False
    tmp = out_path + ".tmp"
    try:
        fsz = os.path.getsize(avi_path)
        with open(avi_path, "rb") as src, open(wav_path, "rb") as wsrc:
            _, microsec, vw, vh, video, _ = _parse_avi(src, fsz)
            if not video or vw <= 0 or vh <= 0:
                return False
            frames = len(video)
            head, movi_at = _build_header(microsec, vw, vh, frames, rate, ch, bits, data_size)
            bytes_per_frame = max(block, int(round(rate * block * (microsec / 1e6))))
            audio_pos = 0
            movi_data = 0
            with open(tmp, "wb") as dst:
                dst.write(head)
                for (off, size) in video:
                    src.seek(off - 8)
                    chdr = src.read(8)
                    src.seek(off)
                    data = src.read(size)
                    dst.write(chdr)
                    dst.write(data)
                    if size & 1:
                        dst.write(b"\x00")
                    movi_data += 8 + size + (size & 1)
                    take = min(bytes_per_frame, data_size - audio_pos)
                    if take > 0:
                        take -= take % block
                        if take > 0:
                            wsrc.seek(data_off + audio_pos)
                            chunk = wsrc.read(take)
                            if not chunk:
                                chunk = b""
                            n = len(chunk) - (len(chunk) % block)
                            chunk = chunk[:n]
                            dst.write(b"01wb" + struct.pack("<I", len(chunk)) + chunk)
                            if len(chunk) & 1:
                                dst.write(b"\x00")
                            movi_data += 8 + len(chunk) + (len(chunk) & 1)
                            audio_pos += len(chunk)
                rest = data_size - audio_pos
                if rest > 0:
                    rest -= rest % block
                    if rest > 0:
                        wsrc.seek(data_off + audio_pos)
                        chunk = wsrc.read(rest)
                        n = len(chunk) - (len(chunk) % block)
                        chunk = chunk[:n]
                        dst.write(b"01wb" + struct.pack("<I", len(chunk)) + chunk)
                        if len(chunk) & 1:
                            dst.write(b"\x00")
                        movi_data += 8 + len(chunk) + (len(chunk) & 1)
                end = dst.tell()
                dst.seek(movi_at + 4)
                dst.write(struct.pack("<I", 4 + movi_data))
                dst.seek(4)
                dst.write(struct.pack("<I", end - 8))
                dst.seek(0, os.SEEK_END)
        os.replace(tmp, out_path)
        return True
    except (OSError, IOError, ValueError, struct.error):
        try:
            os.unlink(tmp)
        except OSError:
            pass
        return False



def extract_audio_wav(avi_path, wav_path):
    """从合并后的 AVI 抽出 PCM 音轨写成 WAV；没有音轨返回 False。"""
    try:
        fsz = os.path.getsize(avi_path)
        with open(avi_path, "rb") as f:
            fmt, _, _, _, _, audio = _parse_avi(f, fsz)
            if not fmt or not audio:
                return False
            rate = int(fmt.get("rate", _AUD_RATE))
            ch = int(fmt.get("ch", _AUD_CH))
            bits = int(fmt.get("bits", _AUD_BITS))
            block = max(1, (bits // 8) * ch)
            total = 0
            for off, size in audio:
                total += size
            data_off = 44
            with open(wav_path, "wb") as w:
                w.write(b"RIFF" + struct.pack("<I", 36 + total) + b"WAVE")
                w.write(b"fmt " + struct.pack("<IHHIIHH", 16, 1, ch, rate,
                                              rate * block, block, bits))
                w.write(b"data" + struct.pack("<I", total))
                for off, size in audio:
                    f.seek(off)
                    left = size
                    while left > 0:
                        buf = f.read(min(262144, left))
                        if not buf:
                            break
                        w.write(buf)
                        left -= len(buf)
        return True
    except (OSError, IOError, ValueError, struct.error):
        return False
