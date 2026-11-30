FROM debian:trixie-slim

RUN apt-get update && \
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends ca-certificates curl gosu python3 python3-cryptography tzdata && \
    rm -rf /var/lib/apt/lists/*

LABEL org.opencontainers.image.source="https://github.com/Flawkee/Tautullby"

ARG BRANCH
ARG COMMIT

ENV TAUTULLBY_DOCKER=True
ENV TZ=UTC

WORKDIR /app
COPY . /app
RUN \
  groupadd -g 1000 tautullby && \
  useradd -u 1000 -g 1000 tautullby && \
  sed -i 's/\r$//' /app/start.sh && chmod +x /app/start.sh && \
  echo ${BRANCH} > /app/branch.txt && \
  echo ${COMMIT} > /app/version.txt && \
  find /app -mindepth 1 -depth -type d -empty -delete

RUN \
  mkdir /config && \
  touch /config/DOCKER
VOLUME /config

CMD [ "python3", "Tautullby.py", "--datadir", "/config" ]
ENTRYPOINT [ "./start.sh" ]

EXPOSE 8181
HEALTHCHECK --start-period=90s CMD curl -ILfks https://localhost:8181/status > /dev/null || curl -ILfs http://localhost:8181/status > /dev/null || exit 1
