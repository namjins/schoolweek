FROM python:3.13-slim
WORKDIR /app
RUN pip install --no-cache-dir cryptography==51.0.0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 SCHOOLWEEK_TOKEN_FILE=/run/secrets/canvas_token SCHOOLWEEK_CANVAS_ORIGIN_FILE=/data/canvas-origin SCHOOLWEEK_CACHE_FILE=/data/snapshot.enc SCHOOLWEEK_PRIVATE_FILE=/data/parent.enc SCHOOLWEEK_BIND=0.0.0.0
COPY server.py /app/server.py
COPY canvas_connection.py /app/canvas_connection.py
COPY LICENSE NOTICE /app/
COPY static /app/static
EXPOSE 8765
CMD ["python", "server.py"]
