// Copyright (c) 2026 Milan Kucera.
// Horistum — All rights reserved.
// SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

package org.flowlang.targets.builtin

internal object TektonImageBuildProjectionValues {
    fun tektonDockerfile(contextPath: String, dockerfile: String?): String =
        dockerfile ?: if (contextPath == ".") "./Dockerfile" else "$contextPath/Dockerfile"
}
