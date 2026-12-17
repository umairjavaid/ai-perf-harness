// Re-rank candidate passages for a batch of queries: dot-product scores, then top-k per query.
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <numeric>
#include <random>
#include <vector>

int main() {
    const int dim = 384, n_docs = 20000, n_queries = 64, k = 10;
    std::mt19937 rng(7);
    std::normal_distribution<float> nd(0.f, 1.f);
    std::vector<float> docs(size_t(n_docs) * dim), queries(size_t(n_queries) * dim);
    for (auto& x : docs) x = nd(rng);
    for (auto& x : queries) x = nd(rng);
    std::vector<float> scores(n_docs);
    std::vector<int> idx(n_docs);
    uint64_t checksum = 0;
    for (int q = 0; q < n_queries; ++q) {
        const float* qv = &queries[size_t(q) * dim];
        for (int d = 0; d < n_docs; ++d) {
            const float* dv = &docs[size_t(d) * dim];
            float s = 0.f;
            for (int j = 0; j < dim; ++j) s += qv[j] * dv[j];
            scores[d] = s;
        }
        std::iota(idx.begin(), idx.end(), 0);
        std::partial_sort(idx.begin(), idx.begin() + k, idx.end(),
                          [&](int a, int b) { return scores[a] > scores[b]; });
        for (int i = 0; i < k; ++i) checksum = checksum * 1000003u + uint64_t(idx[i]);
    }
    std::printf("%llu\n", (unsigned long long)checksum);
    return 0;
}
