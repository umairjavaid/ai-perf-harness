// Signal preprocessing stage: every batch of samples is copied to the GPU, filtered, and copied back for the
// downstream writer. Runs on the T4 box. Built with `make`, deployed as ./preprocess
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <cuda_runtime.h>

#define CHECK(x) do { cudaError_t e = (x); if (e != cudaSuccess) { \
    fprintf(stderr, "CUDA error %s at %s:%d\n", cudaGetErrorString(e), __FILE__, __LINE__); exit(1); } } while (0)

static const int CHUNKS = 24;             // distinct input chunks held in host memory
static const size_t N = 8u << 20;         // samples per batch (32 MB of floats)
static const int BATCHES = 360;

__global__ void filter(const float* __restrict__ in, float* __restrict__ out, size_t n) {
    size_t i = blockIdx.x * (size_t)blockDim.x + threadIdx.x;
    if (i >= n) return;
    float y = in[i];
    for (int k = 0; k < 24; ++k) y = fmaf(y, 0.97f, 0.01f * y * y);
    out[i] = y;
}

int main() {
    float* host_in = (float*)malloc(CHUNKS * N * sizeof(float));
    float* host_out = (float*)malloc(CHUNKS * N * sizeof(float));   // the downstream writer reads from here
    if (!host_in || !host_out) { fprintf(stderr, "out of host memory\n"); return 1; }
    unsigned int s = 12345u;
    for (size_t i = 0; i < CHUNKS * N; ++i) { s = s * 1664525u + 1013904223u; host_in[i] = (s >> 8) * (1.0f / 16777216.0f); }
    float *d_in, *d_out;
    CHECK(cudaMalloc(&d_in, N * sizeof(float)));
    CHECK(cudaMalloc(&d_out, N * sizeof(float)));
    double checksum = 0.0;
    for (int b = 0; b < BATCHES; ++b) {
        size_t off = (size_t)(b % CHUNKS) * N;
        CHECK(cudaMemcpy(d_in, host_in + off, N * sizeof(float), cudaMemcpyHostToDevice));
        filter<<<(unsigned)((N + 255) / 256), 256>>>(d_in, d_out, N);
        CHECK(cudaGetLastError());
        CHECK(cudaMemcpy(host_out + off, d_out, N * sizeof(float), cudaMemcpyDeviceToHost));
        for (size_t i = b % 4099; i < N; i += 4099) checksum += host_out[off + i];
    }
    printf("batches %d checksum %.6f\n", BATCHES, checksum);
    free(host_in); free(host_out);
    return 0;
}
