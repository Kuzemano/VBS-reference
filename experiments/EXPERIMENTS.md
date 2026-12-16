# Experiments log

Append-only. One entry per experiment, newest at the bottom. Every number must be reproducible from the stated commit + command.
Dev set and metric: `geoloc.evaluate` (official `s(d)` from `Predlog.md` §5).

## Template

```
### <YYYY-MM-DD> <short name>
- Commit: <sha>   Mode: pure | hybrid   Config: <flags / params>
- Command: python -m geoloc.predict ... && python -m scripts.evaluate ...
- Dev overall: score=<x.xxxx>  Acc@50=<>  Acc@100=<>  Acc@500=<>  median d=<> m
- Per K: K1=<> K2=<> K3=<> K4=<> K5=<> K6=<> K7=<>
- Held-out municipality slice: <>   Handmade set: <>
- Candidate recall@1/10/50: <> / <> / <>
- Runtime: <s total>, <ms/query>
- Notes / decision: <kept | reverted, why>
```

---

### 2026-12-16 P3 reference baseline (Predlog §4.1)
- Commit: c8e3b48 (baseline code)   Mode: baseline   Config: BM25 k1=1.2 b=0.75 over concatenated record text; diacritic-free Latin; ul/bul/br removed; top-1
- Data: gazetteer sha256 59713b90…; dev = data/queries/dev.jsonl (P2 generator, seed 20261216; 1,500 queries = 1,150 seen + 350 held-out Гази Баба)
- Command: python -m geoloc.predict --input <dev_in> --output <dev_out> --mode baseline && python -m scripts.evaluate --pred <dev_out>/predictions.jsonl --key data/queries/dev_key.jsonl --group slice
- Dev overall: **score=0.9170** (= reference b)  Acc@50=0.756  Acc@100=0.819  Acc@500=0.930  median d=0.0 m
- Per K: K1=0.9751 (n=277) K2=0.8358 (339) K3=0.9846 (340) K4=0.6511 (50) K5=0.8928 (231) K6=0.9646 (231) K7=0.8005 (32)
- Held-out municipality slice: 0.9089 (n=350); seen 0.9194 (n=1,150).   Handmade set: 0.9577 (n=40)
- Candidate recall@k: not measured for the baseline (P4).
- Runtime: index 0.48 s, 0.16 ms/query (1,500 queries in 0.89 s total, local)
- Notes: K1/K3/K6 are near ceiling on our generator, so the generator is probably easier than the organisers' test (especially the
  hand-collected real subset). Headroom: K4 (old names not used well by plain BM25), K5 (Acc@50 only 0.17: lands near the landmark,
  not the target), K2 typos, K7. Every later component must beat b=0.9170 overall with no K-type worse.
- Data hashes: dev.jsonl sha256 3a554c83…, dev_key.jsonl sha256 b89287f3…; the P2 generator that produced them is committed with P2.
- Reviewer notes (P3 gate):
  - (I7) This baseline is somewhat stronger than §4.1's prose. It indexes all `names.*`, `old_name` and `name:sq`
    included (K4 +0.23, K7 +0.07 vs indexing `name` only), and it collapses the official digraphs zh/sh/ch/kj/gj/dzh
    (K3 +0.05). We keep it as the reference: a stronger b is the conservative choice.
  - (I8) 9.6% of dev queries are exact top-1 ties broken by gazetteer row order. Shuffling the gazetteer gives overall
    0.9149–0.9181 and K4 0.577–0.655.
  - **Gate rule from here on:** "no K worse than baseline" is applied with a tolerance. K1/K2/K3/K5/K6 (n ≥ 230) must
    not drop by more than 0.01. K4 (n=50) and K7 (n=32) are judged by bootstrap CI and not as hard gates.

> **Superseded:** the entry above was measured on dev v1 (sha256 3a554c83…). P2's reviewer fixes regenerated the dev
> set (v2, sha256 f46a5eba…). The reference baseline on dev v2 is recorded below and is the **b used from now on**.

### 2026-12-16 P3 reference baseline on dev v2 (b)
- Commit: 8e6dc1a   Mode: baseline   Config: BM25 k1=1.2 b=0.75, concatenated record text (Predlog §4.1); dev v2 f46a5eba; handmade(templated_institution)=0.9719
- Command: python -m scripts.evaluate --pred C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/dev2_out/predictions.jsonl --key data/queries/dev_key.jsonl --group slice --recall-from C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/dev2_cand.jsonl --runtime-s 1.37 --n-queries 1500 --append-experiments experiments/EXPERIMENTS.md --name 'P3 reference baseline on dev v2 (b)' --commit 8e6dc1a --mode baseline --config 'BM25 k1=1.2 b=0.75, concatenated record text (Predlog §4.1); dev v2 f46a5eba; handmade(templated_institution)=0.9719' --notes 'This is b. Container output byte-identical to local. Per-K gate tolerance as defined above (K4 n=34, K7 n=31 judged by bootstrap CI).'
- Files: key sha256 61b18e5d441bc09d7af6078e6d990c57ab55e3719efec189c5a109cf05bb589b; predictions sha256 cb66ba4816cdc9bcce4e0c0b4a84d5955ce27d5a2478bfcd8e63544fb1b3fdaa
- Dev overall: score=0.9354  Acc@50=0.789  Acc@100=0.846  Acc@500=0.946  median d=0.0 m  (n=1500; missing=0 invalid=0 duplicate=0)
- Per K: K1=0.9796 (n=280) K2=0.8856 (n=343) K3=0.9900 (n=344) K4=0.7789 (n=34) K5=0.8691 (n=234) K6=0.9828 (n=234) K7=0.7941 (n=31)
- Held-out municipality slice: heldout=0.9124 (n=350); seen=0.9424 (n=1150)   Handmade set: n/a
- Candidate recall@1/10/50: 0.7887 / 0.9147 / 0.9853 (n=1500); per K: K1=0.929/0.993/1.000 K2=0.851/0.939/0.991 K3=0.959/0.994/1.000 K4=0.206/0.412/0.912 K5=0.222/0.658/0.932 K6=0.979/0.996/1.000 K7=0.419/0.935/1.000
- Runtime: 1.37 s total, 0.913 ms/query (n=1500)
- Notes / decision: This is b. Container output byte-identical to local. Per-K gate tolerance as defined above (K4 n=34, K7 n=31 judged by bootstrap CI).
