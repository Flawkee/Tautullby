FROM docker.io/tautulli/tautulli-baseimage:python3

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
  echo ${BRANCH} > /app/branch.txt && \
  echo ${COMMIT} > /app/version.txt

RUN \
  mkdir /config && \
  touch /config/DOCKER
VOLUME /config

CMD [ "python", "Tautullby.py", "--datadir", "/config" ]
ENTRYPOINT [ "./start.sh" ]

EXPOSE 8181
HEALTHCHECK --start-period=90s CMD curl -ILfks https://localhost:8181/status > /dev/null || curl -ILfs http://localhost:8181/status > /dev/null || exit 1
