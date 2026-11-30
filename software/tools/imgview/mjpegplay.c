/* mjpegplay - V851s MJPEG 播放器（无声）
 * 支持 MJPEG AVI 与 MJPEG-in-MP4（sample_recorder 录像产物，sample entry=mjpa）。
 * 全屏循环播放；GUI 用 kill 停止。内存只留一帧 RGB（≤~1.2MP*3B）。
 * 2026-11-27：绘制改成"每行拼一个 BGRA 缓冲再 memcpy 到 fb"（实测 25fps）。
 * 2026-11-28：增加 MP4(mjpa) 容器解析，用于回放设备自己录的 MJPEG 视频。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/ioctl.h>
#include <linux/fb.h>
#include <jpeglib.h>

typedef struct { long off; int size; } FRAME;
static unsigned char *fbp = NULL;
static int fbw = 480, fbh = 800, fbstride = 0;
static int vx = 0, vy = 0, vw = 480, vh = 800;

static long rd32le(const unsigned char *p) {
    return (long)(p[0] | (p[1] << 8) | (p[2] << 16) | ((long)p[3] << 24));
}

/* 底部进度条：少量字节直接写 fb（不经过 JPEG 缓冲），几乎不占 CPU。
   颜色按 BGRA 字节写：黑底 + 橙色已播部分。 */
static void draw_progress(int idx, int total)
{
    if (!fbp || vw <= 0 || vh <= 0 || total <= 0) return;
    int bh = (vh >= 300) ? 8 : 5;
    int y0 = vy + vh - bh;
    if (y0 < vy) return;
    int filled = (int)(((long long)vw * idx) / total);
    for (int y = y0; y < vy + vh; y++) {
        unsigned char *row = fbp + (size_t)y * fbstride + (size_t)vx * 4;
        for (int x = 0; x < vw; x++) {
            if (x < filled) { row[x*4+0] = 0x1e; row[x*4+1] = 0x69; row[x*4+2] = 0xff; row[x*4+3] = 0xff; }
            else            { row[x*4+0] = 0x00; row[x*4+1] = 0x00; row[x*4+2] = 0x00; row[x*4+3] = 0xff; }
        }
    }
}

static int draw_frame(const unsigned char *buf, int len) {
    struct jpeg_decompress_struct cinfo;
    struct jpeg_error_mgr jerr;
    cinfo.err = jpeg_std_error(&jerr);
    jpeg_create_decompress(&cinfo);
    jpeg_mem_src(&cinfo, (unsigned char *)buf, len);
    if (jpeg_read_header(&cinfo, TRUE) != JPEG_HEADER_OK) { jpeg_destroy_decompress(&cinfo); return -1; }
    cinfo.out_color_space = JCS_RGB;
    /* DCT 缩放：解码宽度至少是显示宽度的 0.6 倍即可（再靠最近邻放大），
       大帧能省 2~4 倍解码时间；480 宽以内不缩。 */
    int div = 1;
    while (div < 8 && (double)cinfo.image_width / (div * 2) >= vw * 0.6) div *= 2;
    if (div > 1) { cinfo.scale_num = 1; cinfo.scale_denom = div; }
    if (jpeg_start_decompress(&cinfo) != TRUE) { jpeg_destroy_decompress(&cinfo); return -1; }
    int w = cinfo.output_width, h = cinfo.output_height;
    int dw = vw, dh = (int)((double)h * vw / w);
    if (dh > vh) { dh = vh; dw = (int)((double)w * vh / h); }
    int ox = (vw - dw) / 2, oy = (vh - dh) / 2;
    unsigned char *row = malloc((size_t)w * 3);
    unsigned char *out = malloc((size_t)dw * 4);
    int *xmap = malloc(sizeof(int) * (dw > 0 ? dw : 1));
    if (!row || !out || !xmap) { free(row); free(out); free(xmap); jpeg_destroy_decompress(&cinfo); return -1; }
    for (int xx = 0; xx < dw; xx++) xmap[xx] = (int)((long long)xx * w / dw);
    for (int yy = 0; yy < dh; yy++) {
        int sy = (int)((long long)yy * h / dh);
        while ((int)cinfo.output_scanline <= sy) {
            JSAMPROW rows[1] = { row };
            if (jpeg_read_scanlines(&cinfo, rows, 1) != 1) break;
        }
        for (int xx = 0; xx < dw; xx++) {
            unsigned char *p = row + (size_t)xmap[xx] * 3;
            out[xx * 4 + 0] = p[2];
            out[xx * 4 + 1] = p[1];
            out[xx * 4 + 2] = p[0];
            out[xx * 4 + 3] = 255;
        }
        memcpy(fbp + (size_t)(vy + oy + yy) * fbstride + (size_t)(vx + ox) * 4,
               out, (size_t)dw * 4);
    }
    free(xmap);
    while ((int)cinfo.output_scanline < cinfo.output_height) {
        JSAMPROW rows[1] = { row };
        if (jpeg_read_scanlines(&cinfo, rows, 1) != 1) break;
    }
    free(row); free(out);
    jpeg_finish_decompress(&cinfo);
    jpeg_destroy_decompress(&cinfo);
    return 0;
}

/* ---------- MP4(MJPEG) 解析 ---------- */
static unsigned int rd32be(const unsigned char *p) {
    return ((unsigned)p[0] << 24) | ((unsigned)p[1] << 16) | ((unsigned)p[2] << 8) | p[3];
}
static unsigned long long rd64be(const unsigned char *p) {
    return ((unsigned long long)rd32be(p) << 32) | rd32be(p + 4);
}
/* 返回 box 总大小（含头）；越界返回 -1 */
static long box_size(const unsigned char *d, long off, long end) {
    if (off + 8 > end) return -1;
    long sz = (long)rd32be(d + off);
    if (sz == 1) {
        if (off + 16 > end) return -1;
        unsigned long long s64 = rd64be(d + off + 8);
        if (s64 > (unsigned long long)(end - off)) return -1;
        return (long)s64;
    }
    if (sz == 0) return end - off;
    if (sz < 8 || off + sz > end) return -1;
    return sz;
}
/* 在 [start,end) 的子 box 里找 type，返回 box 头偏移；找不到 -1 */
static long find_child(const unsigned char *d, long start, long end, const char *type) {
    long i = start;
    while (i + 8 <= end) {
        long sz = box_size(d, i, end);
        if (sz < 0) return -1;
        if (!memcmp(d + i + 4, type, 4)) return i;
        i += sz;
    }
    return -1;
}

typedef struct { long off; int size; } MFRAME;

/* 解析 MJPEG-in-MP4：返回帧数；*frames / *dur_us 由调用者 free */
static int parse_mp4(const unsigned char *d, long fsz, MFRAME **frames_out,
                     long long **dur_out, double *fps_out) {
    long moov = find_child(d, 0, fsz, "moov");
    if (moov < 0) return -1;
    long moov_end = moov + box_size(d, moov, fsz);
    if (moov_end > fsz || moov_end < 0) return -1;
    long trak = moov + 8;
    while (trak + 8 <= moov_end) {
        long tsz = box_size(d, trak, moov_end);
        if (tsz < 0) break;
        if (!memcmp(d + trak + 4, "trak", 4)) {
            long mdia = find_child(d, trak + 8, trak + tsz, "mdia");
            if (mdia >= 0) {
                long msz = box_size(d, mdia, trak + tsz);
                long minf = find_child(d, mdia + 8, mdia + msz, "minf");
                if (minf >= 0) {
                    long nsz = box_size(d, minf, mdia + msz);
                    long stbl = find_child(d, minf + 8, minf + nsz, "stbl");
                    if (stbl >= 0) {
                        long ssz = box_size(d, stbl, minf + nsz);
                        long send = stbl + ssz;
                        long stsd = find_child(d, stbl + 8, send, "stsd");
                        int is_mjpeg = 0;
                        if (stsd >= 0 && stsd + 28 <= send) {
                            unsigned char *fcc = (unsigned char *)d + stsd + 20;
                            if (!memcmp(fcc, "mjpa", 4) || !memcmp(fcc, "jpeg", 4)
                                    || !memcmp(fcc, "mjpg", 4) || !memcmp(fcc, "mjpeg", 4))
                                is_mjpeg = 1;
                        }
                        if (!is_mjpeg) goto next_trak;
                        long stsz = find_child(d, stbl + 8, send, "stsz");
                        if (stsz < 0) goto next_trak;
                        unsigned int ssz_fixed = rd32be(d + stsz + 12);
                        unsigned int cnt = rd32be(d + stsz + 16);
                        if (cnt == 0 || cnt > 20000) goto next_trak;
                        unsigned int *sizes = malloc(sizeof(unsigned int) * cnt);
                        if (!sizes) goto next_trak;
                        if (ssz_fixed) {
                            for (unsigned int i = 0; i < cnt; i++) sizes[i] = ssz_fixed;
                        } else {
                            if (stsz + 20 + (long)cnt * 4 > send) { free(sizes); goto next_trak; }
                            for (unsigned int i = 0; i < cnt; i++)
                                sizes[i] = rd32be(d + stsz + 20 + i * 4);
                        }
                        long stco = find_child(d, stbl + 8, send, "stco");
                        long co64 = find_child(d, stbl + 8, send, "co64");
                        unsigned int chunks = 0;
                        unsigned long long *offs = NULL;
                        if (stco >= 0) {
                            chunks = rd32be(d + stco + 12);
                            if (stco + 16 + (long)chunks * 4 > send) chunks = 0;
                            else {
                                offs = malloc(sizeof(unsigned long long) * chunks);
                                for (unsigned int i = 0; i < chunks; i++)
                                    offs[i] = rd32be(d + stco + 16 + i * 4);
                            }
                        } else if (co64 >= 0) {
                            chunks = rd32be(d + co64 + 12);
                            if (co64 + 16 + (long)chunks * 8 > send) chunks = 0;
                            else {
                                offs = malloc(sizeof(unsigned long long) * chunks);
                                for (unsigned int i = 0; i < chunks; i++)
                                    offs[i] = rd64be(d + co64 + 16 + i * 8);
                            }
                        }
                        long stsc = find_child(d, stbl + 8, send, "stsc");
                        if (!offs || stsc < 0) { free(sizes); free(offs); goto next_trak; }
                        unsigned int sc_cnt = rd32be(d + stsc + 12);
                        if (stsc + 16 + (long)sc_cnt * 12 > send || sc_cnt == 0) {
                            free(sizes); free(offs); goto next_trak;
                        }
                        MFRAME *fr = malloc(sizeof(MFRAME) * cnt);
                        long long *dur = malloc(sizeof(long long) * cnt);
                        if (!fr || !dur) { free(fr); free(dur); free(sizes); free(offs); goto next_trak; }
                        unsigned int si = 0;
                        for (unsigned int ci = 0; ci < chunks && si < cnt; ci++) {
                            unsigned int spc = 1;
                            for (unsigned int e = 0; e < sc_cnt; e++) {
                                unsigned int fc = rd32be(d + stsc + 16 + e * 12);
                                if (fc <= ci + 1) spc = rd32be(d + stsc + 20 + e * 12);
                            }
                            unsigned long long pos = offs[ci];
                            for (unsigned int k = 0; k < spc && si < cnt; k++) {
                                if (pos + sizes[si] > (unsigned long long)fsz) break;
                                fr[si].off = (long)pos;
                                fr[si].size = (int)sizes[si];
                                pos += sizes[si];
                                si++;
                            }
                        }
                        if (si == 0) { free(fr); free(dur); free(sizes); free(offs); goto next_trak; }
                        /* stts 时长（没有就按 25fps 兜底） */
                        long stts = find_child(d, stbl + 8, send, "stts");
                        unsigned int te_count = 0;
                        long long def = 40000;
                        double fps = 25.0;
                        for (unsigned int i = 0; i < si; i++) dur[i] = def;
                        if (stts >= 0) {
                            te_count = rd32be(d + stts + 12);
                            if (stts + 16 + (long)te_count * 8 <= send && te_count > 0) {
                                unsigned int idx = 0;
                                for (unsigned int e = 0; e < te_count && idx < si; e++) {
                                    unsigned int c = rd32be(d + stts + 16 + e * 8);
                                    unsigned int delta = rd32be(d + stts + 20 + e * 8);
                                    for (unsigned int k = 0; k < c && idx < si; k++) dur[idx] = (long long)delta;
                                          /* 单位为 timescale，下面用 mdhd timescale 换算 */
                                    idx += c;
                                }
                            }
                        }
                        /* 找 mdhd timescale 换算成 us */
                        long mdhd = find_child(d, mdia + 8, mdia + msz, "mdhd");
                        unsigned int timescale = 0;
                        if (mdhd >= 0) {
                            unsigned int ver = d[mdhd + 8];
                            if (ver == 1) timescale = rd32be(d + mdhd + 8 + 20);
                            else timescale = rd32be(d + mdhd + 8 + 12);
                        }
                        if (!timescale) timescale = 25;
                        for (unsigned int i = 0; i < si; i++)
                            dur[i] = dur[i] * 1000000LL / (long long)timescale;
                        if (si > 0) fps = 1000000.0 / (double)dur[0];
                        fprintf(stderr, "MP4INFO frames=%u timescale=%u fps=%.2f\n", si, timescale, fps);
                        *frames_out = fr;
                        *dur_out = dur;
                        *fps_out = fps;
                        free(sizes); free(offs);
                        return (int)si;
                    }
                }
            }
        }
next_trak:
        trak += tsz;
    }
    return -1;
}

/* ---------- AVI 解析 ---------- */
static int parse_avi(const unsigned char *data, long fsz, FRAME **frames_out, long *frame_us_out) {
    long frame_us = 40000;
    for (long i = 12; i + 8 < fsz; ) {
        long sz = rd32le(data + i + 4);
        if (!memcmp(data + i, "LIST", 4)) {
            if (!memcmp(data + i + 8, "hdrl", 4)) {
                long j = i + 12, end = i + 8 + sz;
                if (end > fsz) end = fsz;
                while (j + 8 <= end) {
                    long csz = rd32le(data + j + 4);
                    if (!memcmp(data + j, "avih", 4) && csz >= 40) {
                        frame_us = rd32le(data + j + 8);
                        if (frame_us <= 0) frame_us = 40000;
                    }
                    j += 8 + csz + (csz & 1);
                }
            }
            i += 8 + sz + (sz & 1);
        } else {
            i += 8 + sz + (sz & 1);
        }
    }
    FRAME *frames = malloc(sizeof(FRAME) * 20000);
    if (!frames) return -1;
    long total = 0;
    for (long i = 12; i + 12 < fsz; ) {
        long sz = rd32le(data + i + 4);
        if (!memcmp(data + i, "LIST", 4)) {
            if (!memcmp(data + i + 8, "movi", 4)) {
                long j = i + 12, end = i + 8 + sz;
                if (end > fsz) end = fsz;
                while (j + 8 <= end) {
                    long csz = rd32le(data + j + 4);
                    if (csz > 0 && data[j + 2] == 'd' && (data[j + 3] == 'c' || data[j + 3] == 'b')) {
                        if (total < 20000) {
                            frames[total].off = j + 8;
                            frames[total].size = (int)csz;
                            total++;
                        }
                    }
                    j += 8 + csz + (csz & 1);
                }
                break;
            }
            i += 8 + sz + (sz & 1);
        } else {
            i += 8 + sz + (sz & 1);
        }
    }
    if (!total) { free(frames); return -1; }
    *frames_out = frames;
    *frame_us_out = frame_us;
    return (int)total;
}

int main(int argc, char **argv) {
    fprintf(stderr, "PLAYER build=progress-20261129\n");
    if (argc < 2) { fprintf(stderr, "usage: mjpegplay <file.avi|file.mp4> [x y w h]\n"); return 2; }
    int fd = open(argv[1], O_RDONLY);
    if (fd < 0) { fprintf(stderr, "ERR open\n"); return 1; }
    struct stat st;
    if (fstat(fd, &st) != 0 || st.st_size < 64) { fprintf(stderr, "ERR stat\n"); close(fd); return 1; }
    long fsz = (long)st.st_size;
    unsigned char *data = mmap(NULL, (size_t)fsz, PROT_READ, MAP_PRIVATE, fd, 0);
    close(fd);
    if (data == MAP_FAILED) { fprintf(stderr, "ERR mmap file\n"); return 1; }

    FRAME *frames = NULL;
    long long *dur = NULL;
    long frame_us = 40000;
    double fps = 25.0;
    int total_frames = 0;
    const char *container = "avi";
    if (fsz >= 12 && !memcmp(data, "RIFF", 4) && !memcmp(data + 8, "AVI ", 4)) {
        total_frames = parse_avi(data, fsz, &frames, &frame_us);
        fps = 1000000.0 / (double)frame_us;
    } else if (fsz >= 12 && !memcmp(data + 4, "ftyp", 4)) {
        total_frames = parse_mp4(data, fsz, &frames, &dur, &fps);
        container = "mp4";
    } else {
        fprintf(stderr, "ERR unsupported container\n"); return 1;
    }
    if (total_frames <= 0) { fprintf(stderr, "ERR no mjpeg frames\n"); return 1; }

    int fb = open("/dev/fb0", O_RDWR);
    if (fb < 0) { fprintf(stderr, "ERR fb\n"); return 1; }
    struct fb_var_screeninfo vi; struct fb_fix_screeninfo fi;
    ioctl(fb, FBIOGET_VSCREENINFO, &vi); ioctl(fb, FBIOGET_FSCREENINFO, &fi);
    fbw = vi.xres; fbh = vi.yres; fbstride = fi.line_length;
    if (vi.bits_per_pixel != 32) { fprintf(stderr, "ERR bpp\n"); return 1; }
    fbp = mmap(NULL, (size_t)fbstride * fbh, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
    if (fbp == MAP_FAILED) { fprintf(stderr, "ERR mmap fb\n"); return 1; }
    vx = 0; vy = 0; vw = fbw; vh = fbh;
    if (argc >= 6) { vx = atoi(argv[2]); vy = atoi(argv[3]); vw = atoi(argv[4]); vh = atoi(argv[5]); }
    if (vx < 0) vx = 0; if (vy < 0) vy = 0;
    if (vx + vw > fbw) vw = fbw - vx;
    if (vy + vh > fbh) vh = fbh - vy;
    for (int y = 0; y < vh; y++)
        memset(fbp + (size_t)(vy + y) * fbstride + (size_t)vx * 4, 0, (size_t)vw * 4);

    fprintf(stderr, "PLAYING container=%s frames=%d fps=%.2f rect=%d,%d %dx%d\n",
            container, total_frames, fps, vx, vy, vw, vh);
    /* 2026-11-29：支持播放中控制（stdin 非阻塞命令）
     *   p = 暂停/继续，l = 后退 5 秒，r = 前进 5 秒，q = 退出
     * GUI 通过管道发字符；音频同步由 GUI 处理。 */
    int in_fd = 0;
    int ifl = fcntl(in_fd, F_GETFL, 0);
    if (ifl >= 0) fcntl(in_fd, F_SETFL, ifl | O_NONBLOCK);
    int paused = 0;
    struct timespec t0; clock_gettime(CLOCK_MONOTONIC, &t0);
    long drawn = 0;
    long long sched_us = 0;
    int i = 0;
    for (;;) {
        while (i < total_frames) {
            char cbuf[32];
            ssize_t n;
            while ((n = read(in_fd, cbuf, sizeof(cbuf))) > 0) {
                for (ssize_t k = 0; k < n; k++) {
                    char c = cbuf[k];
                    if (c == 'q' || c == 'Q') return 0;
                    if (c == 'p' || c == 'P') {
                        paused = !paused;
                        fprintf(stderr, "PAUSE %d\n", paused);
                        fflush(stderr);
                    } else if (c == 'l' || c == 'L' || c == 'r' || c == 'R') {
                        long step = (long)(5.0 * 1000000.0 / (double)(frame_us > 0 ? frame_us : 40000));
                        if (step < 1) step = 1;
                        long ni = i + ((c == 'l' || c == 'L') ? -step : step);
                        while (ni < 0) ni += total_frames;
                        while (ni >= total_frames) ni -= total_frames;
                        i = (int)ni;
                        clock_gettime(CLOCK_MONOTONIC, &t0);
                        sched_us = 0;
                        fprintf(stderr, "SEEK %d\n", i);
                        fflush(stderr);
                    }
                }
            }
            if (paused) { usleep(20000); continue; }
            if (draw_frame(data + frames[i].off, frames[i].size) != 0) { i++; continue; }
            draw_progress(i, total_frames);
            drawn++;
            sched_us += dur ? dur[i] : frame_us;
            if (drawn % 25 == 0) {
                struct timespec n; clock_gettime(CLOCK_MONOTONIC, &n);
                double el = (n.tv_sec - t0.tv_sec) + (n.tv_nsec - t0.tv_nsec) / 1e9;
                fprintf(stderr, "STATUS fps=%.1f frames=%ld\n", drawn / (el > 0 ? el : 1), drawn);
            }
            struct timespec now; clock_gettime(CLOCK_MONOTONIC, &now);
            long long el = (now.tv_sec - t0.tv_sec) * 1000000LL + (now.tv_nsec - t0.tv_nsec) / 1000;
            if (sched_us > el) usleep((useconds_t)(sched_us - el));
            i++;
        }
        /* 循环重放：时间轴归零 */
        i = 0;
        clock_gettime(CLOCK_MONOTONIC, &t0);
        sched_us = 0;
    }
    return 0;
}
