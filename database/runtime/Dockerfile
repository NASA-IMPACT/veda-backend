FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

FROM --platform=linux/amd64 public.ecr.aws/sam/build-python3.12:latest

ARG PGSTAC_VERSION
RUN echo "Using PGSTAC Version ${PGSTAC_VERSION}"

COPY --from=uv /uv /bin/uv
COPY database/runtime/pyproject.toml database/runtime/uv.lock /build/database/runtime/
RUN <<EOF
set -e
cd /build/database/runtime
/bin/uv export --locked --no-dev --no-editable --no-hashes -o requirements.txt
pip install -r requirements.txt "pypgstac==${PGSTAC_VERSION}" -t /asset
EOF

# handler_sha256 in database/infrastructure/construct.py hashes only handler.py.
# Add any other file copied into /asset to that hash, or edits to it will not
# rerun the bootstrap.
COPY database/runtime/handler.py /asset/handler.py

# https://stackoverflow.com/a/61746719
# Tip from eoAPI: turns out, asyncio is part of python
RUN rm -rf /asset/asyncio*

CMD ["echo", "hello world database"]