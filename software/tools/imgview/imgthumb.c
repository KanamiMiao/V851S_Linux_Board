/* imgthumb - 相册缩略图生成器（JPEG/PNG -> 中心裁剪正方形 -> 原始 BGRA 文件）
 * 用法: imgthumb <输入图片> <输出.raw> <边长像素>
 * 输出字节数 = size*size*4（BGRA，Alpha=255），GUI 直接按行贴到 Screen。
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <jpeglib.h>
#include <png.h>

typedef struct { int w, h; unsigned char *rgb; } IMG;
static const char *IMGHUMB_TAG = "imgthumb-v2-dct-20261129";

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

static int load_jpeg(const char *path, IMG *out, int target) {
    struct jpeg_decompress_struct cinfo;
    struct jpeg_error_mgr jerr;
    FILE *f = fopen(path, "rb");
    if (!f) return -1;
    cinfo.err = jpeg_std_error(&jerr);
    jpeg_create_decompress(&cinfo);
    jpeg_stdio_src(&cinfo, f);
    jpeg_read_header(&cinfo, TRUE);
    cinfo.out_color_space = JCS_RGB;
    /* DCT 缩放：直接按"输出缩略图需要的尺寸"选 1/2、1/4、1/8 解码。
       以前只有 >1MP 才缩，720x1280 照片等于整幅解码再缩，缩略图很慢；
       现在 104px 缩略图会 1/4 解码（解码像素少 16 倍，肉眼几乎无差别）。 */
    {
        long px = (long)cinfo.image_width * cinfo.image_height;
        int div = 1;
        int need = target > 0 ? target * 3 / 2 : 256;
        while (div < 8) {
            int nw = cinfo.image_width / (div * 2);
            int nh = cinfo.image_height / (div * 2);
            if (nw >= need && nh >= need) div *= 2;
            else break;
        }
        while (div < 8 && px / ((long)div * div) > 1000000L) div *= 2;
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


int main(int argc, char **argv) {
    if (argc < 4) { fprintf(stderr, "usage: imgthumb <in> <out.raw> <size>\n"); return 2; }
    const char *path = argv[1], *outp = argv[2];
    int size = atoi(argv[3]);
    if (size < 8 || size > 512) { printf("ERR size\n"); return 2; }
    IMG img; memset(&img, 0, sizeof(img));
    fprintf(stderr, "IMGTHUMB %s\n", IMGHUMB_TAG);
    const char *ext = strrchr(path, '.');
    int rc = (ext && !strcasecmp(ext, ".png")) ? load_png(path, &img)
                                               : load_jpeg(path, &img, size);
    if (rc == 0 && ext && strcasecmp(ext, ".png"))
        apply_orientation(&img, exif_orientation(path));
    if (rc != 0 || !img.rgb) {
        if (rc == -4) printf("ERR 图片太大（PNG>2MP）\n");
        else if (rc == -5) printf("ERR 渐进式 JPEG 太大\n");
        else printf("ERR decode rc=%d\n", rc);
        return 1;
    }
    /* 中心裁剪正方形 */
    int side = img.w < img.h ? img.w : img.h;
    int ox = (img.w - side) / 2, oy = (img.h - side) / 2;
    unsigned char *out = malloc((size_t)size * size * 4);
    if (!out) { printf("ERR oom\n"); return 1; }
    for (int yy = 0; yy < size; yy++) {
        int sy = oy + (int)((long long)yy * side / size);
        if (sy >= img.h) sy = img.h - 1;
        const unsigned char *srow = img.rgb + (size_t)sy * img.w * 3;
        unsigned char *drow = out + (size_t)yy * size * 4;
        for (int xx = 0; xx < size; xx++) {
            int sx = ox + (int)((long long)xx * side / size);
            if (sx >= img.w) sx = img.w - 1;
            const unsigned char *p = srow + (size_t)sx * 3;
            drow[xx*4+0] = p[2];   /* B */
            drow[xx*4+1] = p[1];   /* G */
            drow[xx*4+2] = p[0];   /* R */
            drow[xx*4+3] = 255;
        }
    }
    FILE *f = fopen(outp, "wb");
    if (!f) { printf("ERR open out\n"); free(out); return 1; }
    size_t wr = fwrite(out, 1, (size_t)size * size * 4, f);
    fclose(f);
    printf("OK %dx%d -> %dx%d %zu\n", img.w, img.h, size, size, wr);
    free(out); free(img.rgb);
    return wr == (size_t)size * size * 4 ? 0 : 1;
}
