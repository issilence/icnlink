FROM harbor.icandynet.cn/library/python:3.12-slim

WORKDIR /tools

# 安装编译依赖（仅构建时需要）
RUN apt-get update && \
    apt-get install -y --no-install-recommends gcc && \
    rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# 生产环境不需要 torch/transformers 等大型 AI 依赖
RUN grep -vE "torch|torchaudio|transformers|accelerate" requirements.txt > requirements_prod.txt && \
    pip install --timeout 120 --retries 5 -i http://192.168.123.6:8081/repository/pypi-group/simple --trusted-host 192.168.123.6 --no-cache-dir --upgrade pip setuptools wheel && \
    pip install --timeout 120 --retries 5 -i http://192.168.123.6:8081/repository/pypi-group/simple --trusted-host 192.168.123.6 --no-cache-dir -r requirements_prod.txt || \
    (echo "[WARN] Nexus代理超时，回退清华源..." && \
     pip install --timeout 120 --retries 5 -i https://pypi.tuna.tsinghua.edu.cn/simple --no-cache-dir -r requirements_prod.txt) && \
    pip list | grep redis && \
    rm requirements_prod.txt

COPY . /tools

# 不要设置 PYTHONPATH，除非必要
ENV PYTHONUNBUFFERED=1

RUN chmod +x src/main.py

CMD ["gunicorn", "--bind", "0.0.0.0:5001", "--workers", "2", "--threads", "2", "--timeout", "120", "--access-logfile", "-", "--error-logfile", "-", "--log-level", "info", "src.main:app"]