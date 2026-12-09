// HBM bandwidth + pattern test for one GPU selected by PCI bus id.
// usage: hbmcheck <bus id e.g. 0000:23:00.0> <passes> [reserve MiB]
#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <vector>
#include <cuda_runtime.h>

#define CK(x) do { cudaError_t ck_ = (x); if (ck_ != cudaSuccess) { \
  printf("CUDA error %s at %s:%d\n", cudaGetErrorString(ck_), __FILE__, __LINE__); exit(3); } } while (0)

__device__ __forceinline__ uint64_t pat(int kind, uint64_t i, uint64_t seed) {
  switch (kind) {
    case 0: return 0ull;
    case 1: return ~0ull;
    case 2: return 0xAAAAAAAAAAAAAAAAull;
    case 3: return 0x5555555555555555ull;
    case 4: return i * 0x9E3779B97F4A7C15ull ^ seed;          // address-based
    default: {                                               // hashed random
      uint64_t x = i + seed * 0xD1B54A32D192ED03ull;
      x ^= x >> 33; x *= 0xff51afd7ed558ccdull; x ^= x >> 33;
      x *= 0xc4ceb9fe1a85ec53ull; x ^= x >> 33; return x;
    }
  }
}

__global__ void fill(uint64_t* p, uint64_t n, uint64_t base, int kind, uint64_t seed) {
  for (uint64_t i = blockIdx.x * (uint64_t)blockDim.x + threadIdx.x; i < n; i += (uint64_t)gridDim.x * blockDim.x)
    p[i] = pat(kind, base + i, seed);
}

__global__ void check(const uint64_t* p, uint64_t n, uint64_t base, int kind, uint64_t seed,
                      unsigned long long* errs) {
  unsigned long long local = 0;
  for (uint64_t i = blockIdx.x * (uint64_t)blockDim.x + threadIdx.x; i < n; i += (uint64_t)gridDim.x * blockDim.x)
    if (p[i] != pat(kind, base + i, seed)) local++;
  if (local) atomicAdd(errs, local);
}

__global__ void copyk(const uint4* __restrict__ a, uint4* __restrict__ b, uint64_t n) {
  for (uint64_t i = blockIdx.x * (uint64_t)blockDim.x + threadIdx.x; i < n; i += (uint64_t)gridDim.x * blockDim.x)
    b[i] = a[i];
}

int main(int argc, char** argv) {
  if (argc < 3) { printf("usage: %s <busid> <passes> [reserveMiB]\n", argv[0]); return 2; }
  int dev; CK(cudaDeviceGetByPCIBusId(&dev, argv[1]));
  int passes = atoi(argv[2]);
  size_t reserve = (argc > 3 ? atoll(argv[3]) : 768) << 20;
  CK(cudaSetDevice(dev));
  cudaDeviceProp pr; CK(cudaGetDeviceProperties(&pr, dev));
  printf("device %d %s bus %s\n", dev, pr.name, argv[1]);

  // bandwidth: 2 x 2 GiB copy, best of 20
  const size_t bw_bytes = 2ull << 30;
  uint4 *a, *b; CK(cudaMalloc(&a, bw_bytes)); CK(cudaMalloc(&b, bw_bytes));
  CK(cudaMemset(a, 1, bw_bytes));
  cudaEvent_t s, e; CK(cudaEventCreate(&s)); CK(cudaEventCreate(&e));
  uint64_t nv = bw_bytes / sizeof(uint4);
  float best = 1e9;
  for (int r = 0; r < 20; r++) {
    CK(cudaEventRecord(s)); copyk<<<pr.multiProcessorCount * 8, 512>>>(a, b, nv); CK(cudaEventRecord(e));
    CK(cudaEventSynchronize(e)); float ms; CK(cudaEventElapsedTime(&ms, s, e)); if (ms < best) best = ms;
  }
  CK(cudaGetLastError());
  printf("copy bandwidth (read+write): %.1f GB/s\n", 2.0 * bw_bytes / (best / 1e3) / 1e9);
  CK(cudaFree(a)); CK(cudaFree(b));

  // pattern test over (free - reserve) in 1 GiB chunks
  size_t freeb, totb; CK(cudaMemGetInfo(&freeb, &totb));
  size_t want = freeb > reserve ? freeb - reserve : 0;
  const size_t chunk = 1ull << 30;
  std::vector<uint64_t*> bufs;
  for (size_t got = 0; got + chunk <= want; got += chunk) {
    uint64_t* p; if (cudaMalloc(&p, chunk) != cudaSuccess) { cudaGetLastError(); break; } bufs.push_back(p);
  }
  printf("pattern test: %zu GiB of %.1f GiB, %d passes\n", bufs.size(), totb / 1073741824.0, passes);
  unsigned long long* derr; CK(cudaMalloc(&derr, sizeof *derr));
  unsigned long long total = 0;
  uint64_t n = chunk / 8;
  for (int ps = 0; ps < passes; ps++) {
    for (int kind = 0; kind < 6; kind++) {
      uint64_t seed = 0x1234567ull + ps * 7919 + kind;
      for (size_t c = 0; c < bufs.size(); c++) fill<<<pr.multiProcessorCount * 8, 512>>>(bufs[c], n, c * n, kind, seed);
      CK(cudaDeviceSynchronize());
      CK(cudaMemset(derr, 0, sizeof *derr));
      for (size_t c = 0; c < bufs.size(); c++) check<<<pr.multiProcessorCount * 8, 512>>>(bufs[c], n, c * n, kind, seed, derr);
      CK(cudaDeviceSynchronize());
      unsigned long long h; CK(cudaMemcpy(&h, derr, sizeof h, cudaMemcpyDeviceToHost));
      total += h;
      if (h) printf("pass %d pattern %d: %llu mismatched words\n", ps, kind, h);
    }
    printf("pass %d done, errors so far %llu\n", ps, total); fflush(stdout);
  }
  for (size_t c = 0; c < bufs.size(); c++) CK(cudaFree(bufs[c]));
  {
    uint4 *a2, *b2; CK(cudaMalloc(&a2, bw_bytes)); CK(cudaMalloc(&b2, bw_bytes));
    float best2 = 1e9;
    for (int r = 0; r < 100; r++) {
      CK(cudaEventRecord(s)); copyk<<<pr.multiProcessorCount * 8, 512>>>(a2, b2, nv); CK(cudaEventRecord(e));
      CK(cudaEventSynchronize(e)); float ms; CK(cudaEventElapsedTime(&ms, s, e)); if (ms < best2) best2 = ms;
    }
    printf("copy bandwidth after test, best of 100: %.1f GB/s\n", 2.0 * bw_bytes / (best2 / 1e3) / 1e9);
  }
  printf("RESULT errors=%llu\n", total);
  return total ? 1 : 0;
}
