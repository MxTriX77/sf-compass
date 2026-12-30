// Node referee: extra searches that can be undone. Only for the referee build, never for a patch.
#ifndef PROBE_H_INCLUDED
#define PROBE_H_INCLUDED

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

namespace Probe {

struct H16 {
    int16_t* p;
    int16_t  old;
};
struct C32 {
    uint64_t* p;
    uint64_t  w[4];
};

inline bool             on      = false;  // inside an extra search: log every write
inline bool             enabled = false;
inline int              posIdx  = -1;
inline uint64_t         rng     = 0x9E3779B97F4A7C15ULL;
inline FILE*            out     = nullptr;
inline uint64_t         samples = 0, extraNodes = 0;
inline std::vector<H16> hj;  // overwritten history entries
inline std::vector<C32> tj;  // overwritten TT clusters

// the rule being searched, 0 = the normal one. PROBE_POL=n without PROBE_OUT: rule n everywhere (force.sh)
inline int pol     = std::getenv("PROBE_POL") ? std::atoi(std::getenv("PROBE_POL")) : 0;
inline int refLess = 0;  // reduction taken off in the deciding search

inline void log16(void* p, int16_t v) {
    if (on)
        hj.push_back({static_cast<int16_t*>(p), v});
}
inline void log_cluster(void* c) {
    if (on)
    {
        C32 e;
        e.p = static_cast<uint64_t*>(c);
        std::memcpy(e.w, c, 32);
        tj.push_back(e);
    }
}
inline void rollback() {
    for (size_t i = hj.size(); i-- > 0;)
        *hj[i].p = hj[i].old;
    for (size_t i = tj.size(); i-- > 0;)
        std::memcpy(static_cast<void*>(tj[i].p), tj[i].w, 32);
    hj.clear();
    tj.clear();
}

inline uint64_t next() {
    rng ^= rng << 13;
    rng ^= rng >> 7;
    rng ^= rng << 17;
    return rng >> 20;
}
inline int env(const char* name, int def) {
    const char* s = std::getenv(name);
    return s ? std::atoi(s) : def;
}
// Judge this node? Depth REF_LO to REF_HI, 1 node in 2^REF_SHIFT.
inline bool take(int depth) {
    static const int lo = env("REF_LO", 8), hi = env("REF_HI", 12), sh = env("REF_SHIFT", 5);
    return depth >= lo && depth <= hi && (next() & ((1ULL << sh) - 1)) == 0;
}

// One judged node. ref_an.py and mirror.py read exactly this layout.
constexpr int K = 10;
struct Rec {
    int32_t pos, depth, cut, ttPv, red, alpha, seek, pieces;
    int32_t vT, nT;            // deciding search: value, nodes
    int32_t v[K + 1], n[K + 1];  // per rule: value, nodes
};
constexpr int RULES = 0;  // rules in use, e_ref.py fills this in

inline void start_position() {
    if (++posIdx == 0)
        if (const char* f = std::getenv("PROBE_OUT"))
        {
            out     = std::fopen(f, "wb");
            enabled = out != nullptr;
            rng ^= uint64_t(env("PROBE_SEED", 0)) * 0xD1342543DE82EF95ULL;
        }
}
inline void finish() {
    if (out)
    {
        std::fflush(out);
        std::fprintf(stderr, "PROBE samples %llu extra nodes %llu\n", (unsigned long long) samples,
                     (unsigned long long) extraNodes);
    }
}

}  // namespace Probe

#endif
