# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Only a complete native observation of the exported bytes can prove a semantic mismatch."""
from authoring_host.contracts import HostError


class RuntimeMismatch(HostError):
    """The native probe ran and observed behavior contrary to the expected outcome."""


def expect_outcome(condition, message):
    if not condition:
        raise RuntimeMismatch(message)
