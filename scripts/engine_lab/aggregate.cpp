// A single bounded aggregate over Arrow buffers. The caller owns every buffer.
// All money is integer cents. Missing returns mean zero, never missing sales.
#include <algorithm>
#include <cstdint>

struct Totals {
    int64_t orders, gross, net, returned, high;
};

template<bool nullable>
static bool reduce(const int32_t *key, const int32_t *gross, const int32_t *refund,
                   const uint8_t *valid, int start, int end, int floor, int groups,
                   Totals *out) {
    for (int i = start; i < end; ++i) {
        if (gross[i] < floor) continue;
        if (key[i] < 0 || key[i] >= groups) return false;
        Totals &t = out[key[i]];
        const bool missing = nullable && !(valid[i / 8] & (1u << (i % 8)));
        const int64_t credit = missing ? 0 : refund[i];
        const int64_t sale = gross[i];
        t.orders++;
        t.gross += sale;
        t.net += sale - credit;
        t.returned += credit > 0;
        t.high += sale - credit >= 15000;
    }
    return true;
}

// Slice on byte boundaries. Mark each vector with its actual dispatch decision.
// Arrow may allocate a bitmap even for a completely valid vector.
extern "C" int aggregate(const int32_t *key, const int32_t *gross, const int32_t *refund,
                         const uint8_t *valid, int rows, int width, int floor,
                         int groups, Totals *out, uint8_t *trace) {
    if (width <= 0 || width % 8 || rows < 0 || rows > 65536) return -1;
    for (int start = 0; start < rows; start += width) {
        const int end = std::min(start + width, rows);
        bool checked = false;
        if (valid) {
            for (int j = start / 8; j < end / 8; ++j) {
                if (valid[j] != 255) { checked = true; break; }
            }
            if (end % 8) {
                const int mask = (1 << (end % 8)) - 1;
                checked |= (valid[end / 8] & mask) != mask;
            }
        }
        trace[start / width] = checked;
        const bool ok = checked
            ? reduce<true>(key, gross, refund, valid, start, end, floor, groups, out)
            : reduce<false>(key, gross, refund, valid, start, end, floor, groups, out);
        if (!ok) return -2;
    }
    return 0;
}
