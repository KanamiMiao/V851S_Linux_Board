/* imgview - V851s 图片查看器（JPEG/PNG -> /dev/fb0，等比缩放居中）
 * 用法: imgview <file> [x y w h]
 * 默认铺满整个屏幕；最后打印 "OK srcWxH -> dstWxH" 或 "ERR ..."
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/ioctl.h>
#include <linux/fb.h>
#include <setjmp.h>

#include <jpeglib.h>
#include <png.h>

typedef struct { int w, h; unsigned char *rgb; } IMG;


/* ---- EXIF 方向（2026-11-27）：手机竖拍照片默认带 orientation，直接解出来是横的 ---- */
static int exif_orientation(const char *path) {
    unsigned char buf[262144];
    FILE *f = fopen(path, "rb");
    if (!f) return 1;
    size_t n = fread(buf, 1, sizeof(buf), f);
    fclose(f);
    if (n < 4 || buf[0] != 0xFF || buf[1] != 0xD8) return 1;
    size_t i = 2;
    while (i + 4 <= n) {
        if (buf[i] != 0xFF) { i++; continue; }
        int m = buf[i + 1];
        i += 2;
        if (m == 0xDA || m == 0xD9) break;              /* SOS / EOI */
        if (m == 0xD8 || (m >= 0xD0 && m <= 0xD7)) continue;
        if (i + 2 > n) break;
        int len = (buf[i] << 8) | buf[i + 1];
        if (len < 2 || i + len > n) break;
        if (m == 0xE1 && len >= 10 && memcmp(buf + i + 2, "Exif\0\0", 6) == 0) {
            const unsigned char *t = buf + i + 8;       /* TIFF header */
            int le = (t[0] == 'I' && t[1] == 'I');
            unsigned int off = le ? (t[4] | (t[5] << 8) | (t[6] << 16) | ((unsigned)t[7] << 24))
                                  : (((unsigned)t[4] << 24) | (t[5] << 16) | (t[6] << 8) | t[7]);
            if ((size_t)(t - buf) + off + 2 > n) break;
            const unsigned char *ifd = t + off;
            int cnt = le ? (ifd[0] | (ifd[1] << 8)) : ((ifd[0] << 8) | ifd[1]);
            for (int k = 0; k < cnt; k++) {
                const unsigned char *e = ifd + 2 + k * 12;
                if ((size_t)(e - buf) + 12 > n) break;
                int tag = le ? (e[0] | (e[1] << 8)) : ((e[0] << 8) | e[1]);
                if (tag == 0x112) {
                    int v = le ? (e[8] | (e[9] << 8)) : ((e[8] << 8) | e[9]);
                    return (v >= 1 && v <= 8) ? v : 1;
                }
            }
            break;
        }
        i += len;
    }
    return 1;
}

static void apply_orientation(IMG *img, int o) {
    if (o <= 1 || !img->rgb) return;
    int w = img->w, h = img->h;
    int nw = (o >= 5) ? h : w, nh = (o >= 5) ? w : h;
    unsigned char *d = malloc((size_t)nw * nh * 3);
    if (!d) return;
    for (int y = 0; y < h; y++) {
        for (int x = 0; x < w; x++) {
            int nx, ny;
            switch (o) {
                case 2: nx = w - 1 - x; ny = y; break;
                case 3: nx = w - 1 - x; ny = h - 1 - y; break;
                case 4: nx = x; ny = h - 1 - y; break;
                case 5: nx = y; ny = x; break;
                case 6: nx = h - 1 - y; ny = x; break;
                case 7: nx = h - 1 - y; ny = w - 1 - x; break;
                case 8: nx = y; ny = w - 1 - x; break;
                default: nx = x; ny = y;
            }
            memcpy(d + ((size_t)ny * nw + nx) * 3, img->rgb + ((size_t)y * w + x) * 3, 3);
        }
    }
    free(img->rgb);
    img->rgb = d; img->w = nw; img->h = nh;
}

static int load_jpeg(const char *path, IMG *out, int tw, int th) {
    struct jpeg_decompress_struct cinfo;
    struct jpeg_error_mgr jerr;
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    cinfo.err = jpeg_std_error(&jerr);
    jpeg_create_decompress(&cinfo);
    jpeg_stdio_src(&cinfo, f);
    jpeg_read_header(&cinfo, TRUE);
    cinfo.out_color_space = JCS_RGB;
    /* DCT 缩放：按**实际显示尺寸**选 1/2、1/4、1/8 解码。
       大图看小屏时不再整幅解码（720x1280 RGB 要 2.7MB，64MB 板子看大图容易 OOM）。 */
    {
        long px = (long)cinfo.image_width * cinfo.image_height;
        int div = 1;
        int minw = (tw > 0) ? (tw * 3 / 5) : 0;   /* 允许解到显示尺寸的 60%（小屏看不出差别，内存省 3/4） */
        int minh = (th > 0) ? (th * 3 / 5) : 0;
        while (div < 8) {
            int nw = cinfo.image_width / (div * 2);
            int nh = cinfo.image_height / (div * 2);
            if (minw > 0 && (nw < minw || nh < minh)) break;
            div *= 2;
        }
        while (div < 8 && px / ((long)div * div) > 2500000L) div *= 2;
        if (div > 1) { cinfo.scale_num = 1; cinfo.scale_denom = div; }
        if (cinfo.progressive_mode && px > 1500000L) {
            jpeg_destroy_decompress(&cinfo);
            fclose(f);
            return -5;      /* 渐进式大图：libjpeg 必须整幅缓冲，板上放不下 */
        }
    }
    jpeg_start_decompress(&cinfo);
    int w = cinfo.output_width, h = cinfo.output_height, ch = cinfo.output_components;
    unsigned char *buf = malloc((size_t)w * h * 3);
    if (!buf) { jpeg_destroy_decompress(&cinfo); fclose(f); return -2; }
    while (cinfo.output_scanline < (unsigned)h) {
        unsigned char *row = buf + (size_t)cinfo.output_scanline * w * 3;
        JSAMPROW rows[1] = { row };
        jpeg_read_scanlines(&cinfo, rows, 1);
        if (ch == 1) { /* 灰度扩展成 RGB */
            for (int x = w - 1; x >= 0; x--) {
                unsigned char g = row[x];
                row[x*3] = row[x*3+1] = row[x*3+2] = g;
            }
        }
    }
    jpeg_finish_decompress(&cinfo);
    jpeg_destroy_decompress(&cinfo);
    fclose(f);
    out->w = w; out->h = h; out->rgb = buf;
    return 0;
}

static int load_png(const char *path, IMG *out) {
    png_image img;
    memset(&img, 0, sizeof(img));
    img.version = PNG_IMAGE_VERSION;
    if (!png_image_begin_read_from_file(&img, path)) return -1;
    if ((long long)img.width * img.height > 2000000LL) {
        png_image_free(&img);
        return -4;      /* 太大：提示转成 JPG */
    }
    img.format = PNG_FORMAT_RGB;
    unsigned char *buf = malloc(PNG_IMAGE_SIZE(img));
    if (!buf) { png_image_free(&img); return -2; }
    if (!png_image_finish_read(&img, NULL, buf, 0, NULL)) {
        free(buf); png_image_free(&img); return -3;
    }
    out->w = (int)img.width; out->h = (int)img.height; out->rgb = buf;
    png_image_free(&img);
    return 0;
}

static void put_px(unsigned char *dst, int stride, int x, int y, unsigned char r,
                   unsigned char g, unsigned char b) {
    unsigned char *p = dst + (size_t)y * stride + (size_t)x * 4;
    p[0] = b; p[1] = g; p[2] = r; p[3] = 255;   /* BGRA */
}

int main(int argc, char **argv) {
    fprintf(stderr, "IMGVIEW build=dct-20261130\n");
    if (argc < 2) { fprintf(stderr, "usage: imgview <file> [x y w h]\n"); return 2; }
    const char *path = argv[1];
    IMG img; memset(&img, 0, sizeof(img));
    int rc;
    const char *ext = strrchr(path, '.');
    if (ext && (!strcasecmp(ext, ".png"))) rc = load_png(path, &img);
    else rc = load_jpeg(path, &img, 480, 800);
    if (rc == 0 && ext && strcasecmp(ext, ".png"))
        apply_orientation(&img, exif_orientation(path));
    if (rc != 0 || !img.rgb) {
        if (rc == -4) printf("ERR 图片太大（PNG>2MP），请转成 JPG\n");
        else if (rc == -5) printf("ERR 渐进式 JPEG 太大（请转存为普通 JPG）\n");
        else printf("ERR decode rc=%d\n", rc);
        return 1;
    }

    int fb = open("/dev/fb0", O_RDWR);
    if (fb < 0) { printf("ERR no fb0\n"); return 1; }
    struct fb_var_screeninfo vi; struct fb_fix_screeninfo fi;
    if (ioctl(fb, FBIOGET_VSCREENINFO, &vi) || ioctl(fb, FBIOGET_FSCREENINFO, &fi)) {
        printf("ERR ioctl fb\n"); close(fb); return 1;
    }
    int sw = vi.xres, sh = vi.yres, bpp = vi.bits_per_pixel;
    if (bpp != 32) { printf("ERR fb bpp=%d\n", bpp); close(fb); return 1; }
    size_t fbsz = (size_t)fi.line_length * sh;
    unsigned char *fbp = mmap(NULL, fbsz, PROT_READ | PROT_WRITE, MAP_SHARED, fb, 0);
    if (fbp == MAP_FAILED) { printf("ERR mmap fb\n"); close(fb); return 1; }
    int x = 0, y = 0, w = sw, h = sh;
    if (argc >= 6) { x = atoi(argv[2]); y = atoi(argv[3]); w = atoi(argv[4]); h = atoi(argv[5]); }
    if (x < 0) x = 0; if (y < 0) y = 0;
    if (x + w > sw) w = sw - x;
    if (y + h > sh) h = sh - y;
    int stride = fi.line_length;
    /* 黑底 */
    for (int yy = y; yy < y + h; yy++)
        for (int xx = x; xx < x + w; xx++) put_px(fbp, stride, xx, yy, 0, 0, 0);
    /* 等比缩放居中（最近邻） */
    double sx = (double)w / img.w, sy = (double)h / img.h;
    double s = sx < sy ? sx : sy;
    int dw = (int)(img.w * s), dh = (int)(img.h * s);
    if (dw < 1) dw = 1; if (dh < 1) dh = 1;
    int ox = x + (w - dw) / 2, oy = y + (h - dh) / 2;
    for (int yy = 0; yy < dh; yy++) {
        int syy = (int)((double)yy * img.h / dh);
        if (syy >= img.h) syy = img.h - 1;
        const unsigned char *srow = img.rgb + (size_t)syy * img.w * 3;
        for (int xx = 0; xx < dw; xx++) {
            int sxx = (int)((double)xx * img.w / dw);
            if (sxx >= img.w) sxx = img.w - 1;
            const unsigned char *p = srow + (size_t)sxx * 3;
            put_px(fbp, stride, ox + xx, oy + yy, p[0], p[1], p[2]);
        }
    }
    munmap(fbp, fbsz);
    close(fb);
    free(img.rgb);
    printf("OK %dx%d -> %dx%d\n", img.w, img.h, dw, dh);
    return 0;
}
