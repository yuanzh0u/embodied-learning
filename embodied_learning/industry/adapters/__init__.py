"""Register all 18 source-family adapters."""

from embodied_learning.industry.adapters import academic, corporate, dev_platforms, media, patents

ADAPTERS = {}
for _module in (academic, corporate, dev_platforms, media, patents):
    ADAPTERS.update(_module.ADAPTERS)

assert len(ADAPTERS) == 18, f"expected 18 adapters, got {len(ADAPTERS)}"
