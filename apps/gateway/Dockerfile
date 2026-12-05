FROM python:3.12-slim
# The gateway uses only the Python standard library.
RUN useradd --system --uid 10001 gateway
WORKDIR /app
COPY gateway.py /app/gateway.py
USER gateway
ENV GATEWAY_CONFIG=/config/gateway.json GATEWAY_PORT=8080 PYTHONUNBUFFERED=1
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/_gateway/health', timeout=4)"
CMD ["python", "/app/gateway.py"]