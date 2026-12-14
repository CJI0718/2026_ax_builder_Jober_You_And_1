FROM python:3.12-slim
# 명세서 PDF 한글 글꼴
RUN apt-get update && apt-get install -y --no-install-recommends fonts-nanum && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt "gunicorn>=23,<24" "pymupdf<3"
COPY app ./app
COPY src ./src
COPY data/demo/*.csv ./data/demo/
RUN useradd --create-home jober && mkdir -p outputs loop/llm && chown -R jober outputs loop
USER jober
ENV PYTHONUNBUFFERED=1 PYTHONPATH=/srv/src TZ=Asia/Seoul
# 앱이 전역 상태를 쓰므로 프로세스는 1개. 스레드는 상태 확인(/healthz)이 막히지 않게 하는 용도
CMD ["sh", "-c", "exec gunicorn --chdir app --workers 1 --threads 4 --timeout 300 --bind 0.0.0.0:${PORT:-10000} 'server:create()'"]
