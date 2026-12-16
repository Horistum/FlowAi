#!/usr/bin/env python3
# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

"""Compatibility entry point for the original ConfigMap-only commissioning profile."""
from kubernetes_resource_dispatch import main

if __name__ == "__main__":
    raise SystemExit(main(configmap_only=True))
