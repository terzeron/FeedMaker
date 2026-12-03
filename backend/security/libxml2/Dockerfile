# syntax=docker/dockerfile:1
ARG APPLICATION_IMAGE=registry.terzeron.com/terzeron/fm_backend@sha256:388f458123db0fc632954b2b9635a996a5a30cf9c7f82d7c2d323d32c8598c55
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS package
COPY . /security/
RUN sh /security/build.sh

FROM ${APPLICATION_IMAGE} AS patched-runtime
USER root
COPY --from=package /out/*.deb /tmp/security-libxml2/
COPY --from=package /out/libxml2-security-backport.json /usr/share/doc/libxml2/security-backport.json
RUN dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libxml2)" le '2.12.7+dfsg+really2.9.14-2.1+deb13u3+security20261203.1' && \
    dpkg -i /tmp/security-libxml2/*.deb && rm -rf /tmp/security-libxml2
USER terzeron
