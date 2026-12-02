FROM ghcr.io/astral-sh/uv:0.13.6@sha256:af22a52f5eafef3d78e551599d405c02df61919d18028f0cea8eda93bc9986d0 AS uv

FROM --platform=linux/amd64 public.ecr.aws/sam/build-python3.12:latest

RUN dnf install -y gcc-c++

WORKDIR /tmp

COPY --from=uv /uv /bin/uv
COPY raster_api/runtime /build/raster_api/runtime
RUN <<EOF
set -e
cd /build/raster_api/runtime
/bin/uv export --locked --no-dev --no-editable --no-hashes \
    --extra psycopg-binary -o requirements.txt
pip install -r requirements.txt -t /asset --no-binary pydantic
EOF
RUN cp /usr/lib64/libexpat.so.1 /asset/

# # Reduce package size and remove useless files
RUN cd /asset && find . -type f -name '*.pyc' | while read f; do n=$(echo $f | sed 's/__pycache__\///' | sed 's/.cpython-[0-9]*//'); cp $f $n; done;
RUN cd /asset && find . -type d -a -name '__pycache__' -print0 | xargs -0 rm -rf
RUN cd /asset && find . -type f -a -name '*.py' -print0 | xargs -0 rm -f
RUN cd /asset && find . -type f -name '*.so*' -exec strip --strip-unneeded {} \; 2>/dev/null || true
RUN find /asset -type d -a -name 'tests' -print0 | xargs -0 rm -rf
RUN rm -rdf /asset/numpy/doc/ /asset/boto3* /asset/botocore* /asset/bin /asset/geos_license /asset/Misc

# rasterio and pyproj each vendor a ~9.5MB PROJ database; keep only rasterio's.
# Must keep the newer one - GDAL rejects an older DATABASE.LAYOUT.VERSION.
# PROJ_DATA here is for the build check below; runtime gets it from construct.py.
RUN rm -f /asset/pyproj/proj_dir/share/proj/proj.db
ENV PROJ_DATA=/asset/rasterio/proj_data

COPY raster_api/runtime/handler.py /asset/handler.py
RUN dnf remove -y gcc-c++

WORKDIR /asset
RUN python -c "from handler import handler; print('All Good')"

# Lambda rejects a function whose unzipped code is larger than 262,144,000
# bytes, so fail the build here rather than the deploy.
RUN <<EOF
set -e
bytes=$(find /asset -type f -printf '%s\n' | awk '{s += $1} END {print s}')
echo "/asset is $bytes bytes, and Lambda's limit is 262144000"
test "$bytes" -le 262144000
EOF

CMD ["echo", "hello world"]