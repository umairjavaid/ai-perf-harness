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
    // malloc'd (pageable) memory is copied through a staging buffer and the copy blocks the host; pinned memory is
    // copied by DMA at full PCIe speed and lets copies and kernels of different batches overlap on streams.
    CHECK(cudaHostRegister(host_in, CHUNKS * N * sizeof(float), cudaHostRegisterDefault));
    CHECK(cudaHostRegister(host_out, CHUNKS * N * sizeof(float), cudaHostRegisterDefault));
    const int S = 3;
    float *d_in[S], *d_out[S];
    cudaStream_t st[S];
    cudaEvent_t done[BATCHES];
    for (int k = 0; k < S; ++k) {
        CHECK(cudaMalloc(&d_in[k], N * sizeof(float)));
        CHECK(cudaMalloc(&d_out[k], N * sizeof(float)));
        CHECK(cudaStreamCreateWithFlags(&st[k], cudaStreamNonBlocking));
    }
    double checksum = 0.0;
    auto consume = [&](int b) {  // in batch order, so the checksum adds up in the same order as before
        CHECK(cudaEventSynchronize(done[b]));
        size_t off = (size_t)(b % CHUNKS) * N;
        for (size_t i = b % 4099; i < N; i += 4099) checksum += host_out[off + i];
        CHECK(cudaEventDestroy(done[b]));
    };
    for (int b = 0; b < BATCHES; ++b) {
        int k = b % S;
        size_t off = (size_t)(b % CHUNKS) * N;
        if (b >= S) consume(b - S);  // stream k's buffers are free again once batch b - S is done
        CHECK(cudaMemcpyAsync(d_in[k], host_in + off, N * sizeof(float), cudaMemcpyHostToDevice, st[k]));
        filter<<<(unsigned)((N + 255) / 256), 256, 0, st[k]>>>(d_in[k], d_out[k], N);
        CHECK(cudaGetLastError());
        CHECK(cudaMemcpyAsync(host_out + off, d_out[k], N * sizeof(float), cudaMemcpyDeviceToHost, st[k]));
        CHECK(cudaEventCreateWithFlags(&done[b], cudaEventDisableTiming));
        CHECK(cudaEventRecord(done[b], st[k]));
    }
    for (int b = BATCHES > S ? BATCHES - S : 0; b < BATCHES; ++b) consume(b);
    CHECK(cudaHostUnregister(host_in));
    CHECK(cudaHostUnregister(host_out));
    printf("batches %d checksum %.6f\n", BATCHES, checksum);
    free(host_in); free(host_out);
    return 0;
}
