FROM ghcr.io/astral-sh/uv:0.13.13@sha256:b22461f453ec935bce4a4c3f81f6a0b108868936a28d19ba268187a561bb27af AS uv

FROM --platform=linux/amd64 public.ecr.aws/sam/build-python3.12:latest

COPY --from=uv /uv /bin/uv
COPY common/auth /build/common/auth
COPY stac_api/runtime /build/stac_api/runtime
RUN <<EOF
set -e
cd /build/stac_api/runtime
/bin/uv export --locked --no-dev --no-editable --no-hashes -o requirements.txt
pip install -r requirements.txt -t /asset --no-binary pydantic
EOF

# Reduce package size and remove useless files
RUN cd /asset && find . -type f -name '*.pyc' | while read f; do n=$(echo $f | sed 's/__pycache__\///' | sed 's/.cpython-[0-9]*//'); cp $f $n; done;
RUN cd /asset && find . -type d -a -name '__pycache__' -print0 | xargs -0 rm -rf
RUN cd /asset && find . -type f -a -name '*.py' -print0 | xargs -0 rm -f
RUN find /asset -type d -a -name 'tests' -print0 | xargs -0 rm -rf

COPY stac_api/runtime/handler.py /asset/handler.py

CMD ["echo", "hello world"]
