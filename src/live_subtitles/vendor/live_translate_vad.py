"""Confidence-valley search from LiveTranslate 190ef027, MIT. See LiveTranslate-LICENSE.txt."""
import logging

log = logging.getLogger(__name__)


def find_best_split_index(confidence_history, threshold) -> int:
    """Find the best chunk index to split at using smoothed confidence.
    A sliding window average reduces single-chunk noise, then we find
    the center of the lowest valley. Works even when the speaker never
    fully pauses (e.g. fast commentary).
    Returns -1 if no usable split point found."""
    n = len(confidence_history)
    if n < 4:
        return -1

    # Smooth confidence with a sliding window (~160ms = 5 chunks at 32ms)
    smooth_win = min(5, n // 2)
    smoothed = []
    for i in range(n):
        lo = max(0, i - smooth_win // 2)
        hi = min(n, i + smooth_win // 2 + 1)
        smoothed.append(sum(confidence_history[lo:hi]) / (hi - lo))

    # Search in the latter 70% of the buffer (avoid splitting too early)
    search_start = max(1, n * 3 // 10)

    # Find global minimum in smoothed curve
    min_val = float("inf")
    min_idx = -1
    for i in range(search_start, n):
        if smoothed[i] <= min_val:
            min_val = smoothed[i]
            min_idx = i

    if min_idx <= 0:
        return -1

    # Check if this is a meaningful dip
    avg_conf = sum(smoothed[search_start:]) / max(1, n - search_start)
    dip_ratio = min_val / max(avg_conf, 1e-6)

    if min_val < threshold or dip_ratio < 0.8:
        log.debug(
            f"Split point at chunk {min_idx}/{n}: "
            f"smoothed={min_val:.3f}, avg={avg_conf:.3f}, dip_ratio={dip_ratio:.2f}"
        )
        return min_idx

    # Fallback: any point below average is better than hard cut
    if min_val < avg_conf:
        log.debug(
            f"Split point (fallback) at chunk {min_idx}/{n}: "
            f"smoothed={min_val:.3f}, avg={avg_conf:.3f}"
        )
        return min_idx

    return -1
