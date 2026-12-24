FROM python:3.11-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY cortex ./cortex
COPY scripts ./scripts
RUN useradd -m cortex && mkdir /data && chown cortex:cortex /data
USER cortex
ENV CORTEX_DATA=/data
EXPOSE 8000
CMD ["uvicorn","cortex.api:app","--host","0.0.0.0","--port","8000"]
