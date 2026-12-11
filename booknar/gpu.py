"""The card's memory, read with `nvidia-smi`, and the free memory each batch size needs."""

import subprocess

TIMEOUT_S = 60
QUERY = ["nvidia-smi", "--query-gpu=memory.total,memory.used", "--format=csv,noheader,nounits"]

# Batch size to free MB needed: the spike's max_memory_allocated() plus 1,000 MB for the CUDA
# context and allocator overhead.
REQUIRED_FREE_MB = {2: 6500, 4: 7800, 6: 9200, 8: 10500}

# Free MB a voice design job needs: batch 2's figure. One 7 s candidate peaked at 4,223 MB allocated.
DESIGN_FREE_MB = REQUIRED_FREE_MB[2]

# Free MB a speakers job and a voices job's descriptions need: Gemma 4 12B in NF4 peaked at 11,600 MB
# allocated on a 6,400-token chapter.
SPEAKERS_FREE_MB = 11600 + 1000

# MB of the card's free memory the narration worker leaves outside PyTorch's cap.
CAP_MARGIN_MB = 1000


def memory_cap(free_mb, total_mb, held_mb=0, margin_mb=CAP_MARGIN_MB):
    """`(cap MB, fraction of total_mb)` for `torch.cuda.set_per_process_memory_fraction`: the free
    memory, plus `held_mb` that this process's PyTorch already reserved, less `margin_mb`. The
    fraction is a float. Raises ValueError when nothing is left."""
    cap = min(free_mb + held_mb, total_mb) - margin_mb
    if cap <= 0:
        raise ValueError(f"{free_mb:,} MB free on the GPU; narration leaves {margin_mb:,} MB of it to "
                         f"other programs and needs more")
    return cap, float(cap / total_mb)


def parse_memory(output):
    """`(total, used)` MB from the first line of `nvidia-smi` CSV output. Raises ValueError."""
    lines = [line for line in output.splitlines() if line.strip()]
    if not lines:
        raise ValueError("nvidia-smi printed nothing")
    try:
        total, used = (int(x.strip()) for x in lines[0].split(","))
    except ValueError:
        raise ValueError(f"cannot read nvidia-smi output {lines[0]!r}") from None
    return total, used


def memory(run=subprocess.run):
    """`(total, used)` MB for the first card. Raises OSError when it cannot read them."""
    try:
        r = run(QUERY, capture_output=True, text=True, timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise OSError(f"nvidia-smi did not answer in {TIMEOUT_S} s") from None
    except OSError as e:
        raise OSError(f"cannot run nvidia-smi: {e}") from None
    if r.returncode != 0:
        raise OSError(f"cannot read GPU memory: nvidia-smi exited {r.returncode}: {r.stderr.strip()}")
    try:
        return parse_memory(r.stdout)
    except ValueError as e:
        raise OSError(str(e)) from None


def required_mb(batch):
    """Free MB that `batch` needs: the figure for the smallest listed batch at or above it, or None."""
    for listed in sorted(REQUIRED_FREE_MB):
        if listed >= batch:
            return REQUIRED_FREE_MB[listed]
    return None


def largest_batch(free_mb):
    """The largest listed batch whose requirement is at most `free_mb`, or None."""
    fits = [b for b, need in REQUIRED_FREE_MB.items() if need <= free_mb]
    return max(fits, default=None)
