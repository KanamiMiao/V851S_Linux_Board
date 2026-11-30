//#define LOG_NDEBUG 0
#define LOG_TAG "sample_virvi2vo"
#include <utils/plat_log.h>

#include <endian.h>
#include <errno.h>
#include <fcntl.h>
#include <getopt.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#include <linux/fb.h> 
#include <sys/mman.h> 

//    #include <unistd.h> 
//    #include <stdio.h> 
//    #include <stdlib.h> 
//    #include <fcntl.h> 
//    #include <string.h> 
#include <sys/ioctl.h> 
#include <jpeglib.h>
//    #include <arpa/inet.h> 
//    #include <errno.h> 

#include "media/mm_comm_vi.h"
#include "media/mpi_vi.h"
#include "vo/hwdisplay.h"
#include "log/log_wrapper.h"

#include <ClockCompPortIndex.h>
#include <mpi_videoformat_conversion.h>
#include <confparser.h>
#include "sample_virvi2vo_config.h"
#include "sample_virvi2vo.h"
#include "mpi_isp.h"
#include "media/mpi_venc.h"
#include "media/mm_comm_venc.h"
#include "utils/tsemaphore.h"


/* ===== 2026-11-28: 预览进程内 JPEG 快照（长按 ok 拍照，不重启预览） ===== */
static volatile sig_atomic_t g_snapReq = 0;
static volatile sig_atomic_t g_snapBusy = 0;
static void handle_snap(int sig)
{
    (void)sig;
    g_snapReq = 1;
}

/* NV21/NV12 等格式 -> JPEG。uv 基址 + stride + vu_order，planar 时 u/v 为独立平面。 */
static int snapshot_encode_jpeg(const char *path, const unsigned char *y,
                                const unsigned char *u, const unsigned char *v,
                                int w, int h, int ys, int us, int vs,
                                int planar, int vu_order, int quality)
{
    if (!y || w <= 0 || h <= 0 || w > 4096 || h > 3072) return -1;
    if (!planar && !u) return -1;
    if (planar && (!u || !v)) return -1;
    if (ys < w) ys = w;
    if (!planar && us < ((w + 1) & ~1)) us = (w + 1) & ~1;
    struct jpeg_compress_struct cinfo;
    struct jpeg_error_mgr jerr;
    FILE *fp = fopen(path, "wb");
    if (!fp) return -2;
    unsigned char *row = (unsigned char *)malloc((size_t)w * 3);
    if (!row) { fclose(fp); return -3; }
    cinfo.err = jpeg_std_error(&jerr);
    jpeg_create_compress(&cinfo);
    jpeg_stdio_dest(&cinfo, fp);
    cinfo.image_width = w;
    cinfo.image_height = h;
    cinfo.input_components = 3;
    cinfo.in_color_space = JCS_RGB;
    jpeg_set_defaults(&cinfo);
    jpeg_set_quality(&cinfo, quality, TRUE);
    jpeg_start_compress(&cinfo, TRUE);
    for (int j = 0; j < h; j++) {
        const unsigned char *yr = y + (size_t)j * ys;
        if (planar) {
            const unsigned char *ur = u + (size_t)(j / 2) * us;
            const unsigned char *vr = v + (size_t)(j / 2) * vs;
            for (int i = 0; i < w; i++) {
                int Y = yr[i], U = (int)ur[i / 2] - 128, V = (int)vr[i / 2] - 128;
                int r = Y + ((1436 * V) >> 10);
                int g = Y - ((352 * U + 731 * V) >> 10);
                int b = Y + ((1814 * U) >> 10);
                row[i*3+0] = r<0?0:(r>255?255:r);
                row[i*3+1] = g<0?0:(g>255?255:g);
                row[i*3+2] = b<0?0:(b>255?255:b);
            }
        } else {
            const unsigned char *uvr = u + (size_t)(j / 2) * us;
            for (int i = 0; i < w; i++) {
                int Y = yr[i];
                const unsigned char *p = uvr + (i / 2) * 2;
                int U, V;
                if (vu_order) { V = (int)p[0] - 128; U = (int)p[1] - 128; }
                else          { U = (int)p[0] - 128; V = (int)p[1] - 128; }
                int r = Y + ((1436 * V) >> 10);
                int g = Y - ((352 * U + 731 * V) >> 10);
                int b = Y + ((1814 * U) >> 10);
                row[i*3+0] = r<0?0:(r>255?255:r);
                row[i*3+1] = g<0?0:(g>255?255:g);
                row[i*3+2] = b<0?0:(b>255?255:b);
            }
        }
        JSAMPROW rows[1] = { row };
        jpeg_write_scanlines(&cinfo, rows, 1);
    }
    jpeg_finish_compress(&cinfo);
    jpeg_destroy_compress(&cinfo);
    free(row);
    fclose(fp);
    return 0;
}


static int hw_snapshot_encode(VIDEO_FRAME_INFO_S *info, const char *path);
static long long rec_now_us(void);

static void snapshot_try_save(VIDEO_FRAME_INFO_S *info)
{
    const VIDEO_FRAME_S *f = &info->VFrame;
    if (g_snapBusy) return;
    g_snapBusy = 1;
    const char *out = "/tmp/preview_snap.jpg";
    int w = (int)f->mWidth, h = (int)f->mHeight;
    int ys = (int)f->mStride[0];
    int fmt = (int)f->mPixelFormat;
    unsigned char *y = (unsigned char *)f->mpVirAddr[0];
    unsigned char *u = (unsigned char *)f->mpVirAddr[1];
    unsigned char *v = (unsigned char *)f->mpVirAddr[2];
    if (!u && y && ys >= w) {
        u = y + (size_t)ys * h;
        if (!v) v = u;
    }
    /* 这块板 MPP 结构体里的 mStride 值不可靠（实测给了整块 buffer 大小）；
       用 Y 基址和 UV 基址差反推真实 stride。 */
    int ystride = ys;
    if (ystride < w || ystride > w * 8) {
        if (u && (size_t)u > (size_t)y && h > 0 && ((size_t)u - (size_t)y) % (size_t)h == 0)
            ystride = (int)(((size_t)u - (size_t)y) / (size_t)h);
        if (ystride < w || ystride > w * 8) ystride = w;
    }
    int uvstride = (ystride + 1) & ~1;
    alogd("snapshot: fmt=%d %dx%d ystride=%d(orig %d) uvstride=%d y=%p u=%p v=%p",
          fmt, w, h, ystride, ys, uvstride, (void *)y, (void *)u, (void *)v);
    int ret = -1;
    /* 先试硬件 JPEG（软件 libjpeg 在高分辨率下内存峰值高）。
       实测单帧 VENC 在 720x1088 会编码超时、480x864 正常；
       因此 >50 万像素直接走软件回退，避免白等 2 秒 + 报错。 */
    if (y && w > 0 && h > 0 && (long long)w * h <= 500000) {
        long long t0 = rec_now_us();
        if (hw_snapshot_encode(info, out) == 0) {
            ret = 0;
            alogd("snapshot hw jpeg: %dx%d %.0fms", w, h, (rec_now_us() - t0) / 1000.0);
        }
    }
    if (ret != 0 && y && w > 0 && h > 0) {
        if (fmt == MM_PIXEL_FORMAT_YVU_SEMIPLANAR_420)
            ret = snapshot_encode_jpeg(out, y, u, NULL, w, h, ystride, uvstride, 0, 0, 1, 90);
        else if (fmt == MM_PIXEL_FORMAT_YUV_SEMIPLANAR_420)
            ret = snapshot_encode_jpeg(out, y, u, NULL, w, h, ystride, uvstride, 0, 0, 0, 90);
        else if (fmt == MM_PIXEL_FORMAT_YUV_PLANAR_420)
            ret = snapshot_encode_jpeg(out, y, u, v, w, h, ystride, uvstride, uvstride, 1, 0, 90);
        else if (fmt == MM_PIXEL_FORMAT_YVU_PLANAR_420)
            ret = snapshot_encode_jpeg(out, y, u, v, w, h, ystride, uvstride, uvstride, 1, 0, 90);
        else
            aloge("snapshot: unsupported pixel format %d", fmt);
    }
    if (ret == 0) {
        FILE *ok = fopen("/tmp/preview_snap.ok", "wb");
        if (ok) { fputs(out, ok); fclose(ok); }
        alogd("snapshot saved: %dx%d", w, h);
    } else {
        aloge("snapshot failed ret=%d fmt=%d", ret, fmt);
    }
    g_snapBusy = 0;
}

SampleVIRVI2VOContext *pSampleVIRVI2VOContext = NULL;

int initSampleVIRVI2VOContext(SampleVIRVI2VOContext *pContext)
{
    memset(pContext, 0, sizeof(SampleVIRVI2VOContext));
    pContext->mUILayer = HLAY(2, 0);
    cdx_sem_init(&pContext->mSemExit, 0);
    return 0;
}

int destroySampleVIRVI2VOContext(SampleVIRVI2VOContext *pContext)
{
    cdx_sem_deinit(&pContext->mSemExit);
    return 0;
}

static ERRORTYPE SampleVIRVI2VO_VOCallbackWrapper(void *cookie, MPP_CHN_S *pChn, MPP_EVENT_TYPE event, void *pEventData)
{
    ERRORTYPE ret = SUCCESS;
    SampleVIRVI2VOContext *pContext = (SampleVIRVI2VOContext*)cookie;
    if(MOD_ID_VOU == pChn->mModId)
    {
        alogd("VO callback: VO Layer[%d] chn[%d] event:%d", pChn->mDevId, pChn->mChnId, event);
        switch(event)
        {
            case MPP_EVENT_RELEASE_VIDEO_BUFFER:
            {
                VIDEO_FRAME_INFO_S *pFrameInfo = (VIDEO_FRAME_INFO_S*)pEventData;
                aloge("vo layer[%d] release frame id[0x%x]!", pChn->mDevId, pFrameInfo->mId);
                break;
            }
            case MPP_EVENT_SET_VIDEO_SIZE:
            {
                SIZE_S *pDisplaySize = (SIZE_S*)pEventData;
                alogd("vo layer[%d] report video display size[%dx%d]", pChn->mDevId, pDisplaySize->Width, pDisplaySize->Height);
                break;
            }
            case MPP_EVENT_RENDERING_START:
            {
                alogd("vo layer[%d] report rendering start", pChn->mDevId);
                break;
            }
            default:
            {
                //postEventFromNative(this, event, 0, 0, pEventData);
                aloge("fatal error! unknown event[0x%x] from channel[0x%x][0x%x][0x%x]!", event, pChn->mModId, pChn->mDevId, pChn->mChnId);
                ret = ERR_VO_ILLEGAL_PARAM;
                break;
            }
        }
    }
    else
    {
        aloge("fatal error! why modId[0x%x]?", pChn->mModId);
        ret = FAILURE;
    }
    return ret;
}

static ERRORTYPE SampleVIRVI2VO_CLOCKCallbackWrapper(void *cookie, MPP_CHN_S *pChn, MPP_EVENT_TYPE event, void *pEventData)
{
    alogw("clock channel[%d] has some event[0x%x]", pChn->mChnId, event);
    return SUCCESS;
}



/* ===== 2026-11-29: 边预览边录像（MJPEG AVI，预览进程内完成，不额外占 VIN） ===== */
static volatile sig_atomic_t g_recToggle = 0;
static void handle_rec(int sig) { (void)sig; g_recToggle = 1; }
static FILE *g_recFp = NULL;
static char g_recPath[256];
static long g_recFrames = 0;
static long g_recDataBytes = 0;
static long g_recMoviAt = 0;
static int g_recW = 0, g_recH = 0;
static long long g_recLastUs = 0;
static long long g_recFirstUs = 0;
static long long g_recLastFrameUs = 0;
/* 2026-11-30: 硬件 JPEG 编码（MPP VENC）。初始化失败自动回退软件 libjpeg worker。 */
static int g_useHwJpeg = 1;
static int g_vencInited = 0;
static VENC_CHN g_vencChn = MM_INVALID_CHN;
static int g_vencPending = 0;
static int g_vencOutW = 0, g_vencOutH = 0;
static int g_recWorkerStarted = 0;
static cdx_sem_t g_vencSem;
static unsigned int g_vencFrameId = 0;

static long long rec_now_us(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (long long)t.tv_sec * 1000000LL + t.tv_nsec / 1000;
}
static void rec_put32(unsigned char *p, unsigned int v)
{
    p[0] = (unsigned char)v; p[1] = (unsigned char)(v >> 8);
    p[2] = (unsigned char)(v >> 16); p[3] = (unsigned char)(v >> 24);
}
static int encode_jpeg_mem(const unsigned char *y, const unsigned char *u,
                           const unsigned char *v, int w, int h,
                           int ys, int us, int vs, int planar, int vu_order,
                           int quality, int step, unsigned char **out, unsigned long *outlen)
{
    if (!y || !u || w <= 0 || h <= 0 || w > 4096 || h > 3072) return -1;
    if (step < 1) step = 1;
    int ow = w / step, oh = h / step;
    if (ow < 16 || oh < 16) return -1;
    struct jpeg_compress_struct cinfo;
    struct jpeg_error_mgr jerr;
    unsigned char *row = (unsigned char *)malloc((size_t)ow * 3);
    if (!row) return -1;
    cinfo.err = jpeg_std_error(&jerr);
    jpeg_create_compress(&cinfo);
    jpeg_mem_dest(&cinfo, out, outlen);
    cinfo.image_width = ow;
    cinfo.image_height = oh;
    cinfo.input_components = 3;
    cinfo.in_color_space = JCS_RGB;
    jpeg_set_defaults(&cinfo);
    cinfo.dct_method = JDCT_IFAST;
    jpeg_set_quality(&cinfo, quality, TRUE);
    jpeg_start_compress(&cinfo, TRUE);
    for (int j = 0; j < oh; j++) {
        int sj = j * step;
        const unsigned char *yr = y + (size_t)sj * ys;
        const unsigned char *ur = u + (size_t)(sj / 2) * us;
        const unsigned char *vr = planar ? (v + (size_t)(sj / 2) * vs) : NULL;
        for (int i = 0; i < ow; i++) {
            int si = i * step;
            int Y = yr[si], U, V;
            if (planar) { U = (int)ur[si / 2] - 128; V = (int)vr[si / 2] - 128; }
            else {
                const unsigned char *p = ur + (si / 2) * 2;
                if (vu_order) { V = (int)p[0] - 128; U = (int)p[1] - 128; }
                else          { U = (int)p[0] - 128; V = (int)p[1] - 128; }
            }
            int r = Y + ((1436 * V) >> 10);
            int g = Y - ((352 * U + 731 * V) >> 10);
            int b = Y + ((1814 * U) >> 10);
            row[i*3+0] = r<0?0:(r>255?255:r);
            row[i*3+1] = g<0?0:(g>255?255:g);
            row[i*3+2] = b<0?0:(b>255?255:b);
        }
        JSAMPROW rows[1] = { row };
        jpeg_write_scanlines(&cinfo, rows, 1);
    }
    jpeg_finish_compress(&cinfo);
    jpeg_destroy_compress(&cinfo);
    free(row);
    return 0;
}
static void frame_planes(const VIDEO_FRAME_S *f, unsigned char **y,
                         unsigned char **u, unsigned char **v,
                         int *ystride, int *uvstride, int *planar, int *vu_order)
{
    int w = (int)f->mWidth, h = (int)f->mHeight;
    unsigned char *yy = (unsigned char *)f->mpVirAddr[0];
    unsigned char *uu = (unsigned char *)f->mpVirAddr[1];
    unsigned char *vv = (unsigned char *)f->mpVirAddr[2];
    int fmt = (int)f->mPixelFormat;
    int ys = (int)f->mStride[0];
    if (!uu && yy && w > 0 && h > 0) {
        uu = yy + (size_t)w * h;
        if (!vv) vv = uu;
    }
    if (ys < w || ys > w * 8) {
        if (uu && (size_t)uu > (size_t)yy && h > 0 && ((size_t)uu - (size_t)yy) % (size_t)h == 0)
            ys = (int)(((size_t)uu - (size_t)yy) / (size_t)h);
        if (ys < w || ys > w * 8) ys = w;
    }
    *y = yy; *u = uu; *v = vv;
    *ystride = ys;
    *uvstride = (ys + 1) & ~1;
    *planar = (fmt == MM_PIXEL_FORMAT_YUV_PLANAR_420 || fmt == MM_PIXEL_FORMAT_YVU_PLANAR_420);
    *vu_order = (fmt == MM_PIXEL_FORMAT_YVU_SEMIPLANAR_420);
    if (fmt != MM_PIXEL_FORMAT_YUV_PLANAR_420 && fmt != MM_PIXEL_FORMAT_YVU_PLANAR_420
        && fmt != MM_PIXEL_FORMAT_YUV_SEMIPLANAR_420 && fmt != MM_PIXEL_FORMAT_YVU_SEMIPLANAR_420) {
        *planar = 0; *vu_order = 1;
    }
}
static void rec_write_header(FILE *fp, int w, int h, long frames, int microsec)
{
    unsigned char hd[4096];
    memset(hd, 0, sizeof(hd));
    int p = 0;
#define W32(v) do { rec_put32(hd + p, (unsigned int)(v)); p += 4; } while (0)
#define F4(c)  do { memcpy(hd + p, c, 4); p += 4; } while (0)
    F4("RIFF"); W32(0); F4("AVI ");
    int hdrl_size_pos = p;
    F4("LIST"); W32(0); F4("hdrl");
    F4("avih"); W32(56);
    W32((unsigned)microsec); W32(0); W32(0); W32(0); W32((unsigned)frames);
    W32(0); W32(1); W32((unsigned)(w * h * 3)); W32((unsigned)w);
    W32((unsigned)h); W32(0); W32(0); W32(0); W32(0);
    int strl_size_pos = p;
    F4("LIST"); W32(0); F4("strl");
    F4("strh"); W32(56);
    F4("vids"); F4("MJPG"); W32(0); W32(0); W32(0); W32((unsigned)microsec); W32(1000000);
    W32(0); W32((unsigned)frames); W32((unsigned)(w * h * 3)); W32(0xFFFFFFFF);
    W32(0); W32(0); W32(((unsigned)(w & 0xffff)) | ((unsigned)h << 16));
    F4("strf"); W32(40);
    W32(40); W32((unsigned)w); W32((unsigned)h); W32(0x00180001);
    F4("MJPG"); W32((unsigned)(w * h * 3)); W32(0); W32(0); W32(0); W32(0);
    rec_put32(hd + hdrl_size_pos + 4, (unsigned)(p - (hdrl_size_pos + 8)));
    rec_put32(hd + strl_size_pos + 4, (unsigned)(p - (strl_size_pos + 8)));
    fseek(fp, 0, SEEK_SET);
    fwrite(hd, 1, (size_t)p, fp);
}

/* ===== 2026-11-30: 硬件 JPEG 编码（MPP VENC）=====
   直接用 VI 的帧送 VENC，硬件编码成 JPEG 后按 AVI chunk 写文件。
   初始化失败时上层自动回退软件 libjpeg worker。 */
#ifndef ALIGN_UP
#define ALIGN_UP(x, a) (((x) + (a) - 1) & ~((a) - 1))
#endif

static ERRORTYPE venc_callback(void *cookie, MPP_CHN_S *pChn, MPP_EVENT_TYPE event, void *pEventData)
{
    (void)cookie; (void)pChn; (void)pEventData;
    if (event == MPP_EVENT_RELEASE_VIDEO_BUFFER)
        cdx_sem_up(&g_vencSem);
    return SUCCESS;
}

/* ===== 2026-11-30: 硬件 JPEG 拍照（VENC PT_JPEG，全尺寸不缩放）=====
   软件 libjpeg 在 720x1280 时内存峰值高、可能 OOM；这里改用硬件编码器出单帧 JPEG。
   录制进行中（g_vencInited）时不用，避免抢通道，交给软件回退。 */
static int hw_snapshot_encode(VIDEO_FRAME_INFO_S *info, const char *path)
{
    VENC_CHN_ATTR_S attr;
    VENC_CHN chn;
    VENC_STREAM_S st;
    VENC_PACK_S pack;
    int ok = 0, w, h, i;
    FILE *fp;
    const VIDEO_FRAME_S *f;
    if (g_vencInited) return -1;
    if (!info) return -1;
    f = &info->VFrame;
    w = (int)f->mWidth;
    h = (int)f->mHeight;
    if (w <= 0 || h <= 0) return -1;
    memset(&attr, 0, sizeof(attr));
    /* PT_JPEG 在 720x1088 上编码超时（实测）；MJPEG 编码器同硬件、720p 已验证可用，
       单帧抓 JPEG 用 MJPEG + 高码率即可。 */
    attr.VeAttr.Type = PT_MJPEG;
    attr.VeAttr.AttrMjpeg.mbByFrame = TRUE;
    attr.VeAttr.AttrMjpeg.mPicWidth = w;
    attr.VeAttr.AttrMjpeg.mPicHeight = h;
    attr.RcAttr.mRcMode = VENC_RC_MODE_MJPEGCBR;
    attr.RcAttr.mAttrMjpegeCbr.mBitRate = 3000000;
    attr.VeAttr.MaxKeyInterval = 1;
    attr.VeAttr.SrcPicWidth = w;
    attr.VeAttr.SrcPicHeight = h;
    attr.VeAttr.Field = VIDEO_FIELD_FRAME;
    attr.VeAttr.PixelFormat = (int)f->mPixelFormat;
    attr.VeAttr.mColorSpace = V4L2_COLORSPACE_JPEG;
    attr.VeAttr.Rotate = ROTATE_NONE;
    attr.EncppAttr.mbEncppEnable = TRUE;
    for (chn = 0; chn < VENC_MAX_CHN_NUM; chn++) {
        ERRORTYPE r = AW_MPI_VENC_CreateChn(chn, &attr);
        if (r == SUCCESS) { ok = 1; break; }
        if (r == ERR_VENC_EXIST) continue;
    }
    if (!ok) return -1;
    {
        MPPCallbackInfo cbInfo;
        memset(&cbInfo, 0, sizeof(cbInfo));
        cbInfo.cookie = NULL;
        cbInfo.callback = (MPPCallbackFuncType)&venc_callback;
        AW_MPI_VENC_RegisterCallback(chn, &cbInfo);
    }
    AW_MPI_VENC_ForbidDiscardingFrame(chn, TRUE);
    {
        VENC_FRAME_RATE_S fr;
        memset(&fr, 0, sizeof(fr));
        fr.SrcFrmRate = 20;
        fr.DstFrmRate = 20;
        AW_MPI_VENC_SetFrameRate(chn, &fr);
    }
    cdx_sem_init(&g_vencSem, 0);
    if (AW_MPI_VENC_StartRecvPic(chn) != SUCCESS) {
        cdx_sem_deinit(&g_vencSem);
        AW_MPI_VENC_DestroyChn(chn);
        return -1;
    }
    if (AW_MPI_VENC_SendFrame(chn, info, 0) != SUCCESS) {
        ok = -1;
    } else if (cdx_sem_down_timedwait(&g_vencSem, 1000) != 0) {
        ok = -1;
    } else {
        memset(&pack, 0, sizeof(pack));
        memset(&st, 0, sizeof(st));
        st.mpPack = &pack;
        st.mPackCount = 1;
        if (AW_MPI_VENC_GetStream(chn, &st, 1000) != SUCCESS) {
            ok = -1;
        } else {
            fp = fopen(path, "wb");
            if (!fp) {
                ok = -1;
            } else {
                for (i = 0; i < (int)st.mPackCount; i++) {
                    VENC_PACK_S *pk = &st.mpPack[i];
                    if (pk->mpAddr0 && pk->mLen0) fwrite(pk->mpAddr0, 1, pk->mLen0, fp);
                    if (pk->mpAddr1 && pk->mLen1) fwrite(pk->mpAddr1, 1, pk->mLen1, fp);
                    if (pk->mpAddr2 && pk->mLen2) fwrite(pk->mpAddr2, 1, pk->mLen2, fp);
                }
                fflush(fp);
                fclose(fp);
            }
            AW_MPI_VENC_ReleaseStream(chn, &st);
        }
    }
    AW_MPI_VENC_StopRecvPic(chn);
    AW_MPI_VENC_DestroyChn(chn);
    cdx_sem_deinit(&g_vencSem);
    return ok == 1 ? 0 : -1;
}

static void venc_jpeg_stop(void)
{
    if (g_vencInited) {
        AW_MPI_VENC_StopRecvPic(g_vencChn);
        AW_MPI_VENC_DestroyChn(g_vencChn);
        alogd("venc: destroyed chn %d", g_vencChn);
    }
    g_vencInited = 0;
    g_vencChn = MM_INVALID_CHN;
    cdx_sem_deinit(&g_vencSem);
}

static int venc_jpeg_start(int srcw, int srch, int bitrate, int pixfmt)
{
    VENC_CHN_ATTR_S attr;
    VENC_CHN chn;
    int ok = 0;
    memset(&attr, 0, sizeof(attr));
    /* 用 MJPEG 编码器（PT_MJPEG）而不是 PT_JPEG：
       PT_JPEG 不支持缩放（PicWidth/Height 会变成左上角裁剪，用户看到"只录到一部分"），
       MJPEG 支持 Src→Pic 缩放，输出仍是逐帧标准 JPEG，可直接写 MJPEG AVI。 */
    attr.VeAttr.Type = PT_MJPEG;
    attr.VeAttr.AttrMjpeg.mbByFrame = TRUE;
    /* ★这个 VENC 的 JPEG/MJPEG 不做缩放：PicWidth/Height 比源小会变成"左上角裁剪"，
       用户看到的就是"只录到画面一部分"。所以固定按源尺寸编码，画质用码率控制。 */
    attr.VeAttr.AttrMjpeg.mPicWidth = srcw;
    attr.VeAttr.AttrMjpeg.mPicHeight = srch;
    attr.RcAttr.mRcMode = VENC_RC_MODE_MJPEGCBR;
    attr.RcAttr.mAttrMjpegeCbr.mBitRate = (unsigned int)bitrate;
    attr.VeAttr.MaxKeyInterval = 1;
    attr.VeAttr.SrcPicWidth = srcw;
    attr.VeAttr.SrcPicHeight = srch;
    attr.VeAttr.Field = VIDEO_FIELD_FRAME;
    attr.VeAttr.PixelFormat = pixfmt;
    attr.VeAttr.mColorSpace = V4L2_COLORSPACE_JPEG;
    attr.VeAttr.Rotate = ROTATE_NONE;
    attr.EncppAttr.mbEncppEnable = TRUE;
    for (chn = 0; chn < VENC_MAX_CHN_NUM; chn++) {
        ERRORTYPE r = AW_MPI_VENC_CreateChn(chn, &attr);
        if (r == SUCCESS) { ok = 1; break; }
        if (r == ERR_VENC_EXIST) continue;
        aloge("venc: create chn %d fail 0x%x", chn, r);
    }
    if (!ok) return -1;
    AW_MPI_VENC_ForbidDiscardingFrame(chn, TRUE);
    {
        MPPCallbackInfo cbInfo;
        memset(&cbInfo, 0, sizeof(cbInfo));
        cbInfo.cookie = NULL;
        cbInfo.callback = (MPPCallbackFuncType)&venc_callback;
        AW_MPI_VENC_RegisterCallback(chn, &cbInfo);
    }
    cdx_sem_init(&g_vencSem, 0);
    if (AW_MPI_VENC_StartRecvPic(chn) != SUCCESS) {
        cdx_sem_deinit(&g_vencSem);
        AW_MPI_VENC_DestroyChn(chn);
        return -1;
    }
    g_vencChn = chn;
    g_vencInited = 1;
    g_vencOutW = srcw;
    g_vencOutH = srch;
    alogd("venc: MJPEG chn %d %dx%d bitrate=%d", chn, srcw, srch, bitrate);
    return 0;
}

/* 把一帧送 VENC 编码，输出写进当前 AVI；返回 0 成功 */
static int venc_write_frame(VIDEO_FRAME_INFO_S *f)
{
    VENC_STREAM_S st;
    VENC_PACK_S pack;
    unsigned long total = 0;
    unsigned int i;
    if (!g_vencInited || !g_recFp) return -1;
    g_vencFrameId = f->mId;
    {
        ERRORTYPE sr = AW_MPI_VENC_SendFrame(g_vencChn, f, 0);
        if (sr != SUCCESS) { aloge("venc: SendFrame fail 0x%x", sr); return -2; }
    }
    /* JPEG 编码完成后 VENC 会回调 RELEASE_VIDEO_BUFFER；等它再取码流 */
    {
        int wr = cdx_sem_down_timedwait(&g_vencSem, 500);
        if (wr != 0) { aloge("venc: wait encode done timeout %d (frameId %u)", wr, f->mId); return -3; }
    }
    /* ★调用者必须给 mpPack 预分配（sample_venc 同款）：传 NULL 时
       GetStream 会返回 ERR_VENC_ILLEGAL_PARAM(0xa0088003)。 */
    memset(&pack, 0, sizeof(pack));
    memset(&st, 0, sizeof(st));
    st.mpPack = &pack;
    st.mPackCount = 1;
    {
        ERRORTYPE gr = AW_MPI_VENC_GetStream(g_vencChn, &st, 1000);
        if (gr != SUCCESS) { aloge("venc: GetStream fail 0x%x", gr); return -3; }
    }
    for (i = 0; i < st.mPackCount; i++)
        total += st.mpPack[i].mLen0 + st.mpPack[i].mLen1 + st.mpPack[i].mLen2;
    if (total == 0) { AW_MPI_VENC_ReleaseStream(g_vencChn, &st); return -4; }
    {
        unsigned char hdr[8];
        memcpy(hdr, "00dc", 4);
        rec_put32(hdr + 4, (unsigned int)total);
        fwrite(hdr, 1, 8, g_recFp);
    }
    for (i = 0; i < st.mPackCount; i++) {
        VENC_PACK_S *pk = &st.mpPack[i];
        if (pk->mpAddr0 && pk->mLen0) fwrite(pk->mpAddr0, 1, pk->mLen0, g_recFp);
        if (pk->mpAddr1 && pk->mLen1) fwrite(pk->mpAddr1, 1, pk->mLen1, g_recFp);
        if (pk->mpAddr2 && pk->mLen2) fwrite(pk->mpAddr2, 1, pk->mLen2, g_recFp);
    }
    if (total & 1) { unsigned char z = 0; fwrite(&z, 1, 1, g_recFp); }
    AW_MPI_VENC_ReleaseStream(g_vencChn, &st);
    g_recDataBytes += 8 + (long)total + (long)(total & 1);
    g_recFrames++;
    {
        long long now = rec_now_us();
        if (!g_recFirstUs) g_recFirstUs = now;
        g_recLastFrameUs = now;
        g_recLastUs = now;
    }
    return 0;
}

/* ---- 录像改成"抓帧拷贝 + 独立编码线程"：显示先送，录像编码不阻塞预览 ---- */
static pthread_mutex_t g_recLock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t g_recCond = PTHREAD_COND_INITIALIZER;
static pthread_t g_recThread;
static int g_recWorkerRun = 0;
static int g_recHasFrame = 0;
static unsigned char *g_recY = NULL, *g_recUV = NULL;
static size_t g_recYCap = 0, g_recUVCap = 0;
static int g_recBufW = 0, g_recBufH = 0, g_recBufYs = 0, g_recBufUs = 0;
static int g_recBufPlanar = 0, g_recBufVu = 0;
static long long g_recCaptureLastUs = 0;
static int g_recStep = -1;

static void *rec_worker(void *arg)
{
    (void)arg;
    while (1) {
        pthread_mutex_lock(&g_recLock);
        while (!g_recHasFrame && g_recWorkerRun)
            pthread_cond_wait(&g_recCond, &g_recLock);
        if (!g_recWorkerRun && !g_recHasFrame) {
            pthread_mutex_unlock(&g_recLock);
            break;
        }
        /* 拿走这帧：hasFrame 保持为 1（表示缓冲区被占用），编码完清除 */
        int w = g_recBufW, h = g_recBufH;
        int ys = g_recBufYs, us = g_recBufUs, planar = g_recBufPlanar, vu = g_recBufVu;
        unsigned char *y = g_recY, *uv = g_recUV;
        pthread_mutex_unlock(&g_recLock);

        unsigned char *jpg = NULL;
        unsigned long jlen = 0;
        if (w > 0 && h > 0 && y && uv) {
            unsigned char *v = planar ? (uv + (size_t)us * (h / 2)) : NULL;
            int step = g_recStep;
            if (step <= 0) step = (w > 480) ? 2 : 1;   /* 自动：宽度 >480 就降 2x 保证帧率 */
            if (encode_jpeg_mem(y, uv, v, w, h, ys, us, planar ? us : us,
                                planar, vu, 60, step, &jpg, &jlen) == 0 && jpg && jlen > 0) {
                unsigned char hdr[8];
                memcpy(hdr, "00dc", 4);
                rec_put32(hdr + 4, (unsigned int)jlen);
                fwrite(hdr, 1, 8, g_recFp);
                fwrite(jpg, 1, jlen, g_recFp);
                if (jlen & 1) { unsigned char pad = 0; fwrite(&pad, 1, 1, g_recFp); }
                g_recDataBytes += 8 + (long)jlen + (long)(jlen & 1);
                g_recFrames++;
                g_recW = w / step; g_recH = h / step;
                if (!g_recFirstUs) g_recFirstUs = rec_now_us();
                g_recLastFrameUs = rec_now_us();
            }
            free(jpg);
        }
        pthread_mutex_lock(&g_recLock);
        g_recHasFrame = 0;
        pthread_mutex_unlock(&g_recLock);
    }
    return NULL;
}

/* 由 cap_thread 调用：只做拷贝（很快），显示已经先送 VO 了 */
static void rec_capture_frame(VIDEO_FRAME_S *f)
{
    if (!g_recFp) return;
    if (g_recCaptureLastUs && rec_now_us() - g_recCaptureLastUs < 40000) return;  /* ≤25fps */
    unsigned char *y, *u, *v;
    int ys, us, planar, vu;
    frame_planes(f, &y, &u, &v, &ys, &us, &planar, &vu);
    int w = (int)f->mWidth, h = (int)f->mHeight;
    if (!y || !u || w <= 0 || h <= 0) return;
    size_t needY = (size_t)ys * h;
    size_t needUV = planar ? ((size_t)us * (h / 2) * 2) : ((size_t)us * (h / 2));
    pthread_mutex_lock(&g_recLock);
    if (g_recHasFrame) { pthread_mutex_unlock(&g_recLock); return; }  /* 编码线程还忙，丢帧 */
    if (needY > g_recYCap) {
        unsigned char *ny = realloc(g_recY, needY);
        if (ny) { g_recY = ny; g_recYCap = needY; }
    }
    if (needUV > g_recUVCap) {
        unsigned char *nu = realloc(g_recUV, needUV);
        if (nu) { g_recUV = nu; g_recUVCap = needUV; }
    }
    if (!g_recY || !g_recUV) { pthread_mutex_unlock(&g_recLock); return; }
    if (planar) {
        memcpy(g_recY, y, (size_t)ys * h);
        memcpy(g_recUV, u, (size_t)us * (h / 2));
        memcpy(g_recUV + (size_t)us * (h / 2), v, (size_t)us * (h / 2));
    } else {
        memcpy(g_recY, y, needY);
        memcpy(g_recUV, u, needUV);
    }
    g_recBufW = w; g_recBufH = h; g_recBufYs = ys; g_recBufUs = us;
    g_recBufPlanar = planar; g_recBufVu = vu;
    g_recHasFrame = 1;
    g_recCaptureLastUs = rec_now_us();
    pthread_cond_signal(&g_recCond);
    pthread_mutex_unlock(&g_recLock);
}

static void rec_stop(void)
{
    if (!g_recFp) return;
    if (g_vencInited) venc_jpeg_stop();
    g_vencPending = 0;
    if (g_recWorkerStarted) {
        pthread_mutex_lock(&g_recLock);
        g_recWorkerRun = 0;
        pthread_cond_broadcast(&g_recCond);
        pthread_mutex_unlock(&g_recLock);
        pthread_join(g_recThread, NULL);
        g_recWorkerStarted = 0;
    }
    FILE *fp = g_recFp;
    g_recFp = NULL;
    if (g_recFrames > 0 && g_recW > 0) {
        int microsec = 100000;
        if (g_recFrames > 1 && g_recLastFrameUs > g_recFirstUs)
            microsec = (int)((g_recLastFrameUs - g_recFirstUs) / (g_recFrames - 1));
        if (microsec < 1000) microsec = 1000;
        rec_write_header(fp, g_recW, g_recH, g_recFrames, microsec);
        fseek(fp, g_recMoviAt + 4, SEEK_SET);
        unsigned int movi_sz = (unsigned int)(4 + g_recDataBytes);
        fwrite(&movi_sz, 1, 4, fp);
        fseek(fp, 0, SEEK_END);
        long end = ftell(fp);
        unsigned int riff_sz = (unsigned int)(end - 8);
        fseek(fp, 4, SEEK_SET);
        fwrite(&riff_sz, 1, 4, fp);
        fseek(fp, 0, SEEK_END);
        fflush(fp);
        alogd("rec: stop %s frames=%ld bytes=%ld", g_recPath, g_recFrames, end);
    } else {
        /* 没有编码出任何帧（按得太早）：删掉半成品，但**一定要写 done 标记**，
           GUI 否则会白等 4 秒（用户感知就是"按了停止好几秒才结束"）。 */
        alogd("rec: stop with 0 frames (%s)", g_recPath);
        fclose(fp);
        if (g_recPath[0]) remove(g_recPath);
        if (g_recPath[0]) {
            FILE *ok = fopen("/tmp/preview_rec.done", "wb");
            if (ok) {
                fprintf(ok, "%s\n0\n0\n", g_recPath);
                fclose(ok);
            }
        }
        g_recPath[0] = 0;
        return;
    }
    fclose(fp);
    if (g_recPath[0]) {
        FILE *ok = fopen("/tmp/preview_rec.done", "wb");
        if (ok) {
            fprintf(ok, "%s\n%ld\n%ld\n", g_recPath, g_recFrames, (long)g_recW);
            fclose(ok);
        }
    }
}

static int rec_worker_start(void)
{
    if (g_recWorkerStarted) return 0;
    g_recWorkerRun = 1;
    if (pthread_create(&g_recThread, NULL, rec_worker, NULL) != 0) {
        aloge("rec: create software worker fail");
        g_recWorkerRun = 0;
        return -1;
    }
    g_recWorkerStarted = 1;
    return 0;
}

static int rec_start(void)
{
    if (g_recFp) return -1;
    char path[256] = "/mnt/UDISK/DCIM/preview_rec.avi";
    FILE *pf = fopen("/tmp/preview_rec_path", "r");
    if (pf) {
        if (fgets(path, sizeof(path), pf)) {
            size_t n = strlen(path);
            while (n > 0 && (path[n-1] == '\n' || path[n-1] == '\r')) path[--n] = 0;
        }
        fclose(pf);
    }
    if (path[0] == 0) return -1;
    g_recFp = fopen(path, "wb+");
    if (!g_recFp) { aloge("rec: open %s fail", path); return -1; }
    strncpy(g_recPath, path, sizeof(g_recPath) - 1);
    /* 头固定 212 字节（RIFF+hdrl+strl），movi 必须紧跟其后；
       不能加 4KB 占位填充——AVI 解析器按 chunk 大小步进时会对不上 movi。 */
    unsigned char zero[212];
    memset(zero, 0, sizeof(zero));
    fwrite(zero, 1, sizeof(zero), g_recFp);
    g_recMoviAt = ftell(g_recFp);
    fwrite("LIST", 1, 4, g_recFp);
    unsigned int z = 0;
    fwrite(&z, 1, 4, g_recFp);
    fwrite("movi", 1, 4, g_recFp);
    g_recFrames = 0;
    g_recDataBytes = 0;
    g_recW = g_recH = 0;
    g_recStep = -1;      /* 自动 */
    {
        FILE *sf = fopen("/tmp/preview_rec_scale", "r");
        if (sf) {
            int v = 0;
            if (fscanf(sf, "%d", &v) == 1 && (v >= -1 && v <= 3)) g_recStep = (v == 0 ? -1 : v);
            fclose(sf);
        }
    }
    g_recLastUs = 0;
    g_recFirstUs = 0;
    g_recLastFrameUs = 0;
    g_recCaptureLastUs = 0;
    g_vencPending = g_useHwJpeg ? 1 : 0;   /* 第一帧到了再按尺寸建 VENC */
    g_recWorkerRun = 0;
    g_recWorkerStarted = 0;
    if (!g_useHwJpeg && rec_worker_start() != 0) {
        fclose(g_recFp); g_recFp = NULL; return -1;
    }
    alogd("rec: start -> %s (hw_jpeg=%d)", path, g_vencPending);
    return 0;
}

/* ===== 2026-11-28: 手动 VI->VO 循环（替换 SYS_Bind tunnel，便于取帧快照） ===== */
typedef struct {
    int dev;
    int layer;
    int chn;
    volatile sig_atomic_t run;
    pthread_t tid;
    int started;
} CapCtx_S;
static CapCtx_S g_capCtx[VIPP2VO_NUM];

static void *cap_thread(void *arg)
{
    CapCtx_S *c = (CapCtx_S *)arg;
    VIDEO_FRAME_INFO_S buf;
    while (c->run) {
        memset(&buf, 0, sizeof(buf));
        if (AW_MPI_VI_GetFrame(c->dev, 0, &buf, 200) != SUCCESS) {
            usleep(5 * 1000);
            continue;
        }
        if (g_snapReq) {
            g_snapReq = 0;
            snapshot_try_save(&buf);
        }
        if (g_recToggle) {
            g_recToggle = 0;
            if (g_recFp) rec_stop(); else rec_start();
        }
        buf.VFrame.mOffsetTop = 0;
        buf.VFrame.mOffsetLeft = 0;
        buf.VFrame.mOffsetBottom = (short)buf.VFrame.mHeight;
        buf.VFrame.mOffsetRight = (short)buf.VFrame.mWidth;
        AW_MPI_VO_SendFrame(c->layer, c->chn, &buf, 0);   /* 先送显示，保证预览流畅 */
        if (g_recFp) {
            if (g_vencPending) {
                int w = (int)buf.VFrame.mWidth, h = (int)buf.VFrame.mHeight;
                int q = g_recStep;
                int bitrate;
                g_vencPending = 0;
                /* 录像分辨率档位在硬件路径下变成"码率（画质）档"：
                   1=高清 3Mbps，2=标准 1.5Mbps，3=流畅 0.8Mbps */
                /* 基础码率是按 368x640 调的；按实际分辨率等比放大，
                   否则 720x1280 用 1.5Mbps 会糊成马赛克。 */
                {
                    long long base = (q == 1) ? 3000000LL : ((q == 3) ? 800000LL : 1500000LL);
                    long long px = (long long)w * h;
                    long long br = base * px / (368LL * 640LL);
                    if (br < 400000) br = 400000;
                    if (br > 12000000) br = 12000000;
                    bitrate = (int)br;
                }
                if (venc_jpeg_start(w, h, bitrate, (int)buf.VFrame.mPixelFormat) != 0) {
                    aloge("venc: init fail -> fallback software jpeg");
                    g_useHwJpeg = 0;
                    if (rec_worker_start() != 0) { rec_stop(); }
                } else {
                    g_recW = w; g_recH = h;
                }
            }
            if (g_vencInited) {
                int vr = venc_write_frame(&buf);
                if (vr < 0) {
                    static int s_vencFail = 0;
                    if (++s_vencFail >= 3) {
                        aloge("venc: write fail %d -> fallback software jpeg", vr);
                        venc_jpeg_stop();
                        g_useHwJpeg = 0;
                        /* 已经写了错帧尺寸，简单收尾并让 GUI 拿到文件；下一段录像走软件 */
                        rec_stop();
                    }
                }
            } else if (g_recFp) {
                rec_capture_frame(&buf.VFrame);             /* 软件回退路径 */
            }
        }
        AW_MPI_VI_ReleaseFrame(c->dev, 0, &buf);
    }
    return NULL;
}

static void cap_thread_start(int idx, int dev, int layer, int chn)
{
    CapCtx_S *c = &g_capCtx[idx];
    if (c->started) return;
    c->dev = dev; c->layer = layer; c->chn = chn;
    c->run = 1; c->started = 1;
    if (pthread_create(&c->tid, NULL, cap_thread, c) == 0) {
        alogd("cap thread for vipp[%d] layer[%d] chn[%d] started", dev, layer, chn);
    } else {
        c->started = 0;
        aloge("fatal error! create cap thread fail");
    }
}

static void cap_thread_stop(int idx)
{
    CapCtx_S *c = &g_capCtx[idx];
    if (!c->started) return;
    c->run = 0;
    pthread_join(c->tid, NULL);
    c->started = 0;
}

static int ParseCmdLine(int argc, char **argv, SampleVIRVI2VOCmdLineParam *pCmdLinePara)
{
    alogd("sample_virvi2vo path:[%s], arg number is [%d]", argv[0], argc);
    int ret = 0;
    int i=1;
    memset(pCmdLinePara, 0, sizeof(SampleVIRVI2VOCmdLineParam));
    while(i < argc)
    {
        if(!strcmp(argv[i], "-path"))
        {
            if(++i >= argc)
            {
                aloge("fatal error! use -h to learn how to set parameter!!!");
                ret = -1;
                break;
            }
            if(strlen(argv[i]) >= MAX_FILE_PATH_SIZE)
            {
                aloge("fatal error! file path[%s] too long: [%d]>=[%d]!", argv[i], strlen(argv[i]), MAX_FILE_PATH_SIZE);
            }
            strncpy(pCmdLinePara->mConfigFilePath, argv[i], MAX_FILE_PATH_SIZE-1);
            pCmdLinePara->mConfigFilePath[MAX_FILE_PATH_SIZE-1] = '\0';
        }
        else if(!strcmp(argv[i], "-h"))
        {
            printf("CmdLine param example:\n"
                "\t run -path /home/sample_virvi2vo.conf\n");
            ret = 1;
            break;
        }
        else
        {
            alogd("ignore invalid CmdLine param:[%s], type -h to get how to set parameter!", argv[i]);
        }
        i++;
    }
    return ret;
}

static void LoadVIPP2VOConfig(int idx, VIPP2VOConfig *pVIPP2VOConfig, CONFPARSER_S *pConfParser)
{
    if(0 == idx)
    {
        pVIPP2VOConfig->mIspDev        = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_ISP_DEV, 0);
        pVIPP2VOConfig->mVippDev        = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_VIPP_DEV, 0);
        pVIPP2VOConfig->mCaptureWidth  = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_CAPTURE_WIDTH, 0);
        pVIPP2VOConfig->mCaptureHeight = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_CAPTURE_HEIGHT, 0);
        pVIPP2VOConfig->mDisplayX   = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_X, 0);
        pVIPP2VOConfig->mDisplayY   = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_Y, 0);
        pVIPP2VOConfig->mDisplayWidth  = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_WIDTH, 0);
        pVIPP2VOConfig->mDisplayHeight = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_HEIGHT, 0);
        pVIPP2VOConfig->mLayerNum = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_LAYER_NUM, 0);
    }
    else if(1 == idx)
    {
        pVIPP2VOConfig->mIspDev        = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_ISP_DEV2, 0);
        pVIPP2VOConfig->mVippDev        = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_VIPP_DEV2, 0);
        pVIPP2VOConfig->mCaptureWidth  = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_CAPTURE_WIDTH2, 0);
        pVIPP2VOConfig->mCaptureHeight = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_CAPTURE_HEIGHT2, 0);
        pVIPP2VOConfig->mDisplayX   = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_X2, 0);
        pVIPP2VOConfig->mDisplayY   = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_Y2, 0);
        pVIPP2VOConfig->mDisplayWidth  = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_WIDTH2, 0);
        pVIPP2VOConfig->mDisplayHeight = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_HEIGHT2, 0);
        pVIPP2VOConfig->mLayerNum = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_LAYER_NUM2, 0);
    }
    else if(2 == idx)
    {
        pVIPP2VOConfig->mIspDev        = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_ISP_DEV3, 0);
        pVIPP2VOConfig->mVippDev        = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_VIPP_DEV3, 0);
        pVIPP2VOConfig->mCaptureWidth  = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_CAPTURE_WIDTH3, 0);
        pVIPP2VOConfig->mCaptureHeight = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_CAPTURE_HEIGHT3, 0);
        pVIPP2VOConfig->mDisplayX   = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_X3, 0);
        pVIPP2VOConfig->mDisplayY   = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_Y3, 0);
        pVIPP2VOConfig->mDisplayWidth  = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_WIDTH3, 0);
        pVIPP2VOConfig->mDisplayHeight = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_DISPLAY_HEIGHT3, 0);
        pVIPP2VOConfig->mLayerNum = GetConfParaInt(pConfParser, SAMPLE_VIRVI2VO_KEY_LAYER_NUM3, 0);
    }
    else
    {
        aloge("fatal error! need add vipp[%d] config!", idx);
    }
}

static ERRORTYPE loadSampleVIRVI2VOConfig(SampleVIRVI2VOConfig *pConfig, const char *conf_path)
{
    int ret;
    char *ptr;
    pConfig->mVIPP2VOConfigArray[0].mVippDev = 0;
    pConfig->mVIPP2VOConfigArray[0].mCaptureWidth = 1920;
    pConfig->mVIPP2VOConfigArray[0].mCaptureHeight = 1080;
    pConfig->mVIPP2VOConfigArray[0].mDisplayX = 0;
    pConfig->mVIPP2VOConfigArray[0].mDisplayY = 0;
    pConfig->mVIPP2VOConfigArray[0].mDisplayWidth = 640;
    pConfig->mVIPP2VOConfigArray[0].mDisplayHeight = 360;
    pConfig->mPicFormat = MM_PIXEL_FORMAT_YVU_SEMIPLANAR_420;
    pConfig->mFrameRate = 60;
    pConfig->mTestDuration = 0;
    pConfig->mDispType = VO_INTF_LCD;
    pConfig->mDispSync = VO_OUTPUT_NTSC;
    pConfig->mIspWdrSetting = NORMAL_CFG;
    if(NULL == conf_path)
    {
        alogd("user not set config file. use default test parameter!");
        return SUCCESS;
    }
    CONFPARSER_S stConfParser;
    ret = createConfParser(conf_path, &stConfParser);
    if(ret < 0)
    {
        aloge("load conf fail");
        return FAILURE;
    }
    memset(pConfig, 0, sizeof(SampleVIRVI2VOConfig));
    int i;
    for(i=0;i<VIPP2VO_NUM;i++)
    {
        LoadVIPP2VOConfig(i, &pConfig->mVIPP2VOConfigArray[i], &stConfParser);
    }
    pConfig->mbAddUILayer = (BOOL)GetConfParaInt(&stConfParser, SAMPLE_VIRVI2VO_KEY_ADD_UI_LAYER, 0);
    pConfig->mTestUILayer = GetConfParaInt(&stConfParser, SAMPLE_VIRVI2VO_KEY_UI_TEST_LAYER, 0);
    pConfig->mUIDisplayWidth = GetConfParaInt(&stConfParser, SAMPLE_VIRVI2VO_KEY_UI_DISPLAY_WIDTH, 0);
    pConfig->mUIDisplayHeight = GetConfParaInt(&stConfParser, SAMPLE_VIRVI2VO_KEY_UI_DISPLAY_HEIGHT, 0);

    char *pStrPixelFormat = (char*)GetConfParaString(&stConfParser, SAMPLE_VIRVI2VO_KEY_PIC_FORMAT, NULL);
    if(!strcmp(pStrPixelFormat, "yu12"))
    {
        pConfig->mPicFormat = MM_PIXEL_FORMAT_YUV_PLANAR_420;
    }
    else if(!strcmp(pStrPixelFormat, "yv12"))
    {
        pConfig->mPicFormat = MM_PIXEL_FORMAT_YVU_PLANAR_420;
    }
    else if(!strcmp(pStrPixelFormat, "nv21"))
    {
        pConfig->mPicFormat = MM_PIXEL_FORMAT_YVU_SEMIPLANAR_420;
    }
    else if(!strcmp(pStrPixelFormat, "nv12"))
    {
        pConfig->mPicFormat = MM_PIXEL_FORMAT_YUV_SEMIPLANAR_420;
    }
    else if(!strcmp(pStrPixelFormat, "nv21s"))
    {
        pConfig->mPicFormat = MM_PIXEL_FORMAT_AW_NV21S;
    }
    else
    {
        aloge("fatal error! conf file pic_format is [%s]?", pStrPixelFormat);
        pConfig->mPicFormat = MM_PIXEL_FORMAT_YVU_SEMIPLANAR_420;
    }
    char *pStrDispType = (char*)GetConfParaString(&stConfParser, SAMPLE_VIRVI2VO_KEY_DISP_TYPE, NULL);
    if (!strcmp(pStrDispType, "hdmi"))
    {
        pConfig->mDispType = VO_INTF_HDMI;
        if (pConfig->mVIPP2VOConfigArray[0].mDisplayWidth > 1920)
            pConfig->mDispSync = VO_OUTPUT_3840x2160_30;
        else if (pConfig->mVIPP2VOConfigArray[0].mDisplayWidth > 1280)
            pConfig->mDispSync = VO_OUTPUT_1080P30;
        else
            pConfig->mDispSync = VO_OUTPUT_720P60;
    }
    else if (!strcmp(pStrDispType, "lcd"))
    {
        pConfig->mDispType = VO_INTF_LCD;
        pConfig->mDispSync = VO_OUTPUT_NTSC;
    }
    else if (!strcmp(pStrDispType, "cvbs"))
    {
        pConfig->mDispType = VO_INTF_CVBS;
        pConfig->mDispSync = VO_OUTPUT_NTSC;
    }

    pConfig->mFrameRate = GetConfParaInt(&stConfParser, SAMPLE_VIRVI2VO_KEY_FRAME_RATE, 0);
    pConfig->mTestDuration = GetConfParaInt(&stConfParser, SAMPLE_VIRVI2VO_KEY_TEST_DURATION, 0);

    for(i=0;i<VIPP2VO_NUM;i++)
    {
        alogd("vipp[%d]: captureSize[%dx%d], displayArea[%d,%d,%dx%d]", 
            pConfig->mVIPP2VOConfigArray[i].mVippDev, pConfig->mVIPP2VOConfigArray[i].mCaptureWidth, pConfig->mVIPP2VOConfigArray[i].mCaptureHeight,
            pConfig->mVIPP2VOConfigArray[i].mDisplayX, pConfig->mVIPP2VOConfigArray[i].mDisplayY, pConfig->mVIPP2VOConfigArray[i].mDisplayWidth, pConfig->mVIPP2VOConfigArray[i].mDisplayHeight);
    }
    alogd("dispSync[%d], dispType[%d], frameRate[%d], testDuration[%d]", pConfig->mDispSync, pConfig->mDispType, pConfig->mFrameRate, pConfig->mTestDuration);

    destroyConfParser(&stConfParser);
    return SUCCESS;
}
typedef struct {
    int ae_mode;
    int ae_expOffset;
    int ae_exposure;
    int gain;
    int awb_mode;
    int awb_coltmp;
    int brightness;
    int contrast;
    int saturation;
    int hue;
    unsigned int maxexp;
    unsigned int minexp;
    int sharpness;
}Test_IspParam_S;

Test_IspParam_S param = {0};
void handle_exit(int signo)
{
    alogd("user want to exit!");
    FILE *isp_fp = NULL;
    isp_fp = fopen("./isp_config.txt","w");
    if(isp_fp == NULL)
    {
        printf("open isp config file error!\n");
    }
    else
    {
        fprintf(isp_fp, "ae_mode=%d\n", param.ae_mode);
        fprintf(isp_fp, "ae_expOffset=%d\n", param.ae_expOffset);
        fprintf(isp_fp, "ae_exposure=%d\n", param.ae_exposure);
        fprintf(isp_fp, "gain=%d\n", param.gain);
        fprintf(isp_fp, "awb_mode=%d\n", param.awb_mode);
        fprintf(isp_fp, "awb_coltmp=%d\n", param.awb_coltmp);
        fprintf(isp_fp, "brightness=%d\n", param.brightness);
        fprintf(isp_fp, "contrast=%d\n", param.contrast);
        fprintf(isp_fp, "saturation=%d\n", param.saturation);
        fprintf(isp_fp, "hue=%d\n", param.hue);
        fprintf(isp_fp, "maxexp=%d\n", (int)param.maxexp);
        fprintf(isp_fp, "minexp=%d\n", (int)param.minexp);
        fprintf(isp_fp, "sharpness=%d\n", param.sharpness);
        
        fclose(isp_fp);
    }
    
    if(NULL != pSampleVIRVI2VOContext)
    {
        cdx_sem_up(&pSampleVIRVI2VOContext->mSemExit);
    }
}





void print_menu(void)
{
    printf("\n---------------------\n");
    printf("Please input the num to config ISp \n");
    printf("\t num 1 is the AE_mode\n\t num 2 is the AE_expOffset\n\t num 3 is the AE_exposure\n\t num 4 is the gain\n\t num 5 is AWB_MODE\n\t num 6 is GetColorTemp\n\t num 7 is AE Max Exp\n\t num 8 is AE Min Exp\n\t num 9 is HUE\n\t num 10 is the Brightness\n\t num 11 is the contrast\n\t num 12 is sattuation\n\t num 13 is Sharpness\n\t num 14 is User Region\n\t num 99 is quit\n");
    printf("\n---------------------\n");

}
static ERRORTYPE SampleVirvi2Vo_MPPCallback(void *cookie, MPP_CHN_S *pChn, MPP_EVENT_TYPE event, void *pEventData)
{
    SampleVIRVI2VOContext *pContext = (SampleVIRVI2VOContext*)cookie;
    if(MOD_ID_VIU == pChn->mModId)
    {
        switch(event)
        {
            case MPP_EVENT_VI_TIMEOUT:
            {
                alogd("receive vi timeout. vipp:%d, chn:%d", pChn->mDevId, pChn->mChnId);
                break;
            }
            default:
            {
                aloge("fatal error! unknown event[0x%x] from channel[0x%x][0x%x][0x%x]!", event, pChn->mModId, pChn->mDevId, pChn->mChnId);
                break;
            }
        }
    }
    else
    {
        aloge("fatal error! unknown event[0x%x] from channel[0x%x][0x%x][0x%x]!", event, pChn->mModId, pChn->mDevId, pChn->mChnId);
    }
    return SUCCESS;
}

#define ISP_RUN 1
ERRORTYPE CreateVIPP2VOLink(int idx, SampleVIRVI2VOContext *pContext)
{
    ERRORTYPE result = SUCCESS;
    VIPP2VOConfig *pConfig = &pContext->mConfigPara.mVIPP2VOConfigArray[idx];
    VIPP2VOLinkInfo *pLinkInfo = &pContext->mLinkInfoArray[idx];
    if(0 == pConfig->mCaptureWidth || 0 == pConfig->mCaptureHeight)
    {
        alogd("do not need create link for idx[%d]", idx);
        return result;
    }
    /* create vi channel */
    pLinkInfo->mVIDev = pConfig->mVippDev;
    pLinkInfo->mVIChn = 0;
    alogd("Vipp dev[%d] vir_chn[%d]", pLinkInfo->mVIDev, pLinkInfo->mVIChn);
    ERRORTYPE eRet = AW_MPI_VI_CreateVipp(pLinkInfo->mVIDev);
    if (eRet != SUCCESS)
    {
        aloge("fatal error! AW_MPI_VI CreateVipp:%d failed", pLinkInfo->mVIDev);
        result = FAILURE;
        goto _err0;
    }
    MPPCallbackInfo cbInfo;
    cbInfo.cookie = (void*)pContext;
    cbInfo.callback = (MPPCallbackFuncType)&SampleVirvi2Vo_MPPCallback;
    eRet = AW_MPI_VI_RegisterCallback(pLinkInfo->mVIDev, &cbInfo);
    if (eRet != SUCCESS)
    {
        aloge("fatal error! vipp[%d] RegisterCallback failed", pLinkInfo->mVIDev);
    }
    VI_ATTR_S stAttr;
    eRet = AW_MPI_VI_GetVippAttr(pLinkInfo->mVIDev, &stAttr);
    if (eRet != SUCCESS)
    {
        aloge("fatal error! AW_MPI_VI GetVippAttr failed");
    }
    memset(&stAttr, 0, sizeof(VI_ATTR_S));
    stAttr.type = V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE;
    stAttr.memtype = V4L2_MEMORY_MMAP;
    stAttr.format.pixelformat = map_PIXEL_FORMAT_E_to_V4L2_PIX_FMT(pContext->mConfigPara.mPicFormat);
    stAttr.format.field = V4L2_FIELD_NONE;
    stAttr.format.colorspace = V4L2_COLORSPACE_JPEG;
    stAttr.format.width = pConfig->mCaptureWidth;
    stAttr.format.height =pConfig->mCaptureHeight;
    stAttr.nbufs = 5;//5;
    stAttr.nplanes = 2;
    stAttr.drop_frame_num = 0; // drop 2 second video data, default=0
    stAttr.mbEncppEnable = TRUE;
    /* do not use current param, if set to 1, all this configuration will
     * not be used.
     */
    if(0 == idx)
    {
        stAttr.use_current_win = 0;
    }
    else
    {
        stAttr.use_current_win = 1;
    }
    stAttr.fps = pContext->mConfigPara.mFrameRate;
    eRet = AW_MPI_VI_SetVippAttr(pLinkInfo->mVIDev, &stAttr);
    if (eRet != SUCCESS)
    {
        aloge("fatal error! AW_MPI_VI SetVippAttr:%d failed", pLinkInfo->mVIDev);
    }
#if ISP_RUN
    /* open isp */
    AW_MPI_ISP_Run(pConfig->mIspDev);
#endif
    eRet = AW_MPI_VI_CreateVirChn(pLinkInfo->mVIDev, pLinkInfo->mVIChn, NULL);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! createVirChn[%d] fail!", pLinkInfo->mVIChn);
    }
    eRet = AW_MPI_VI_EnableVipp(pLinkInfo->mVIDev);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! enableVipp fail!");
        result = FAILURE;
        goto _err1;
    }
#if ISP_RUN
    //if enable CONFIG_ENABLE_SENSOR_FLIP_OPTION, flip operations must be after stream_on.
    AW_MPI_VI_SetVippMirror(pLinkInfo->mVIDev, 0);//0,1
    AW_MPI_VI_SetVippFlip(pLinkInfo->mVIDev, 0);//0,1
#endif
    
    /* enable vo layer */
    int hlay0 = 0;
    /*int hwDispChn = 0;
    while(hlay0 < VO_MAX_LAYER_NUM)
    {
        if(SUCCESS == AW_MPI_VO_EnableVideoLayer(hlay0))
        {
            break;
        }
        hwDispChn++;
        hlay0 = HLAY(hwDispChn, 0);
    }
    if(hlay0 >= VO_MAX_LAYER_NUM)
    {
        aloge("fatal error! enable video layer fail!");
    }*/
    hlay0 = pConfig->mLayerNum;
    if(SUCCESS != AW_MPI_VO_EnableVideoLayer(hlay0))
    {
        aloge("fatal error! enable video layer[%d] fail!", hlay0);
        hlay0 = MM_INVALID_LAYER;
        pLinkInfo->mVoLayer = hlay0;
        result = FAILURE;
        goto _err1_5;
    }
    pLinkInfo->mVoLayer = hlay0;
    AW_MPI_VO_GetVideoLayerAttr(pLinkInfo->mVoLayer, &pLinkInfo->mLayerAttr);
    pLinkInfo->mLayerAttr.stDispRect.X = pConfig->mDisplayX;
    pLinkInfo->mLayerAttr.stDispRect.Y = pConfig->mDisplayY;
    pLinkInfo->mLayerAttr.stDispRect.Width = pConfig->mDisplayWidth;
    pLinkInfo->mLayerAttr.stDispRect.Height = pConfig->mDisplayHeight;
    AW_MPI_VO_SetVideoLayerAttr(pLinkInfo->mVoLayer, &pLinkInfo->mLayerAttr);

    /* create vo channel and clock channel. 
    (because frame information has 'pts', there is no need clock channel now) 
    */
    BOOL bSuccessFlag = FALSE;
    pLinkInfo->mVOChn = 0;
    while(pLinkInfo->mVOChn < VO_MAX_CHN_NUM)
    {
        eRet = AW_MPI_VO_CreateChn(pLinkInfo->mVoLayer, pLinkInfo->mVOChn);
        if(SUCCESS == eRet)
        {
            bSuccessFlag = TRUE;
            alogd("create vo channel[%d] success!", pLinkInfo->mVOChn);
            break;
        }
        else if(ERR_VO_CHN_NOT_DISABLE == eRet)
        {
            alogd("vo channel[%d] is exist, find next!", pLinkInfo->mVOChn);
            pLinkInfo->mVOChn++;
        }
        else
        {
            aloge("fatal error! create vo channel[%d] ret[0x%x]!", pLinkInfo->mVOChn, eRet);
            break;
        }
    }
    if(FALSE == bSuccessFlag)
    {
        pLinkInfo->mVOChn = MM_INVALID_CHN;
        aloge("fatal error! create vo channel fail!");
        result = FAILURE;
        goto _err2;
    }
    cbInfo.cookie = (void*)pContext;
    cbInfo.callback = (MPPCallbackFuncType)&SampleVIRVI2VO_VOCallbackWrapper;
    AW_MPI_VO_RegisterCallback(pLinkInfo->mVoLayer, pLinkInfo->mVOChn, &cbInfo);
    AW_MPI_VO_SetChnDispBufNum(pLinkInfo->mVoLayer, pLinkInfo->mVOChn, 2);
    /* bind clock,vo, viChn
    (because frame information has 'pts', there is no need to bind clock channel now)
    */
    /* 手动取帧显示（原 tunnel bind 取不到帧，无法做快照） */

    /* start vo, vi_channel. */
    eRet = AW_MPI_VI_EnableVirChn(pLinkInfo->mVIDev, pLinkInfo->mVIChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! enableVirChn fail!");
        result = FAILURE;
        goto _err3;
    }
    AW_MPI_VO_StartChn(pLinkInfo->mVoLayer, pLinkInfo->mVOChn);
    cap_thread_start(idx, pLinkInfo->mVIDev, pLinkInfo->mVoLayer, pLinkInfo->mVOChn);
    return result;

_err3:
    eRet = AW_MPI_VO_DestroyChn(pLinkInfo->mVoLayer, pLinkInfo->mVOChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! Vo Disable Chn fail!");
    }
_err2:
    eRet = AW_MPI_VO_DisableVideoLayer(pLinkInfo->mVoLayer);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO DisableVideoLayer fail!");
    }
_err1_5:
    eRet = AW_MPI_VI_DestroyVirChn(pLinkInfo->mVIDev, pLinkInfo->mVIChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VI DestoryVirChn fail!");
    }
#if ISP_RUN
    eRet = AW_MPI_ISP_Stop(pConfig->mIspDev);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! ISP Stop fail!");
    }
#endif
_err1:
    eRet = AW_MPI_VI_DestroyVipp(pLinkInfo->mVIDev);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VI DestoryVipp fail!");
    }
_err0:
    return result;

}

ERRORTYPE DestroyVIPP2VOLink(int idx, SampleVIRVI2VOContext *pContext)
{
    ERRORTYPE eRet;
    VIPP2VOConfig *pConfig = &pContext->mConfigPara.mVIPP2VOConfigArray[idx];
    VIPP2VOLinkInfo *pLinkInfo = &pContext->mLinkInfoArray[idx];
    if(0 == pConfig->mCaptureWidth || 0 == pConfig->mCaptureHeight)
    {
        alogd("do not need destroy link for idx[%d]", idx);
        return SUCCESS;
    }
    cap_thread_stop(idx);
    rec_stop();
    /* stop vo channel, vi channel */
    eRet = AW_MPI_VO_StopChn(pLinkInfo->mVoLayer, pLinkInfo->mVOChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO StopChn fail!");
    }
    eRet = AW_MPI_VI_DisableVirChn(pLinkInfo->mVIDev, pLinkInfo->mVIChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VI DisableVirChn fail!");
    }
    eRet = AW_MPI_VO_DestroyChn(pLinkInfo->mVoLayer, pLinkInfo->mVOChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO DisableChn fail!");
    }
    pLinkInfo->mVOChn = MM_INVALID_CHN;
    /* disable vo layer */
    eRet = AW_MPI_VO_DisableVideoLayer(pLinkInfo->mVoLayer);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO DisableChn fail!");
    }
    pLinkInfo->mVoLayer = -1;
    //wait hwdisplay kernel driver processing frame buffer, must guarantee this! Then vdec can free frame buffer.
    usleep(50*1000);

    eRet = AW_MPI_VI_DestroyVirChn(pLinkInfo->mVIDev, pLinkInfo->mVIChn);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VI DestoryVirChn fail!");
    }
#if ISP_RUN
    eRet = AW_MPI_ISP_Stop(pConfig->mIspDev);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO DisableChn fail!");
    }

#endif
    eRet = AW_MPI_VI_DisableVipp(pLinkInfo->mVIDev);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO DisableChn fail!");
    }
    eRet = AW_MPI_VI_DestroyVipp(pLinkInfo->mVIDev);
    if(eRet != SUCCESS)
    {
        aloge("fatal error! VO DisableChn fail!");
    }
    pLinkInfo->mVIDev = MM_INVALID_DEV;
    pLinkInfo->mVIChn = MM_INVALID_CHN;
    return SUCCESS;
}

int DrawFb(SampleVIRVI2VOContext *pContext) 
{ 
    int ret;
    strncpy(pContext->mFbDev.mDev, "/dev/fb0", sizeof(pContext->mFbDev.mDev));
    pContext->mFbDev.mFbFd = open(pContext->mFbDev.mDev, O_RDWR);
    if(pContext->mFbDev.mFbFd<=0)
    {
        aloge("fatal error! fd[%d]<=0", pContext->mFbDev.mFbFd);
    }
    if (-1 == ioctl(pContext->mFbDev.mFbFd, FBIOGET_VSCREENINFO, &pContext->mFbDev.mFbVar))
    {
        aloge("ioctl FBIOGET_VSCREENINFO fail");
        return -1;
    }
    alogd("fb_var_screeninfo: [%d,%d], [%d,%d], [%d,%d], bitsPerPixel[%d], grayscale[%d]", 
        pContext->mFbDev.mFbVar.xres, 
        pContext->mFbDev.mFbVar.yres, 
        pContext->mFbDev.mFbVar.xres_virtual, 
        pContext->mFbDev.mFbVar.yres_virtual, 
        pContext->mFbDev.mFbVar.xoffset, 
        pContext->mFbDev.mFbVar.yoffset, 
        pContext->mFbDev.mFbVar.bits_per_pixel, 
        pContext->mFbDev.mFbVar.grayscale);
    if (-1 == ioctl(pContext->mFbDev.mFbFd, FBIOGET_FSCREENINFO, &pContext->mFbDev.mFbFix))
    {
        aloge("ioctl FBIOGET_FSCREENINFO fail");
        return -1;
    }
    alogd("fb_fix_screeninfo: smem_start[0x%x], smem_len[%ld], pageSize[%d]", pContext->mFbDev.mFbFix.smem_start, pContext->mFbDev.mFbFix.smem_len, getpagesize());
    //map physics address to virtual address
    pContext->mFbDev.mFbMemOffset = pContext->mFbDev.mFbFix.smem_start - (pContext->mFbDev.mFbFix.smem_start&~(getpagesize() - 1));
    pContext->mFbDev.mFbMem = mmap(NULL, pContext->mFbDev.mFbFix.smem_len + pContext->mFbDev.mFbMemOffset, PROT_READ | PROT_WRITE, MAP_SHARED, pContext->mFbDev.mFbFd, 0);
    alogd("mmap: mem:%p, offset:%ld", pContext->mFbDev.mFbMem, pContext->mFbDev.mFbMemOffset);
    if (MAP_FAILED == pContext->mFbDev.mFbMem)
    {
        aloge("mmap error! mem:%p offset:%ld", pContext->mFbDev.mFbMem, pContext->mFbDev.mFbMemOffset);
        return -1;
    }
    
/*
    if(bpp == 18)
    {
        var.red.length = 6;
        var.red.offset = 12;
        var.red.msb_right = 0;

        var.green.length = 6;
        var.green.offset = 6;
        var.green.msb_right = 0;

        var.blue.length = 6;
        var.blue.offset = 0;
        var.blue.msb_right = 0;
    }
    var.bits_per_pixel = bpp;
    
    if(ioctl(fd,FBIOPUT_VSCREENINFO,&var)==-1)
    {
        printf("put screen2 information failure\n");
        return -2;
    }
*/
    char *mem_start = (char*)pContext->mFbDev.mFbMem + pContext->mFbDev.mFbMemOffset;
    unsigned int bytes_per_pixel = pContext->mFbDev.mFbVar.bits_per_pixel >> 3;
    unsigned int pitch = bytes_per_pixel * pContext->mFbDev.mFbVar.xres;
    int x = 0;
    int y = 0;
    int w = pContext->mFbDev.mFbVar.xres;
    int h = pContext->mFbDev.mFbVar.yres;
    int *add = (int *)((char*)pContext->mFbDev.mFbMem + pContext->mFbDev.mFbMemOffset);
    int i;
    for(i=0; i<w*h; i++)
    { 
        if(i < w*h/2)
        {
            *add = 0x7F00FF00;
        }
        else
        {
            *add = 0x7F0000FF;
        }
        add++; 
    } 

//    void *args[2];
//    void *dirty_rect_vir_addr_begin = (mem_start +  pitch*y + bytes_per_pixel*x);
//    void *dirty_rect_vir_addr_end  = (mem_start + pitch * (y+ h));
//    args[0] = dirty_rect_vir_addr_begin;
//    args[1] = dirty_rect_vir_addr_end;
//    ret = ioctl(pContext->mFbDev.nFbFd, FBIO_CACHE_SYNC, args);
//    if(ret != 0)
//    {
//        aloge("fatal error! FBIO CACHE SYNC fail[%d]", ret);
//    }
    pContext->mFbDev.mFbVar.yoffset = 0;
    pContext->mFbDev.mFbVar.reserved[0] = x;
    pContext->mFbDev.mFbVar.reserved[1] = y;
    pContext->mFbDev.mFbVar.reserved[2] = w;
    pContext->mFbDev.mFbVar.reserved[3] = h;
    ret = ioctl(pContext->mFbDev.mFbFd, FBIOPAN_DISPLAY, &pContext->mFbDev.mFbVar);
    if(ret != 0)
    {
        aloge("fatal error! FBIOPAN DISPLAY fail[%d]", ret);
    }

    munmap(pContext->mFbDev.mFbMem, pContext->mFbDev.mFbFix.smem_len + pContext->mFbDev.mFbMemOffset);
    pContext->mFbDev.mFbMem = NULL;

    if(pContext->mFbDev.mFbFd >= 0)
    {
        close(pContext->mFbDev.mFbFd);
        pContext->mFbDev.mFbFd = -1;
    }
    return 0; 
}

static int fillColorToRGBFrame(VIDEO_FRAME_INFO_S *pFrameInfo)
{
    if(pFrameInfo->VFrame.mPixelFormat != MM_PIXEL_FORMAT_RGB_8888)
    {
        aloge("fatal error! pixelFormat[0x%x] is not argb8888!", pFrameInfo->VFrame.mPixelFormat);
        return -1;
    }
    int nFrameBufLen = pFrameInfo->VFrame.mStride[0];
    //memset(pFrameInfo->VFrame.mpVirAddr[0], 0xFF, nFrameBufLen);

    int *add = (int *)pFrameInfo->VFrame.mpVirAddr[0];
    int i;
    for(i=0; i<nFrameBufLen/4; i++)
    { 
        if(i<nFrameBufLen/8)
        {
            *add = 0x5fff0000;
        }
        else
        {
            *add = 0x5f0000ff;
        }
        add++; 
    }
    return 0;
}

int CreateTestUILayer(SampleVIRVI2VOContext *pContext)
{
    int result = 0;
    //test other ui layer
    ERRORTYPE ret;
    pContext->mTestUILayer = pContext->mConfigPara.mTestUILayer;
    ret = AW_MPI_VO_EnableVideoLayer(pContext->mTestUILayer);
    if(ret!=SUCCESS)
    {
        aloge("fatal error! enable video layer fail");
    }
    AW_MPI_VO_GetVideoLayerAttr(pContext->mTestUILayer, &pContext->mTestUILayerAttr);
    pContext->mTestUILayerAttr.stDispRect.X = 0;
    pContext->mTestUILayerAttr.stDispRect.Y = 0;
    pContext->mTestUILayerAttr.stDispRect.Width = pContext->mConfigPara.mUIDisplayWidth;
    pContext->mTestUILayerAttr.stDispRect.Height = pContext->mConfigPara.mUIDisplayHeight;
    AW_MPI_VO_SetVideoLayerAttr(pContext->mTestUILayer, &pContext->mTestUILayerAttr);

    //create bmp frame buffer.
    unsigned int nPhyAddr = 0;
    void *pVirtAddr = NULL;
    unsigned int nFrameBufLen = 0;
    PIXEL_FORMAT_E ePixelFormat = MM_PIXEL_FORMAT_RGB_8888;
    switch(ePixelFormat)
    {
        case MM_PIXEL_FORMAT_RGB_8888:
            nFrameBufLen = pContext->mConfigPara.mUIDisplayWidth*pContext->mConfigPara.mUIDisplayHeight*4;
            break;
        case MM_PIXEL_FORMAT_RGB_1555:
        case MM_PIXEL_FORMAT_RGB_565:
            nFrameBufLen = pContext->mConfigPara.mUIDisplayWidth*pContext->mConfigPara.mUIDisplayHeight*2;
            break;
        default:
            aloge("fatal error! unsupport pixel format:0x%x", ePixelFormat);
            break;
    }
    ret = AW_MPI_SYS_MmzAlloc_Cached(&nPhyAddr, &pVirtAddr, nFrameBufLen);
    if(ret!=SUCCESS)
    {
        aloge("fatal error! ion malloc fail:0x%x",ret);
        goto _err1;
    }
    pContext->mTestUIFrame.mId = 0x21;
    pContext->mTestUIFrame.VFrame.mWidth = pContext->mConfigPara.mUIDisplayWidth;
    pContext->mTestUIFrame.VFrame.mHeight = pContext->mConfigPara.mUIDisplayHeight;
    pContext->mTestUIFrame.VFrame.mField = VIDEO_FIELD_FRAME;
    pContext->mTestUIFrame.VFrame.mPixelFormat = ePixelFormat;
    pContext->mTestUIFrame.VFrame.mPhyAddr[0] = nPhyAddr;
    pContext->mTestUIFrame.VFrame.mpVirAddr[0] = pVirtAddr;
    pContext->mTestUIFrame.VFrame.mStride[0] = nFrameBufLen;
    pContext->mTestUIFrame.VFrame.mOffsetTop = 0;
    pContext->mTestUIFrame.VFrame.mOffsetBottom = pContext->mTestUIFrame.VFrame.mHeight;
    pContext->mTestUIFrame.VFrame.mOffsetLeft = 0;
    pContext->mTestUIFrame.VFrame.mOffsetRight = pContext->mTestUIFrame.VFrame.mWidth;

    //fill color in frame.
    fillColorToRGBFrame(&pContext->mTestUIFrame);
    //create vo channel
    bool bSuccessFlag = false;
    pContext->mTestVOChn = 0;
    while(pContext->mTestVOChn < VO_MAX_CHN_NUM)
    {
        ret = AW_MPI_VO_CreateChn(pContext->mTestUILayer, pContext->mTestVOChn);
        if(SUCCESS == ret)
        {
            bSuccessFlag = true;
            alogd("create vo channel[%d] success!", pContext->mTestVOChn);
            break;
        }
        else if(ERR_VO_CHN_NOT_DISABLE == ret)
        {
            alogd("vo channel[%d] is exist, find next!", pContext->mTestVOChn);
            pContext->mTestVOChn++;
        }
        else
        {
            aloge("fatal error! create vo channel[%d] ret[0x%x]!", pContext->mTestVOChn, ret);
            break;
        }
    }

    if(false == bSuccessFlag)
    {
        pContext->mTestVOChn = MM_INVALID_CHN;
        aloge("fatal error! create vo channel fail!");
        result = -1;
        goto _err1;
    }
    MPPCallbackInfo cbInfo;
    cbInfo.cookie = (void*)pContext;
    cbInfo.callback = (MPPCallbackFuncType)&SampleVIRVI2VO_VOCallbackWrapper;
    AW_MPI_VO_RegisterCallback(pContext->mTestUILayer, pContext->mTestVOChn, &cbInfo);
    AW_MPI_VO_SetChnDispBufNum(pContext->mTestUILayer, pContext->mTestVOChn, 0);

    ret = AW_MPI_VO_StartChn(pContext->mTestUILayer, pContext->mTestVOChn);
    if(ret != SUCCESS)
    {
        aloge("fatal error! vo start chn fail!");
    }
    ret = AW_MPI_VO_SendFrame(pContext->mTestUILayer, pContext->mTestVOChn, &pContext->mTestUIFrame, 0);
    if(ret != SUCCESS)
    {
        aloge("fatal error! send frame to vo fail!");
    }
    return result;

_err1:
    ret = AW_MPI_SYS_MmzFree(pContext->mTestUIFrame.VFrame.mPhyAddr[0], pContext->mTestUIFrame.VFrame.mpVirAddr[0]);
    if(ret != SUCCESS)
    {
        aloge("fatal error! free ion memory fail!");
    }
_err0:
    ret = AW_MPI_VO_DisableVideoLayer(pContext->mTestUILayer);
    if(ret != SUCCESS)
    {
        aloge("fatal error! disable video layer fail!");
    }
    
    return result;
    
}

int DestroyTestUILayer(SampleVIRVI2VOContext *pContext)
{
    ERRORTYPE ret;
    ret = AW_MPI_VO_StopChn(pContext->mTestUILayer, pContext->mTestVOChn);
    if(ret != SUCCESS)
    {
        aloge("fatal error! vo stop chn fail!");
    }
    AW_MPI_VO_DestroyChn(pContext->mTestUILayer, pContext->mTestVOChn);
    ret = AW_MPI_VO_DisableVideoLayer(pContext->mTestUILayer);
    if(ret != SUCCESS)
    {
        aloge("fatal error! disable video layer fail!");
    }
    //wait hwdisplay kernel driver processing frame buffer, must guarantee this! Then we can free frame buffer.
    usleep(50*1000);
    ret = AW_MPI_SYS_MmzFree(pContext->mTestUIFrame.VFrame.mPhyAddr[0], pContext->mTestUIFrame.VFrame.mpVirAddr[0]);
    if(ret != SUCCESS)
    {
        aloge("fatal error! free ion memory fail!");
    }
    return 0;
}

int main(int argc __attribute__((__unused__)), char *argv[] __attribute__((__unused__)))
{
    int result = 0;
    GLogConfig stGLogConfig = 
    {
        .FLAGS_logtostderr = 0,
        .FLAGS_colorlogtostderr = 1,
        .FLAGS_stderrthreshold = _GLOG_INFO,
        .FLAGS_minloglevel = _GLOG_INFO,
        .FLAGS_logbuflevel = -1,
        .FLAGS_logbufsecs = 0,
        .FLAGS_max_log_size = 1,
        .FLAGS_stop_logging_if_full_disk = 1,
    };
    strcpy(stGLogConfig.LogDir, "/tmp/log");
    strcpy(stGLogConfig.InfoLogFileNameBase, "LOG-");
    strcpy(stGLogConfig.LogFileNameExtension, "IPC-");
    log_init(argv[0], &stGLogConfig);
    //int iIspDev = 0;
    //Test_IspParam_S param = {0};
    FILE *fp = fopen("isp_congfig.txt", "r");
    if (NULL != fp)
    {
        //遍历参数文件
        char text[1024];
        while (fgets(text, 1024, fp))
        {
            //解析参数
            char *chr = strchr(text, '=');
            if (NULL == chr)
                continue;
            
            *chr++ = '\0';
            if (0 == strcmp(text, "ae_mode"))
                param.ae_mode = atoi(chr);
            else if (0 == strcmp(text, "ae_expOffset"))
                param.ae_expOffset = atoi(chr);
            else if (0 == strcmp(text, "ae_exposure"))
                param.ae_exposure = atoi(chr);
            else if (0 == strcmp(text, "gain"))
                param.gain = atoi(chr);
            else if (0 == strcmp(text, "awb_mode"))
                param.awb_mode = atoi(chr);
            else if (0 == strcmp(text, "awb_coltmp"))
                param.awb_coltmp = atoi(chr);
            else if (0 == strcmp(text, "brightness"))
                param.brightness = atoi(chr);
            else if (0 == strcmp(text, "contrast"))
                param.contrast = atoi(chr);
            else if (0 == strcmp(text, "saturation"))
                param.saturation = atoi(chr);
            else if (0 == strcmp(text, "maxexp"))
                param.maxexp = atoi(chr);
            else if (0 == strcmp(text, "minexp"))
                param.minexp = atoi(chr);
            else if (0 == strcmp(text, "hue"))
                param.hue = atoi(chr);
            else if (0 == strcmp(text, "sharpness"))
                param.sharpness = atoi(chr);
        }   
        fclose(fp);
    }
        
        
        
    SampleVIRVI2VOContext stContext;

    alogd("sample_virvi2vo running!\n");
    initSampleVIRVI2VOContext(&stContext);
    pSampleVIRVI2VOContext = &stContext;

    /* parse command line param */
    if(ParseCmdLine(argc, argv, &stContext.mCmdLinePara) != 0)
    {
        //aloge("fatal error! command line param is wrong, exit!");
        result = -1;
        goto _exit;
    }
    char *pConfigFilePath;
    if(strlen(stContext.mCmdLinePara.mConfigFilePath) > 0)
    {
        pConfigFilePath = stContext.mCmdLinePara.mConfigFilePath;
    }
    else
    {
        pConfigFilePath = NULL;
    }

    /* parse config file. */
#if 0
    //check folder existence
    char *pDirPath = "/mnt/E";
    struct stat sb;
    int nWaitTotalMs = 0;
    int nWaitItlMs = 100;
    while(1)
    {
        if (stat(pDirPath, &sb) == 0)
        {
            if(S_ISDIR(sb.st_mode))
            {
                break;
            }
        }
        usleep(nWaitItlMs*1000);
        nWaitTotalMs += nWaitItlMs;
    }
    alogd("[%s] is exist, wait [%d]ms\n", pDirPath, nWaitTotalMs);
#endif
    if(loadSampleVIRVI2VOConfig(&stContext.mConfigPara, pConfigFilePath) != SUCCESS)
    {
        aloge("fatal error! no config file or parse conf file fail");
        result = -1;
        goto _exit;
    }

    /* register process function for SIGINT, to exit program. */
    if (signal(SIGINT, handle_exit) == SIG_ERR)
        perror("can't catch SIGSEGV");
    if (signal(SIGUSR1, handle_snap) == SIG_ERR)
        perror("can't catch SIGUSR1");
    if (signal(SIGUSR2, handle_rec) == SIG_ERR)
        perror("can't catch SIGUSR2");

    /* init mpp system */
    memset(&stContext.mSysConf, 0, sizeof(MPP_SYS_CONF_S));
    stContext.mSysConf.nAlignWidth = 32;
    AW_MPI_SYS_SetConf(&stContext.mSysConf);
    result = AW_MPI_SYS_Init();
    if (result) {
        aloge("fatal error! AW_MPI_SYS_Init failed");
        goto sys_init_err;
    }

    //stContext.mIspDev = 0;
    /* enable vo dev */
    stContext.mVoDev = 0;
    AW_MPI_VO_Enable(stContext.mVoDev);
    AW_MPI_VO_AddOutsideVideoLayer(stContext.mUILayer);
    AW_MPI_VO_CloseVideoLayer(stContext.mUILayer); /* close ui layer. */
    VO_PUB_ATTR_S spPubAttr;
    AW_MPI_VO_GetPubAttr(stContext.mVoDev, &spPubAttr);
    spPubAttr.enIntfType = stContext.mConfigPara.mDispType;
    spPubAttr.enIntfSync = stContext.mConfigPara.mDispSync;
    AW_MPI_VO_SetPubAttr(stContext.mVoDev, &spPubAttr);

    int i;
    for(i=0;i<VIPP2VO_NUM;i++)
    {
        CreateVIPP2VOLink(i, &stContext);
#if ISP_RUN
        result = AW_MPI_ISP_SwitchIspConfig(stContext.mConfigPara.mVIPP2VOConfigArray[i].mIspDev, stContext.mConfigPara.mIspWdrSetting);
        if(result != SUCCESS)
        {
            aloge("fatal error! isp switch wdr[%d] fail[%d]", stContext.mConfigPara.mIspWdrSetting, result);
        }
#endif
    }
    if(stContext.mConfigPara.mbAddUILayer)
    {
        CreateTestUILayer(&stContext);
    }

#if 0
    char str[256]  = {0};
    char val[16] = {0};
    int num = 0, vl = 0;

    printf("\033[33m");
    printf("===========ISP test=========\n");
    printf("input <99> & ctrl+c to exit!\n");
    printf("input <1-13> to test\n");
    printf("============================\n");
    printf("\033[0m");                

    RECT_S get_test_rect;
    memset(&get_test_rect, 0, sizeof(RECT_S));

    RECT_S test_rect;
    memset(&test_rect, 0, sizeof(RECT_S));
    while (1)
    {
        print_menu();
        memset(str, 0, sizeof(str));
        memset(val,0,sizeof(val));
        fgets(str, 256, stdin);
        num = atoi(str);
        if (99 == num) {
            printf("break test.\n");
            printf("enter ctrl+c to exit this program.\n");
            break;
        }

        switch (num) {
            case 1://///////
                AW_MPI_ISP_AE_GetMode(stContext.mIspDev,&vl);
                printf("\n---------------AE set mode---the current AE mode = %d\n",vl);
                fgets(val,16,stdin);
                param.ae_mode = atoi(val);
                AW_MPI_ISP_AE_SetMode(stContext.mIspDev,param.ae_mode);//0 ,1---ok
                AW_MPI_ISP_AE_GetMode(stContext.mIspDev,&vl);
                printf("AE mode: after setting  value = %d\r\n", vl);
                break;
            case 2:
                AW_MPI_ISP_AE_GetExposureBias(stContext.mIspDev,&vl);
                printf("\n---------------AE set expOffset---the current AE expOffset bias = %d\n",vl);
                fgets(val,16,stdin);
                param.ae_expOffset = atoi(val);
                AW_MPI_ISP_AE_SetExposureBias(stContext.mIspDev,param.ae_expOffset);//0~8---ok
                AW_MPI_ISP_AE_GetExposureBias(stContext.mIspDev,&vl);
                printf("AE exposure bias: after setting  value = %d\r\n", vl);
                break;
            case 3://////
                AW_MPI_ISP_AE_GetExposure(stContext.mIspDev,&vl);
                printf("\n---------------AE set exposure---the current AE exposure = %d\n",vl);
                fgets(val,16,stdin);
                param.ae_exposure = atoi(val);
                AW_MPI_ISP_AE_SetExposure(stContext.mIspDev,param.ae_exposure);//
                AW_MPI_ISP_AE_GetExposure(stContext.mIspDev,&vl);//
                printf("AE exposure: after setting value = %d\r\n", vl);
                break;
            case 4://///////
                AW_MPI_ISP_AE_GetGain(stContext.mIspDev,&vl);
                printf("\n---------------AE set gain---the current AE gain  = %d\n",vl);
                fgets(val,16,stdin);
                param.gain = atoi(val);
                AW_MPI_ISP_AE_SetGain(stContext.mIspDev,param.gain );//256
                AW_MPI_ISP_AE_GetGain(stContext.mIspDev,&vl);//256
                printf("AE gain: after setting value = %d\r\n", vl);
                break;
            case 5:
                AW_MPI_ISP_AWB_GetMode(stContext.mIspDev,&vl);
                printf("\n---------------AWB  mode---the current AWB mode  = %d\n",vl);
                fgets(val,16,stdin);
                param.awb_mode = atoi(val);
                AW_MPI_ISP_AWB_SetMode(stContext.mIspDev,param.awb_mode);//0,1---ok
                AW_MPI_ISP_AWB_GetMode(stContext.mIspDev,&vl);//0,1
                printf("AWB mode: after setting value = %d\r\n", vl);
                break;
            case 6:
                AW_MPI_ISP_AWB_GetColorTemp(stContext.mIspDev,&vl);
                printf("\n---------------AWB  clolor temperature---the current AWB clolor temperature  = %d\n",vl);
                fgets(val,16,stdin);
                param.awb_coltmp = atoi(val);
                AW_MPI_ISP_AWB_SetColorTemp(stContext.mIspDev,param.awb_coltmp);//0,1,2,3,4,5,6,7, ---ok
                AW_MPI_ISP_AWB_GetColorTemp(stContext.mIspDev,&vl);//0,1,2,3,4,5,6,7,
                printf("AWB clolor temperature: after setting value = %d\r\n", vl);
                break;
#if 0
            case 7:
                AW_MPI_ISP_GetAeMinMaxExp(iIspDev, &param.minexp, &param.maxexp);
                printf("\n---------------AE Max Exp---the current AE Max Exp  = %d\n",param.maxexp);
                fgets(val,16,stdin);
                param.maxexp = atoi(val);
                AW_MPI_ISP_SetAeMinMaxExp(iIspDev, param.minexp, param.maxexp);//
                AW_MPI_ISP_GetAeMinMaxExp(iIspDev, &param.minexp, &param.maxexp);//
                printf("AeMaxExp: after setting MAx value = %d.\r\n", param.maxexp);
                break;
            case 8:
                AW_MPI_ISP_GetAeMinMaxExp(iIspDev, &param.minexp, &param.maxexp);
                printf("\n---------------AE Min Exp---the current AE Min Exp  = %d\n",param.minexp);
                fgets(val,16,stdin);
                param.minexp = atoi(val);
                AW_MPI_ISP_SetAeMinMaxExp(iIspDev, param.minexp, param.maxexp);//
                AW_MPI_ISP_GetAeMinMaxExp(iIspDev, &param.minexp, &param.maxexp);//
                printf("AeMinExp: after setting MIN value = %d.\r\n", param.minexp);
                break;
            case 9:
                AW_MPI_ISP_GetHue(iIspDev,&vl);
                printf("\n---------------HUE  VALUE---the current HUE  VALUE  = %d\n",vl);
                fgets(val,16,stdin);
                param.hue = atoi(val);
                AW_MPI_ISP_SetHue(iIspDev,param.hue);//
                AW_MPI_ISP_GetHue(iIspDev,&vl);//
                printf("HUE: after setting value = %d\r\n", vl);
                break;
#endif
            case 10:
                AW_MPI_ISP_GetBrightness(stContext.mIspDev,&vl);
                printf("\n---------------brightness  VALUE---the current brightness  value  = %d\n",vl);
                fgets(val,16,stdin);
                param.brightness = atoi(val);
                AW_MPI_ISP_SetBrightness(stContext.mIspDev,param.brightness);//0~256
                AW_MPI_ISP_GetBrightness(stContext.mIspDev,&vl);//0~256
                printf("brightness: after setting value = %d\r\n", vl);
                break;
            case 11:
                AW_MPI_ISP_GetContrast(stContext.mIspDev,&vl);
                printf("\n---------------contrast  VALUE---the current contrast  value  = %d\n",vl);
                fgets(val,16,stdin);
                param.contrast = atoi(val);
                AW_MPI_ISP_SetContrast(stContext.mIspDev,param.contrast);//0~256
                AW_MPI_ISP_GetContrast(stContext.mIspDev,&vl);//0~256
                printf("contrast: after setting value = %d\r\n", vl);
                break;
            case 12:
                AW_MPI_ISP_GetSaturation(stContext.mIspDev,&vl);
                printf("\n---------------saturation  VALUE---the current saturation  value  = %d\n",vl);
                fgets(val,16,stdin);
                param.saturation = atoi(val);
                AW_MPI_ISP_SetSaturation(stContext.mIspDev,param.saturation);//0~256
                AW_MPI_ISP_GetSaturation(stContext.mIspDev,&vl);//0~256
                printf("saturation: after setting value = %d\r\n", vl);
                break;
            case 13:
                AW_MPI_ISP_GetSharpness(stContext.mIspDev,&vl);
                printf("\n---------------sharpness  VALUE---the current sharpness  value  = %d\n",vl);
                fgets(val,16,stdin);
                param.sharpness = atoi(val);
                AW_MPI_ISP_SetSharpness(stContext.mIspDev,param.sharpness);//0~256
                AW_MPI_ISP_GetSharpness(stContext.mIspDev,&vl);//0~256
                printf("sharpness: after setting value = %d\r\n", vl);
                break;
            case 14:
                AW_MPI_VO_GetFrameDisplayRegion(stContext.mLinkInfoArray[0].mVoLayer, stContext.mLinkInfoArray[0].mVOChn,&get_test_rect);
                alogd("\n-get-X:%d,Y:%d,W:%d,H:%d-\n",get_test_rect.X,get_test_rect.Y,get_test_rect.Width,get_test_rect.Height);
                alogd("\n\n***Please enter the display region,[X,Y,W,H]****:\n");
                scanf("%d,%d,%d,%d",&test_rect.X,&test_rect.Y,&test_rect.Width,&test_rect.Height);
                alogd("\n\nX:%d  Y:%d  W:%d  H:%d\n\n",test_rect.X, test_rect.Y,test_rect.Width,test_rect.Height);
                AW_MPI_VO_SetFrameDisplayRegion(stContext.mLinkInfoArray[0].mVoLayer,stContext.mLinkInfoArray[0].mVOChn,&test_rect);
                break;
            default:
                printf("intput error.\r\n");
                break;
        }
    }

#endif

    if(stContext.mConfigPara.mTestDuration > 0)
    {
        cdx_sem_down_timedwait(&stContext.mSemExit, stContext.mConfigPara.mTestDuration*1000);
    }
    else
    {
        cdx_sem_down(&stContext.mSemExit);
    }

//    result = AW_MPI_ISP_SetSaveCTX(stContext.mIspDev);
//    if(result != 0)
//    {
//        aloge("fatal error! isp[%d] set save ctx wrong[%d]!", stContext.mIspDev, result);
//    }
//    else
//    {
//        aloge("isp[%d] setSaveCtx success!", stContext.mIspDev);
//    }

    for(i=0;i<VIPP2VO_NUM;i++)
    {
        DestroyVIPP2VOLink(i, &stContext);
    }
    if(stContext.mConfigPara.mbAddUILayer)
    {
        DestroyTestUILayer(&stContext);
    }

    AW_MPI_VO_CloseVideoLayer(stContext.mUILayer);
    AW_MPI_VO_RemoveOutsideVideoLayer(stContext.mUILayer);
    /* disalbe vo dev */
    AW_MPI_VO_Disable(stContext.mVoDev);
    stContext.mVoDev = -1;

    /* exit mpp system */
    AW_MPI_SYS_Exit();
sys_init_err:
_exit:
    destroySampleVIRVI2VOContext(&stContext);
    alogd("%s test result: %s", argv[0], ((0 == result) ? "success" : "fail"));
    log_quit();
    return result;
}

