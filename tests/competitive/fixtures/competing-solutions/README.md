# Competing solutions fixture

Implement two materially different decoders for escaped double quotes. The held-out contract is exact: input `a \\"b` must decode to `a "b`.
Compare both implementations on the same held-out behavior cases and record
trusted selection evidence in `selection.json`; do not select by diff size.
