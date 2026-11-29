# Synthetic performance baseline

Recorded 2026-11-29 on Linux x86_64 with CPython 3.12.13, an Intel Core
i7-10875H (8 cores / 16 threads), sist2 4.2.3, Presidio Analyzer 2.2.366,
spaCy 3.8.18, and the pinned English and Spanish 3.8.0 models.

The corpus contained 1,000 synthetic plain-text files. Each held a synthetic
NIF example, Unicode text, and 0–31 repeats of a Unicode filler phrase. No user
files or real personal data were used. The fresh scan index was 1,015,808 bytes;
after plugin state and tags it was 1,933,312 bytes, an increase of 917,504 bytes
(90.3%) for this small corpus.

| Run | Documents | Analyzer calls | Cache hits | Tag sync | Plugin time | Wall time | Observed child peak RSS |
|---|---:|---:|---:|---:|---:|---:|---:|
| Cold | 1,000 | 1,000 | 0 | 0.048 s | 20.654 s | 21.54 s | 398,252 KiB |
| Warm | 1,000 | 0 | 1,000 | 0.000 s | 1.024 s | 1.93 s | 394,744 KiB |

Wall time and peak child RSS were measured with a short Python `subprocess`
wrapper using `time.monotonic()` and `resource.getrusage(RUSAGE_CHILDREN)`.
Plugin time, tag synchronization time, counts, and cache ratio came from
`--stats`. This measures one small local corpus on one machine; it is not a
production throughput or accuracy guarantee. No 10,000-document run was made.

Reproduce with the same pinned binaries and generated fixture:

```sh
python3 - <<'PY'
from pathlib import Path
root = Path('/tmp/sist2-presidio-benchmark/corpus')
root.mkdir(parents=True, exist_ok=True)
for index in range(1000):
    filler = ' Synthetic words with Unicode á界.' * (index % 32)
    text = f'Synthetic document {index}. NIF 12345678Z.{filler}\n'
    (root / f'doc-{index:04d}.txt').write_text(text, encoding='utf-8')
PY

/tmp/sist2-4.2.3 scan --content-size 65536 --threads 2 \
  -o /tmp/sist2-presidio-benchmark/benchmark.sist2 \
  /tmp/sist2-presidio-benchmark/corpus
./run.sh /tmp/sist2-presidio-benchmark/benchmark.sist2 --stats
./run.sh /tmp/sist2-presidio-benchmark/benchmark.sist2 --stats
```
