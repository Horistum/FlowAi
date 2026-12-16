# Copyright (c) 2026 Milan Kucera.
# Horistum — All rights reserved.
# SPDX-License-Identifier: LicenseRef-Horistum-Proprietary

FROM alpine/helm:3.19.0 AS helm
FROM flow-jenkins-runtime:local
COPY --from=helm /usr/bin/helm /usr/local/bin/helm
RUN sh /usr/local/bin/flow-install-plugins.sh --latest=false --plugins pipeline-build-step:609.v509153b_3e9ed
ENV JAVA_OPTS="-Djenkins.install.runSetupWizard=false -Dhudson.plugins.git.GitSCM.ALLOW_LOCAL_CHECKOUT=true"
