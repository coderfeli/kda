# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0

"""A clock lock is always refused on ROCm; the clock a card runs at can still be read."""

from __future__ import annotations

import pytest

from kda import gpu_clocks


def test_a_lock_is_always_refused(amd_host) -> None:
    card = amd_host.add_card(pp_dpm_sclk="0: 200Mhz\n1: 1450Mhz *\n")
    with pytest.raises(gpu_clocks.ClockLockDenied, match="GPU 0 at 1005 MHz"):
        gpu_clocks.lock_sm_clock(card, 1005)
    # Nothing was locked, so there is nothing a reset could fail to undo.
    assert gpu_clocks.reset_sm_clock(card) is True
    assert gpu_clocks.applied_sm_clock(card) == 1450


def test_the_clock_of_an_absent_or_silent_card_is_unknown(amd_host) -> None:
    assert gpu_clocks.applied_sm_clock(amd_host.add_card()) is None
    assert gpu_clocks.applied_sm_clock(7) is None


@pytest.mark.parametrize(
    ("value", "mhz"),
    [
        (1005, 1005),
        (1, 1),
        (10_000, 10_000),
        (0, None),
        (10_001, None),
        (True, None),
        ("1005", None),
    ],
)
def test_valid_mhz(value: object, mhz: int | None) -> None:
    assert gpu_clocks.valid_mhz(value) == mhz
