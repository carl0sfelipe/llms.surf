# Game QA SOTA Snapshot

Status: public English snapshot. Scope: teacher agreement only.

## Source and scope

The source is the private soccer lab `comparison.json` at `2026-12-16T21:03:52.037Z`. The filtered public extract is `traces/benchmark.json`.

These measurements are teacher agreement. They are not gameplay win evidence and do not establish general SOTA.

## Results

| Format name | Balanced correct/48 | Median ms | Natural correct/3305 |
|---|---|---|---|
| Tree | 41/48 | 0.00117 | 3249/3305 |
| Tiny v1 | 21/48 | 0.00198 | 2747/3305 |
| Tiny v2 | 41/48 | 0.00269 | 2808/3305 |
| Qwen | 34/48 | 280.416 | 2883/3305 |
| A-126 | 12/48 | 371.281 | unmeasured |

| Check | Result |
|---|---|
| Natural chase | 1872/3305 |
| Balanced pass Tiny v1 | 0/6 |
| Balanced pass Tiny v2 | 4/6 |
| Balanced pass Tree, Qwen, A-126 | [A DEFINIR] |

## Practical decision

- Use Tree as the default local teacher-agreement baseline. It ties the top balanced score at 41/48, leads natural at 3249/3305, and has the fastest supplied median at 0.00117 ms.
- Use Tiny v2 as the balanced-action candidate. It matches 41/48 balanced and gets 4/6 pass decisions right, while Tiny v1 gets 0/6.
- Treat Qwen as a higher-latency comparison point at 280.416 ms, 34/48 balanced, and 2883/3305 natural.
- Exclude A-126 from natural-quality comparisons because natural is unmeasured. Its supplied scores are 12/48 balanced and 371.281 ms median.
- Do not promote a format on teacher agreement alone. Require gameplay win evidence before any claim of gameplay superiority or general SOTA.

## Limitations

- Teacher agreement only. No gameplay win evidence. No general SOTA.
- Balanced pass is supplied only for Tiny v1 and Tiny v2. Other balanced-pass values are [A DEFINIR].
- A-126 natural is unmeasured.
- The public oracle `./specs/gamedev-qa/eval-oracle.sh` checks the filtered balanced replay and an optional candidate predictions array offline. It does not create gameplay win evidence.
