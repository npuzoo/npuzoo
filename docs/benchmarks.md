# Benchmarks

Results people measured with `npuzoo bench` on their own boards and shared
([how](../README.md)). Each row is one report, exactly as submitted: two
workloads, the runtime's own counters, the median of three runs after a
warm-up. Rows are not ranked. Clocks matter: Rockchip's published figures
are measured with the clocks pinned, so compare a pinned row only with
another pinned row. NPU busy is the NPU driver's own load counter during
the chat runs (recorded when bench runs with sudo); near 0% means the
model did not run on the NPU. Peak temp is the hottest SoC thermal zone
during the runs; it depends on the cooling, so say what cooling you used.
Where the Report column has a note instead of a link, the row is one of the
maintainers' own board runs, and the note names the npuzoo commit it ran.

Raw data: [bench/results.json](../bench/results.json). To add yours, run
`npuzoo bench your-model.rkllm` and open a
[benchmark issue](https://github.com/npuzoo/npuzoo/issues/new?template=benchmark.yml).

No results yet.
