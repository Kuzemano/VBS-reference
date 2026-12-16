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
