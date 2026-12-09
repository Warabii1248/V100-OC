/* cuprobe (SCRIPT-SPEC-P.md section 8): the CUDA driver API one step at a time, every step logged and fsynced, so that after a hang the last line of the log says in which step
 * it happened.  Only the driver API is used (no runtime, no NVML).  It touches nothing but the VRAM it allocates itself.
 *
 *   build (sub PC, CUDA 12.4, nvcc 12.4.131):  nvcc -O2 -o cuprobe cuprobe.c -lcuda
 *   run:                                       cuprobe <PCI bus id> <log file>        e.g.  cuprobe 0000:23:00.0 ~/fbr-test/cuprobe-k3p-123456.log
 *
 * The log file is created (truncated) first, and its directory is fsynced once, so that the name of the file survives a hang of the host.  Before every step
 *   S<n> <name> start <time>
 * is written (fflush + fsync), after it
 *   S<n> <name> ok rc=<rc>
 * (S0 also says the driver API version).  The last line is `CUPROBE OK` (exit 0) or `CUPROBE FAIL S<n> rc=<rc>` (exit 1; rc = the CUresult, or -1 when a value read back is not the
 * value written).  A last line that is still `S<n> ... start` means the process hung inside that step (or was killed at the limit of the caller).
 *
 * What the steps are (a reading aid):  S1 cuInit creates the RM client (and also counts the PG500: harmless);  S3 cuCtxCreate makes the RM write its context structures into
 * the VRAM;  S5..S7 make the GPU engines read and write the VRAM (S5/S6 4 KiB, S7 64 MiB with the first and the last 4 KiB read back).
 *
 * Exit codes: 0 OK, 1 a step failed (CUPROBE FAIL), 2 usage or the log file cannot be created.
 * The source is valid C and C++ (nvcc may take a .c file either way). */
#define _POSIX_C_SOURCE 200809L
#include <cuda.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static FILE *lg;

static double now_s(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (double)ts.tv_sec + (double)ts.tv_nsec / 1e9;
}

static void sync_log(void)
{
    fflush(lg);
    fsync(fileno(lg));
}

static void fsync_dir_of(const char *path)
{
    char dir[4096];
    const char *slash = strrchr(path, '/');
    int fd;
    if (slash == NULL) {
        strcpy(dir, ".");
    } else if (slash == path) {
        strcpy(dir, "/");
    } else {
        size_t n = (size_t)(slash - path);
        if (n >= sizeof dir)
            return;
        memcpy(dir, path, n);
        dir[n] = '\0';
    }
    fd = open(dir, O_RDONLY);
    if (fd >= 0) {
        fsync(fd);
        close(fd);
    }
}

static void step_start(int n, const char *name)
{
    fprintf(lg, "S%d %s start %.6f\n", n, name, now_s());
    sync_log();
}

static void step_ok(int n, const char *name, const char *extra)
{
    fprintf(lg, "S%d %s ok rc=0%s\n", n, name, extra);
    sync_log();
}

static void fail(int n, int rc)
{
    fprintf(lg, "CUPROBE FAIL S%d rc=%d\n", n, rc);
    sync_log();
    exit(1);
}

#define CALL(n, call)                                         \
    do {                                                      \
        CUresult rc_ = (call);                                \
        if (rc_ != CUDA_SUCCESS)                              \
            fail((n), (int)rc_);                              \
    } while (0)

/* the host words of a block copied back from the VRAM must all be `want` */
static int all_words(const unsigned int *p, size_t words, unsigned int want)
{
    size_t i;
    for (i = 0; i < words; i++)
        if (p[i] != want)
            return 0;
    return 1;
}

int main(int argc, char **argv)
{
    const unsigned int PAT4K = 0x5A5A5A5Au;
    const unsigned int PAT64M = 0xA5A5A5A5u;
    const size_t BIG = (size_t)64 << 20;          /* 64 MiB */
    const size_t EDGE = 4096;                     /* the first and the last 4 KiB of it are read back */
    int version = 0;
    char extra[64];
    CUdevice dev;
    CUcontext ctx;
    CUdeviceptr small = 0, big = 0;
    unsigned int word = 0;
    unsigned int *edge;

    if (argc != 3) {
        fprintf(stderr, "usage: %s <PCI bus id> <log file>\n", argv[0]);
        return 2;
    }
    lg = fopen(argv[2], "w");
    if (lg == NULL) {
        fprintf(stderr, "cuprobe: cannot create %s\n", argv[2]);
        return 2;
    }
    sync_log();
    fsync_dir_of(argv[2]);
    edge = (unsigned int *)malloc(EDGE);
    if (edge == NULL) {
        fprintf(stderr, "cuprobe: out of memory\n");
        return 2;
    }

    step_start(0, "cuDriverGetVersion");
    CALL(0, cuDriverGetVersion(&version));
    snprintf(extra, sizeof extra, " version=%d", version);
    step_ok(0, "cuDriverGetVersion", extra);

    step_start(1, "cuInit");
    CALL(1, cuInit(0));
    step_ok(1, "cuInit", "");

    step_start(2, "cuDeviceGetByPCIBusId");
    CALL(2, cuDeviceGetByPCIBusId(&dev, argv[1]));
    step_ok(2, "cuDeviceGetByPCIBusId", "");

    step_start(3, "cuCtxCreate");
    CALL(3, cuCtxCreate(&ctx, 0, dev));
    step_ok(3, "cuCtxCreate", "");

    step_start(4, "cuMemAlloc4K");
    CALL(4, cuMemAlloc(&small, 4096));
    step_ok(4, "cuMemAlloc4K", "");

    step_start(5, "cuMemsetD32+cuCtxSynchronize");
    CALL(5, cuMemsetD32(small, PAT4K, 4096 / 4));
    CALL(5, cuCtxSynchronize());
    step_ok(5, "cuMemsetD32+cuCtxSynchronize", "");

    step_start(6, "cuMemcpyDtoH4+check");
    CALL(6, cuMemcpyDtoH(&word, small, 4));
    if (word != PAT4K)
        fail(6, -1);
    step_ok(6, "cuMemcpyDtoH4+check", "");

    step_start(7, "64MiB");
    CALL(7, cuMemAlloc(&big, BIG));
    CALL(7, cuMemsetD32(big, PAT64M, BIG / 4));
    CALL(7, cuCtxSynchronize());
    CALL(7, cuMemcpyDtoH(edge, big, EDGE));
    if (!all_words(edge, EDGE / 4, PAT64M))
        fail(7, -1);
    CALL(7, cuMemcpyDtoH(edge, big + (BIG - EDGE), EDGE));
    if (!all_words(edge, EDGE / 4, PAT64M))
        fail(7, -1);
    step_ok(7, "64MiB", "");

    step_start(8, "free+cuCtxDestroy");
    CALL(8, cuMemFree(big));
    CALL(8, cuMemFree(small));
    CALL(8, cuCtxDestroy(ctx));
    step_ok(8, "free+cuCtxDestroy", "");

    fprintf(lg, "CUPROBE OK\n");
    sync_log();
    fclose(lg);
    free(edge);
    return 0;
}
