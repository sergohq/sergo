"""sergo-processor: the contract and helpers for turning files into chunks.

The contract is `contract` (Host, JobHandle) on top of `queue`, `registry`, `output`, `storage`
and `tables`. The helpers (`serving`, `job`, `processor`, `wakeups`, `split`, `logs`, `sealed`) are
there to use or to replace. The design is described in the README and docs/.
"""
