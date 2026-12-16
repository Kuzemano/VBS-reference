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

### 2026-12-16 P4 ladder A: BM25F fields + hn (dev v2)
- Commit: 707aa1b   Mode: pure   Config: --mode pure --variant A: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); no alias dedup, no address-name clear, no street-alias propagation, no n-gram
- Command: python -m scripts.evaluate --pred C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/out_A_dev/predictions.jsonl --key data/queries/dev_key.jsonl --group slice --recall-from C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/cand_A_dev.jsonl --runtime-s 1.37 --n-queries 1500 --append-experiments experiments/EXPERIMENTS.md --name 'P4 ladder A: BM25F fields + hn (dev v2)' --commit '707aa1b' --mode pure --config '--mode pure --variant A: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); no alias dedup, no address-name clear, no street-alias propagation, no n-gram' --notes 'Handmade(templated_institution)=0.9973 (n=40); stress=0.9414 (n=1500). Ablation step, not a submission. Overall +0.0117 vs baseline, paired 95% CI [+0.0035,+0.0197]. K4 DROPS to 0.5881 (vs 0.7789; CI [-0.343,-0.055]): old_name lives only on street records and without propagation the fielded index loses what the concatenated baseline gets for free; fixed in C.'
- Files: key sha256 61b18e5d441bc09d7af6078e6d990c57ab55e3719efec189c5a109cf05bb589b; predictions sha256 e6dc41e7b331419c74dd2016b6bcebe0589903b73b411ab6aeee8fbd23af211c
- Dev overall: score=0.9470  Acc@50=0.818  Acc@100=0.869  Acc@500=0.955  median d=0.0 m  (n=1500; missing=0 invalid=0 duplicate=0)
- Per K: K1=0.9980 (n=280) K2=0.8965 (n=343) K3=0.9971 (n=344) K4=0.5881 (n=34) K5=0.9081 (n=234) K6=0.9828 (n=234) K7=0.9079 (n=31)
- Held-out municipality slice: heldout=0.9379 (n=350); seen=0.9498 (n=1150)   Handmade set: n/a
- Candidate recall@1/10/50: 0.8180 / 0.9247 / 0.9867 (n=1500); per K: K1=0.968/1.000/1.000 K2=0.872/0.950/0.994 K3=0.983/1.000/1.000 K4=0.206/0.471/0.941 K5=0.239/0.675/0.932 K6=0.979/0.991/1.000 K7=0.871/1.000/1.000
- Runtime: not measured for this ablation step (an earlier copy of the baseline runtime was removed; see step D)
- Notes / decision: Handmade(templated_institution)=0.9973 (n=40); stress=0.9414 (n=1500). Ablation step, not a submission. Overall +0.0117 vs baseline, paired 95% CI [+0.0035,+0.0197]. K4 DROPS to 0.5881 (vs 0.7789; CI [-0.343,-0.055]): old_name lives only on street records and without propagation the fielded index loses what the concatenated baseline gets for free; fixed in C.

### 2026-12-16 P4 ladder B: + alias dedup, address-name clear (dev v2)
- Commit: 707aa1b   Mode: pure   Config: --mode pure --variant B: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); alias dedup + address name cleared when equal to street+hn; no propagation, no n-gram
- Command: python -m scripts.evaluate --pred C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/out_B_dev/predictions.jsonl --key data/queries/dev_key.jsonl --group slice --recall-from C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/cand_B_dev.jsonl --runtime-s 1.26 --n-queries 1500 --append-experiments experiments/EXPERIMENTS.md --name 'P4 ladder B: + alias dedup, address-name clear (dev v2)' --commit '707aa1b' --mode pure --config '--mode pure --variant B: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); alias dedup + address name cleared when equal to street+hn; no propagation, no n-gram' --notes 'Handmade=0.9993; stress=0.9486. Overall +0.0180, CI [+0.0104,+0.0269]. K4 still below baseline (0.6864, CI [-0.213,+0.016]), fixed in C. Dedup and name-clear lift K1 .998, K6 .991, K7 .931, held-out .9625.'
- Files: key sha256 61b18e5d441bc09d7af6078e6d990c57ab55e3719efec189c5a109cf05bb589b; predictions sha256 8e6ebb29d70f534b73a6b6f899d6ec35f2aacf90d23f55d55599a58e25e610f7
- Dev overall: score=0.9534  Acc@50=0.812  Acc@100=0.872  Acc@500=0.964  median d=0.0 m  (n=1500; missing=0 invalid=0 duplicate=0)
- Per K: K1=0.9977 (n=280) K2=0.8968 (n=343) K3=0.9990 (n=344) K4=0.6864 (n=34) K5=0.9197 (n=234) K6=0.9914 (n=234) K7=0.9312 (n=31)
- Held-out municipality slice: heldout=0.9625 (n=350); seen=0.9506 (n=1150)   Handmade set: n/a
- Candidate recall@1/10/50: 0.8120 / 0.9373 / 0.9827 (n=1500); per K: K1=0.964/1.000/1.000 K2=0.878/0.924/0.974 K3=0.988/1.000/1.000 K4=0.265/0.647/1.000 K5=0.214/0.774/0.927 K6=0.987/0.996/1.000 K7=0.548/0.935/1.000
- Runtime: 1.26 s total, 0.840 ms/query (n=1500)
- Notes / decision: Handmade=0.9993; stress=0.9486. Overall +0.0180, CI [+0.0104,+0.0269]. K4 still below baseline (0.6864, CI [-0.213,+0.016]), fixed in C. Dedup and name-clear lift K1 .998, K6 .991, K7 .931, held-out .9625.

### 2026-12-16 P4 ladder C: + street-alias propagation (dev v2)
- Commit: 707aa1b   Mode: pure   Config: --mode pure --variant C: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); + street aliases (old_name, name:sq, ...) joined onto addresses/POIs by (normalized street, municipality); no n-gram
- Command: python -m scripts.evaluate --pred C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/out_C_dev/predictions.jsonl --key data/queries/dev_key.jsonl --group slice --recall-from C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/cand_C_dev.jsonl --runtime-s 1.27 --n-queries 1500 --append-experiments experiments/EXPERIMENTS.md --name 'P4 ladder C: + street-alias propagation (dev v2)' --commit '707aa1b' --mode pure --config '--mode pure --variant C: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); + street aliases (old_name, name:sq, ...) joined onto addresses/POIs by (normalized street, municipality); no n-gram' --notes 'Handmade=0.9993; stress=0.9567. Overall +0.0254, CI [+0.0176,+0.0342]. K4 .7789->.9258, K7 .7941->.9997. No K-type below baseline any more. K2 still .897 (typos: no fuzzy matching yet).'
- Files: key sha256 61b18e5d441bc09d7af6078e6d990c57ab55e3719efec189c5a109cf05bb589b; predictions sha256 06560f8b452f0abfef0b1556d2f076a6ddf5f87f1fc76fc9128d21e47fa0db46
- Dev overall: score=0.9607  Acc@50=0.832  Acc@100=0.887  Acc@500=0.969  median d=0.0 m  (n=1500; missing=0 invalid=0 duplicate=0)
- Per K: K1=0.9970 (n=280) K2=0.8968 (n=343) K3=0.9990 (n=344) K4=0.9258 (n=34) K5=0.9196 (n=234) K6=0.9957 (n=234) K7=0.9997 (n=31)
- Held-out municipality slice: heldout=0.9623 (n=350); seen=0.9602 (n=1150)   Handmade set: n/a
- Candidate recall@1/10/50: 0.8320 / 0.9453 / 0.9827 (n=1500); per K: K1=0.961/1.000/1.000 K2=0.878/0.924/0.974 K3=0.988/1.000/1.000 K4=0.765/0.971/1.000 K5=0.214/0.769/0.927 K6=0.991/0.996/1.000 K7=0.968/1.000/1.000
- Runtime: 1.27 s total, 0.847 ms/query (n=1500)
- Notes / decision: Handmade=0.9993; stress=0.9567. Overall +0.0254, CI [+0.0176,+0.0342]. K4 .7789->.9258, K7 .7941->.9997. No K-type below baseline any more. K2 still .897 (typos: no fuzzy matching yet).

### 2026-12-16 P4 ladder D: + field-max n-gram, alpha=0.3 = Pure IR (dev v2)
- Commit: 707aa1b   Mode: pure   Config: --mode pure (default) --variant D: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); + field-max char_wb 3-4 TF-IDF, fusion (1-a)*bm/max + a*ng/max, a=0.3; top-50
- Command: python -m scripts.evaluate --pred C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/out_D_dev/predictions.jsonl --key data/queries/dev_key.jsonl --group slice --recall-from C:/Users/marko/AppData/Local/Temp/claude/s/453028495836/scratchpad/p4/cand_D_dev.jsonl --runtime-s 2.38 --n-queries 1500 --append-experiments experiments/EXPERIMENTS.md --name 'P4 ladder D: + field-max n-gram, alpha=0.3 = Pure IR (dev v2)' --commit '707aa1b' --mode pure --config '--mode pure (default) --variant D: BM25F k1=1.2 b=0.75, weights name1 street1 alias0.5 hn2 place1 (tuned on train, reports/p4_tuning.md); + field-max char_wb 3-4 TF-IDF, fusion (1-a)*bm/max + a*ng/max, a=0.3; top-50' --notes 'FINAL Pure IR config (M2 candidate). Handmade=0.9993 (n=40, baseline 0.9719); stress=0.9719 (baseline 0.9192). Paired bootstrap vs baseline (1000 resamples, seed 20261216): overall +0.0432 CI [+0.0325,+0.0543]; K1 +0.0174 [+0.006,+0.033]; K2 +0.0930 [+0.064,+0.125]; K3 +0.0061 [-0.004,+0.017]; K4 +0.1468 [+0.010,+0.268]; K5 +0.0494 [+0.021,+0.080]; K6 +0.0128 [-0.004,+0.034]; K7 +0.2056 [+0.102,+0.322]; heldout +0.0688 [+0.045,+0.096]; seen +0.0354 [+0.025,+0.047]. Note: one earlier D run with the design-doc constants (alpha .2, alias 1, place 2, before the train tuning) gave dev 0.9799; the train-tuned constants give 0.9786 (difference is noise, dev was not used to choose). 0.6 ms/query search.'
- Files: key sha256 61b18e5d441bc09d7af6078e6d990c57ab55e3719efec189c5a109cf05bb589b; predictions sha256 7227c30e9368f64a7a321e81af2b4a5d0d19a3ba222b5a302caeb8d8f749447a
- Dev overall: score=0.9786  Acc@50=0.849  Acc@100=0.905  Acc@500=0.987  median d=0.0 m  (n=1500; missing=0 invalid=0 duplicate=0)
- Per K: K1=0.9970 (n=280) K2=0.9785 (n=343) K3=0.9961 (n=344) K4=0.9258 (n=34) K5=0.9186 (n=234) K6=0.9957 (n=234) K7=0.9997 (n=31)
- Held-out municipality slice: heldout=0.9811 (n=350); seen=0.9778 (n=1150)   Handmade set: n/a
- Candidate recall@1/10/50: 0.8487 / 0.9640 / 0.9900 (n=1500); per K: K1=0.961/1.000/1.000 K2=0.959/0.997/1.000 K3=0.985/1.000/1.000 K4=0.765/0.971/1.000 K5=0.205/0.778/0.936 K6=0.991/1.000/1.000 K7=0.968/1.000/1.000
- Runtime: 2.38 s total for 1,500 queries (1.59 ms/query incl. ~1.0 s index build; search alone ~0.65-0.69 ms/query)
- Notes / decision: FINAL Pure IR config (M2 candidate). Handmade=0.9993 (n=40, baseline 0.9719); stress=0.9719 (baseline 0.9192). Paired bootstrap vs baseline (1000 resamples, seed 20261216): overall +0.0432 CI [+0.0325,+0.0543]; K1 +0.0174 [+0.006,+0.033]; K2 +0.0930 [+0.064,+0.125]; K3 +0.0061 [-0.004,+0.017]; K4 +0.1468 [+0.010,+0.268]; K5 +0.0494 [+0.021,+0.080]; K6 +0.0128 [-0.004,+0.034]; K7 +0.2056 [+0.102,+0.322]; heldout +0.0688 [+0.045,+0.096]; seen +0.0354 [+0.025,+0.047]. Note: one earlier D run with the design-doc constants (alpha .2, alias 1, place 2, before the train tuning) gave dev 0.9799; the train-tuned constants give 0.9786 (difference is noise, dev was not used to choose). 0.6 ms/query search.
