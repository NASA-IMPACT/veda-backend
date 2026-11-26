FROM ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 AS uv

FROM public.ecr.aws/sam/build-python3.12:latest

ARG PGSTAC_VERSION
RUN echo "Using PGSTAC Version ${PGSTAC_VERSION}"

WORKDIR /tmp

COPY --from=uv /uv /bin/uv
COPY common/auth /build/common/auth
COPY ingest_api/runtime /build/ingest_api/runtime
RUN <<EOF
set -e
cd /build/ingest_api/runtime
/bin/uv export --locked --no-dev --no-editable --no-hashes -o requirements.txt
pip install -r requirements.txt "pypgstac==${PGSTAC_VERSION}" -t /asset --no-binary pydantic
EOF

# # Reduce package size and remove useless files
RUN cd /asset && find . -type f -name '*.pyc' | while read f; do n=$(echo $f | sed 's/__pycache__\///' | sed 's/.cpython-[0-9]*//'); cp $f $n; done;
RUN cd /asset && find . -type d -a -name '__pycache__' -print0 | xargs -0 rm -rf
#RUN cd /asset && find . -type f -a -name '*.py' -print0 | xargs -0 rm -f
RUN find /asset -type d -a -name 'tests' -print0 | xargs -0 rm -rf
RUN rm -rdf /asset/numpy/doc/ /asset/boto3* /asset/botocore* /asset/bin /asset/geos_license /asset/Misc

COPY ingest_api/runtime/handler.py /asset/handler.py
COPY ingest_api/runtime/ingestor.py /asset/ingestor.py

CMD ["echo", "hello world"]
