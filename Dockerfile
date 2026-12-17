# Built with, and holding, what uv.lock pins: the packages the tests ran with,
# by hash. Not what is newest on the day the image is made.
FROM --platform=$BUILDPLATFORM ghcr.io/astral-sh/uv:0.13.17@sha256:8378047194bd6f361220fb1a9af9cebb3f348ae967f2c7d5997d47fc3dd64fe9 AS uv

FROM --platform=$BUILDPLATFORM python:3.13-slim AS build
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock README.md LICENSE THIRD-PARTY-NOTICES.md ./
COPY packaging/wheel.sh packaging/
COPY src/ src/
RUN packaging/wheel.sh --wheel --out-dir /dist \
 && uv export --quiet --frozen --no-dev --no-emit-project --format requirements-txt >/dist/requirements.txt

FROM python:3.13-slim
WORKDIR /srv
RUN --mount=type=bind,from=build,source=/dist,target=/dist \
    pip install --no-cache-dir --no-deps --require-hashes --only-binary :all: -r /dist/requirements.txt \
 && pip install --no-cache-dir --no-deps /dist/*.whl \
 && pip check

EXPOSE 3012
USER 1000:1000
# 0.0.0.0 inside the container; publish the port only where the sign-in
# proxy can reach it, and set KHS_TRUSTED_PROXIES to the proxy's address:
# without it the server does not start.
CMD ["lastread", "serve", "--host", "0.0.0.0", "--port", "3012"]
