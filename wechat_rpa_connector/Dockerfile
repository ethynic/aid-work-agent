FROM python:3.11-slim

# apt 源换国内镜像（72 等内网部署机访问 deb.debian.org 不通，2026-12-28 M4 部署实测）
RUN sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list.d/debian.sources 2>/dev/null; \
    sed -i 's|deb.debian.org|mirrors.aliyun.com|g' /etc/apt/sources.list 2>/dev/null; \
    apt-get update \
    && apt-get install -y --no-install-recommends zstd gcc libc6-dev ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY connector/ ./connector/
COPY vendor/ ./vendor/

# keytrap 兜底路线编译产物（被动扫描首选，keytrap 仅应急）
RUN gcc -O2 -o /usr/local/bin/keytrap /app/vendor/keytrap.c

# 非 root 运行；connector_data 由挂载卷提供，宿主侧注意属主与 0700
RUN useradd -r -u 1000 -m connector || true
USER connector

ENV WRC_CONNECTOR_DATA_DIR=/data
VOLUME ["/data"]
ENTRYPOINT ["python3", "-m", "connector"]
CMD ["run"]
